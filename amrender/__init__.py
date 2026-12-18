"""amrender - a small CPU renderer + HTTP API for Alight-Motion style presets.

    from amrender import load_preset, Renderer
    scene = load_preset("examples/zoom-punch.json")
    Renderer(scene, "photo.jpg").render_video("out.mp4")
"""
from __future__ import annotations

import json
import os

from .model import EffectRef, Keyable, Layer, Scene, TextSpec, Transform  # noqa: F401
from .renderer import Renderer

__version__ = "1.0.0"
__all__ = ["Renderer", "Scene", "Layer", "load_preset", "parse_preset", "Renderer"]


def parse_preset(text: str | bytes | dict) -> Scene:
    """Parse either a JSON preset or an Alight Motion ``.am`` XML document."""
    if isinstance(text, dict):
        from . import jsonpreset

        return jsonpreset.parse(text)
    if isinstance(text, bytes):
        head = text.lstrip()[:200]
    else:
        head = text.lstrip()[:200]
    if isinstance(head, bytes):
        head = head.decode("utf-8", "ignore")
    if head.startswith("{"):
        from . import jsonpreset

        return jsonpreset.parse(text)
    from . import amparse

    return amparse.parse_scene(text)


def load_preset(path: str) -> Scene:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        from . import jsonpreset

        with open(path, "r", encoding="utf-8") as fh:
            return jsonpreset.parse(json.load(fh))
    with open(path, "rb") as fh:
        return parse_preset(fh.read())
