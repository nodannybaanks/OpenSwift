"""OpenSwift: one screen, one picture, one session.

Nothing here compiles Swift. `draw` writes an SVG. `focus` / `render` /
`status` keep a .ui-session folder so people and agents look at the same view.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import json

from openswift.parse import ParseError, parse_swiftui
from openswift.devices import ORIENTATIONS, expand_devices
from openswift.raster import svg_to_png
from openswift.render import APPEARANCES, FRAMES, render_svg, sheet_svg
from openswift.session import PROVIDERS, _write_preview_png, focus, render_session, status_text
from openswift.studio import _problems, _tree, serve, sketch


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="openswift")
    sub = parser.add_subparsers(dest="cmd", required=True)

    draw = sub.add_parser("draw", help="write one SVG from a SwiftUI sketch")
    draw.add_argument("source", type=Path)
    draw.add_argument("-o", "--output", type=Path, required=True)
    draw.add_argument("--device", default="iphone-14")
    draw.add_argument("--appearance", default="dark", choices=APPEARANCES)
    draw.add_argument("--frame", default="black", choices=list(FRAMES), help="case color, or none for the bare screen")
    draw.add_argument("--orientation", default="portrait", choices=ORIENTATIONS)

    lock = sub.add_parser("focus", help="lock the table to one view")
    lock.add_argument("target", type=Path)
    lock.add_argument("--allow", action="append", default=[], help="dependency the agent may edit")
    lock.add_argument("--intent", required=True)
    lock.add_argument("--provider", default="approximate-web", choices=PROVIDERS)

    render_parser = sub.add_parser("render", help="draw the locked view and keep the iteration")
    render_parser.add_argument("--device", default="iphone-14", help="one id, a comma list, or phones / ipads / all")
    render_parser.add_argument("--scale", type=int, default=2, help="PNG pixel density")
    render_parser.add_argument("--appearance", default="dark", choices=[*APPEARANCES, "both"])
    render_parser.add_argument("--frame", default="black", choices=list(FRAMES))
    render_parser.add_argument("--orientation", default="portrait", choices=ORIENTATIONS)
    sub.add_parser("status", help="print the current lock")

    studio = sub.add_parser("studio", help="open the local editor and phone sketch")
    studio.add_argument("project", nargs="?", type=Path, default=Path("."))
    studio.add_argument("--port", type=int, default=8765)

    sketch_cmd = sub.add_parser("sketch", help="print the sketch as JSON")
    sketch_cmd.add_argument("source", type=Path, help="A .swift file, or - for stdin")
    sketch_cmd.add_argument("--device", default="iphone-14")
    sketch_cmd.add_argument("--appearance", default="dark", choices=APPEARANCES)
    sketch_cmd.add_argument("--frame", default="black", choices=list(FRAMES))
    sketch_cmd.add_argument("--orientation", default="portrait", choices=ORIENTATIONS)

    shot_cmd = sub.add_parser("screenshot", help="render a SwiftUI view directly to a PNG simulator screenshot")
    shot_cmd.add_argument("source", type=Path, help="A .swift file, or - for stdin")
    shot_cmd.add_argument("-o", "--output", type=Path, required=True, help="Output PNG path")
    shot_cmd.add_argument("--svg-output", type=Path, default=None, help="Optional SVG output path")
    shot_cmd.add_argument("--device", default="iphone-16-pro", help="one id, a comma list, or phones / ipads / all")
    shot_cmd.add_argument("--appearance", default="dark", choices=[*APPEARANCES, "both"])
    shot_cmd.add_argument("--frame", default="black", choices=list(FRAMES))
    shot_cmd.add_argument("--orientation", default="portrait", choices=ORIENTATIONS)
    shot_cmd.add_argument("--scale", type=int, default=2, help="PNG pixel density")
    shot_cmd.add_argument("--json", action="store_true", help="Print JSON metadata to stdout")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "draw":
            return _draw(args.source, args.output, args.device, args.appearance, args.frame, args.orientation)
        if args.cmd == "focus":
            root = focus(args.target, args.allow, args.intent, args.provider)
            print(root)
            return 0
        if args.cmd == "render":
            print(render_session(device_id=args.device, appearance=args.appearance, frame=args.frame, orientation=args.orientation, scale=args.scale))
            return 0
        if args.cmd == "studio":
            serve(args.project.resolve(), port=args.port)
            return 0
        if args.cmd == "sketch":
            text = sys.stdin.read() if str(args.source) == "-" else args.source.read_text(encoding="utf-8")
            print(json.dumps(sketch(text, args.device, args.appearance, args.frame, args.orientation)))
            return 0
        if args.cmd == "screenshot":
            return _screenshot(
                args.source,
                args.output,
                args.svg_output,
                args.device,
                args.appearance,
                args.frame,
                args.orientation,
                args.scale,
                args.json,
            )
        print(status_text())
        return 0
    except (ParseError, ValueError, FileNotFoundError, OSError) as exc:
        print(f"openswift: {exc}", file=sys.stderr)
        return 1


def _draw(source: Path, output: Path, device_id: str = "iphone-14", appearance: str = "dark", frame: str = "black", orientation: str = "portrait") -> int:
    root = parse_swiftui(source.read_text(encoding="utf-8"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_svg(root, device_id, appearance, frame, orientation), encoding="utf-8")
    print(output)
    return 0


def _screenshot(
    source: Path,
    output: Path,
    svg_output: Path | None,
    device_spec: str = "iphone-16-pro",
    appearance: str = "dark",
    frame: str = "black",
    orientation: str = "portrait",
    scale: int = 2,
    as_json: bool = False,
) -> int:
    text = sys.stdin.read() if str(source) == "-" else source.read_text(encoding="utf-8")
    root = parse_swiftui(text)
    problems: list[str] = []
    _problems(root, problems)
    devices = expand_devices(device_spec)
    is_sheet = len(devices) > 1 or appearance == "both"
    if is_sheet:
        svg = sheet_svg(root, devices, appearance, frame, orientation)
    else:
        svg = render_svg(root, devices[0], appearance, frame, orientation)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    if svg_output is not None:
        svg_output = svg_output.resolve()
        svg_output.parent.mkdir(parents=True, exist_ok=True)
        svg_output.write_text(svg, encoding="utf-8")
    engine = svg_to_png(svg, output, scale=scale)
    if engine is None:
        look = "dark" if appearance == "both" else appearance
        _write_preview_png(root, output, devices[0], look, frame, orientation)
        engine = "builtin"
    png_bytes = output.read_bytes()
    digest = hashlib.sha256(png_bytes).hexdigest()
    size_match = re.search(r'width="(\d+(?:\.\d+)?)" height="(\d+(?:\.\d+)?)"', svg)
    svg_w = int(float(size_match.group(1))) if size_match else 0
    svg_h = int(float(size_match.group(2))) if size_match else 0
    if as_json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "png_path": str(output),
                    "svg_path": str(svg_output) if svg_output else None,
                    "sha256": digest,
                    "bytes": len(png_bytes),
                    "raster_engine": engine,
                    "devices": devices,
                    "appearance": appearance,
                    "frame": frame,
                    "orientation": orientation,
                    "scale": scale,
                    "logical_width": svg_w,
                    "logical_height": svg_h,
                    "pixel_width": svg_w * (scale if engine != "builtin" else 1),
                    "pixel_height": svg_h * (scale if engine != "builtin" else 1),
                    "problems": problems,
                    "tree": _tree(root),
                }
            )
        )
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
