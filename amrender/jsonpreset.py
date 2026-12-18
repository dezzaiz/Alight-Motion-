"""Read (and write) the compact JSON preset format used by the HTTP API.

A JSON preset is the same model as an ``.am`` file but flattened, which makes it
comfortable to generate from a backend / bot:

{
  "name": "zoom-punch",
  "width": 1080, "height": 1080, "fps": 30, "duration": 2.0,
  "background": "transparent",
  "layers": [
    {
      "type": "image",
      "src": "$INPUT",
      "transform": {
        "scale": {"keys": [[0, 1.0], [0.25, 1.12], [2, 1.0]], "easing": "easeOutCubic"},
        "location": [540, 540],
        "opacity": {"keys": [[0, 0], [0.2, 1]]}
      },
      "effects": [{"id": "brightness", "amount": 0.08}]
    }
  ]
}
"""
from __future__ import annotations

import json
from typing import Any

from . import effects as fx
from .model import (
    EffectRef,
    Keyable,
    Layer,
    Scene,
    TextSpec,
    Transform,
    _as_value,
    parse_color_css as parse_color,
)

VEC_KEYS = {"location", "scale", "pivot", "skew", "position", "anchor"}


def _keyable(data: Any, default: Any, is_vec: bool = False) -> Keyable:
    """Build a Keyable from scalar / list / {"keys": ...} definitions."""
    if isinstance(data, dict):
        raw = data.get("keys") or data.get("keyframes")
        if raw is None:
            if "value" in data:
                return Keyable.const(_as_value(data["value"]))
            return Keyable.const(default)
        easing = data.get("easing")
        keys: list[tuple[float, Any, str | None]] = []
        for item in raw:
            if isinstance(item, dict):
                t = float(item.get("t", item.get("time", 0.0)))
                v = item.get("v", item.get("value", default))
                keys.append((t, _coerce(v, is_vec), item.get("e", easing)))
            elif isinstance(item, (list, tuple)):
                t = float(item[0])
                v = _coerce(item[1] if len(item) == 2 else item[1:], is_vec)
                e = item[-1] if len(item) > 2 and isinstance(item[-1], str) else easing
                keys.append((t, v, e))
        keys.sort(key=lambda k: k[0])
        return Keyable(value=keys[0][1] if keys else default, keys=keys)
    if data is None:
        return Keyable.const(default)
    return Keyable.const(_coerce(data, is_vec))


def _coerce(v: Any, is_vec: bool):
    if is_vec:
        if isinstance(v, (int, float)):
            return (float(v), float(v))
        if isinstance(v, (list, tuple)):
            vals = [float(x) for x in v]
            if len(vals) == 1:
                return (vals[0], vals[0])
            return tuple(vals[:3])
        return (0.0, 0.0)
    if isinstance(v, str):
        return _as_value(v)
    if isinstance(v, (list, tuple)):
        return tuple(float(x) for x in v)
    return float(v)


def _transform(data: dict[str, Any]) -> Transform:
    tr = Transform()
    for key, val in data.items():
        k = key.lower()
        if k in ("location", "position"):
            tr.location = _keyable(val, (0.0, 0.0), is_vec=True)
        elif k in ("pivot", "anchor"):
            tr.pivot = _keyable(val, (0.0, 0.0), is_vec=True)
        elif k == "scale":
            tr.scale = _keyable(val, (1.0, 1.0), is_vec=True)
        elif k == "rotation":
            tr.rotation = _keyable(val, 0.0)
        elif k == "opacity":
            tr.opacity = _keyable(val, 1.0)
        elif k == "skew":
            tr.skew = _keyable(val, (0.0, 0.0), is_vec=True)
        elif k == "size":
            try:
                tr.size = float(val)
            except (TypeError, ValueError):
                pass
    return tr


def _effect(entry: Any) -> EffectRef | None:
    if isinstance(entry, str):
        return EffectRef(effect_id=entry)
    if not isinstance(entry, dict):
        return None
    eid = entry.get("id") or entry.get("effect") or entry.get("name")
    if not eid:
        return None
    params_raw = entry.get("params")
    params: dict[str, Keyable] = {}
    if isinstance(params_raw, dict):
        for k, v in params_raw.items():
            params[k] = _keyable(v, 0.0)
    for k, v in entry.items():
        if k in ("id", "effect", "name", "params", "enabled"):
            continue
        params[k] = _keyable(v, 0.0)
    return EffectRef(effect_id=str(eid), params=params, enabled=entry.get("enabled", True) is not False)


def _layer(data: dict[str, Any], scene_size: tuple[int, int]) -> Layer:
    kind = (data.get("type") or data.get("kind") or "").lower()
    src = data.get("src") or data.get("image") or data.get("media")
    text_raw = data.get("text")
    if not kind:
        if text_raw is not None:
            kind = "text"
        elif src:
            kind = "image"
        elif data.get("children"):
            kind = "group"
        else:
            kind = "solid"

    layer = Layer(
        kind=kind,
        name=str(data.get("name") or data.get("id") or f"layer{id(data)}"),
        start=float(data.get("start", 0.0)),
        end=float(data.get("end", 1e9)),
        hidden=bool(data.get("hidden", False)),
        parent=data.get("parent"),
        blend=(data.get("blend") or data.get("blending") or "normal").lower(),
        media_fill=(data.get("mediaFill") or data.get("fillMode") or "fill").lower(),
        shape=(data.get("shape") or "rect").lower(),
        radius=float(data.get("radius", 0.0)),
    )
    if "transform" in data:
        layer.transform = _transform(data["transform"] or {})
    layer.fill = parse_color(data.get("fill") or data.get("color") or "#ffffffff")
    if src:
        layer.src = str(src)
    size = data.get("size")
    if isinstance(size, (list, tuple)) and len(size) == 2:
        layer.size = (int(size[0]), int(size[1]))
    elif isinstance(size, (int, float)):
        layer.size = (int(size), int(size))
    elif kind == "image" and src:
        layer.size = scene_size
    elif kind == "solid":
        layer.size = scene_size

    if text_raw is not None:
        if isinstance(text_raw, str):
            text_raw = {"value": text_raw}
        layer.text = TextSpec(
            value=str(text_raw.get("value", text_raw.get("text", "Text"))),
            size=float(text_raw.get("size", 120)),
            color=parse_color(text_raw.get("color", "#ffffffff")),
            font=text_raw.get("font"),
            align=str(text_raw.get("align", "center")).lower(),
            tracking=float(text_raw.get("tracking", 0.0)),
            line_spacing=float(text_raw.get("lineSpacing", 1.1)),
            bold=bool(text_raw.get("bold", False)),
        )
    for eff in data.get("effects") or []:
        ref = _effect(eff)
        if ref:
            layer.effects.append(ref)
    return layer


def parse(data: dict[str, Any] | str | bytes) -> Scene:
    if isinstance(data, (str, bytes)):
        data = json.loads(data)
    width = int(data.get("width", 1080))
    height = int(data.get("height", 1080))
    duration = data.get("duration", data.get("durationSeconds"))
    if duration is None:
        duration = float(data.get("durationMs", 3000)) / 1000.0
    bg_raw = data.get("background", "transparent")
    background = (
        (0.0, 0.0, 0.0, 0.0) if bg_raw in ("transparent", None) else parse_color(bg_raw)
    )
    scene = Scene(
        width=width,
        height=height,
        fps=float(data.get("fps", 30)),
        duration=float(duration),
        background=background,
        name=str(data.get("name", "preset")),
    )
    for entry in data.get("layers") or data.get("tracks") or []:
        scene.layers.append(_layer(entry, (width, height)))
    scene.meta["source"] = "json-preset"
    return scene


def load(path: str) -> Scene:
    with open(path, "r", encoding="utf-8") as fh:
        return parse(fh.read())


def supported_effects() -> list[str]:
    return sorted(fx.REGISTRY)
