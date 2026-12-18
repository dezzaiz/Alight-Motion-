"""Command line interface.

    python -m amrender.cli png   --preset examples/zoom-punch.json --image photo.jpg --time 1.2 --out out.png
    python -m amrender.cli mp4   --preset examples/zoom-punch.json --image photo.jpg --out out.mp4
    python -m amrender.cli list
    python -m amrender.cli inspect --preset project.am
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import Renderer, load_preset
from . import effects as fx
from .api import _scene_to_dict


def cmd_png(args) -> int:
    scene = load_preset(args.preset)
    Renderer(scene, args.image, scale=args.scale).render_png(
        min(args.time, scene.duration), args.out
    )
    print(f"png  -> {args.out}  ({scene.width}x{scene.height}, t={args.time}s)")
    return 0


def cmd_mp4(args) -> int:
    scene = load_preset(args.preset)
    if args.fps:
        scene.fps = args.fps
    Renderer(scene, args.image, scale=args.scale).render_video(args.out, crf=args.crf)
    print(f"mp4  -> {args.out}  ({scene.width}x{scene.height}, {scene.duration}s @ {scene.fps}fps)")
    return 0


def cmd_list(_args) -> int:
    examples = Path(__file__).resolve().parent.parent / "examples"
    for f in sorted(examples.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        print(f"{f.stem:24s} {data.get('width')}x{data.get('height')}  "
              f"{data.get('duration')}s  {data.get('description','')}")
    print(f"\nCPU effects: {', '.join(fx.REGISTRY)}")
    return 0


def cmd_inspect(args) -> int:
    scene = load_preset(args.preset)
    print(json.dumps(_scene_to_dict(scene), indent=2, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="amrender", description="Render AM-style presets on the CPU")
    sub = p.add_subparsers(dest="cmd", required=True)

    png = sub.add_parser("png", help="render one frame to PNG")
    png.add_argument("--preset", required=True)
    png.add_argument("--image", default=None)
    png.add_argument("--time", type=float, default=0.0)
    png.add_argument("--out", default="frame.png")
    png.add_argument("--scale", type=float, default=1.0, help="render scale (0.5 = half res, faster)")
    png.set_defaults(func=cmd_png)

    mp4 = sub.add_parser("mp4", help="render the whole preset to MP4")
    mp4.add_argument("--preset", required=True)
    mp4.add_argument("--image", default=None)
    mp4.add_argument("--out", default="out.mp4")
    mp4.add_argument("--fps", type=float, default=None)
    mp4.add_argument("--crf", type=int, default=20)
    mp4.add_argument("--scale", type=float, default=1.0, help="render scale (0.5 = half res, faster)")
    mp4.set_defaults(func=cmd_mp4)

    lst = sub.add_parser("list", help="list bundled presets and CPU effects")
    lst.set_defaults(func=cmd_list)

    ins = sub.add_parser("inspect", help="dump a parsed preset as JSON")
    ins.add_argument("--preset", required=True)
    ins.set_defaults(func=cmd_inspect)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
