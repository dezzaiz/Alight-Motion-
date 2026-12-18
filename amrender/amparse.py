"""Read Alight Motion ``.am`` project files (XML) into our scene model.

Alight Motion stores a project as one XML document (the ``.am`` file you get when
you export / share a project). We read the parts that matter for rendering:

    <scene width height fps totalTime bgcolor ...>
        <media uri="..." type="image/png"/>
        <shape id=... startTime=... endTime=... fillType="media" fillImage=...>
            <transform>
                <location value="x,y"/> | <location><kf t=.. v=.. e=../></location>
                <scale/> <rotation/> <opacity/>
            </transform>
            <fillColor .../>
            <effect id="com.alightcreative.effects.brightness"> ... </effect>
        </shape>
    </scene>

The reader is deliberately tolerant: unknown tags are ignored, colours may be
``#AARRGGBB`` or ``#RRGGBB``, and time units are auto-detected (µs in current
builds, seconds in hand written files).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from .model import (
    EffectRef,
    Keyable,
    Layer,
    Scene,
    TextSpec,
    Transform,
    _as_value,
    parse_color,
)

ELEMENT_TAGS = {
    "shape": "solid",
    "text": "text",
    "drawing": "solid",
    "scene": "group",
    "group": "group",
    "nullobj": "null",
    "camera": "null",
    "audio": "null",
    "e": "solid",
    "element": "solid",
}

TRANSFORM_TAGS = ("location", "pivot", "scale", "rotation", "opacity", "skew", "size")
KEYABLE_TAGS = {
    "fillColor",
    "gain",
    "opacity",
    "rotation",
    "speedMap",
    "volume",
    "textColor",
    "blur",
    "color",
}


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _attr(el: ET.Element, name: str, default=None):
    for k, v in el.attrib.items():
        if _strip_ns(k) == name:
            return v
    return default


def detect_time_unit(total_time: float | None) -> float:
    """Return the multiplier that converts a preset time value to seconds."""
    if not total_time:
        return 1e-6
    if total_time > 1e6:      # microseconds (typical for current builds)
        return 1e-6
    if total_time > 1e3:      # milliseconds
        return 1e-3
    return 1.0


def parse_keyable(el: ET.Element, default, unit: float) -> Keyable:
    raw = _attr(el, "value")
    keys: list[tuple[float, Any, str | None]] = []
    ease_default = _attr(el, "easing") or _attr(el, "e")
    for kf in el:
        if _strip_ns(kf.tag) not in ("kf", "keyframe"):
            continue
        t = float(_attr(kf, "t", 0)) * unit
        v = _as_value(_attr(kf, "v", ""))
        e = _attr(kf, "e", ease_default)
        keys.append((t, v, e))
    keys.sort(key=lambda k: k[0])
    if keys:
        return Keyable(value=keys[0][1], keys=keys)
    if raw is not None:
        return Keyable.const(_as_value(raw))
    return Keyable.const(default)


def _parse_effect(el: ET.Element, unit: float) -> EffectRef | None:
    eid = (
        _attr(el, "id")
        or _attr(el, "effectId")
        or _attr(el, "effect")
        or _attr(el, "src")
        or _attr(el, "type")
        or _strip_ns(el.tag)
    )
    if not eid or eid in ("transform", "fillColor", "gradient"):
        return None
    params: dict[str, Keyable] = {}
    for k, v in el.attrib.items():
        name = _strip_ns(k)
        if name in ("id", "effectId", "effect", "src", "type", "name"):
            continue
        params[name] = Keyable.const(_as_value(v))
    for child in el:
        name = _strip_ns(child.tag)
        if name in ("kf", "keyframe"):
            continue
        params[name] = parse_keyable(child, _as_value(_attr(child, "value", "0")), unit)
    return EffectRef(effect_id=eid, params=params)


def _parse_transform(el: ET.Element, unit: float) -> Transform:
    tr = Transform()
    for child in el:
        name = _strip_ns(child.tag)
        if name in ("location", "position"):
            tr.location = parse_keyable(child, (0.0, 0.0), unit)
        elif name in ("pivot", "anchor"):
            tr.pivot = parse_keyable(child, (0.0, 0.0), unit)
        elif name == "scale":
            tr.scale = parse_keyable(child, (1.0, 1.0), unit)
        elif name == "rotation":
            tr.rotation = parse_keyable(child, 0.0, unit)
        elif name == "opacity":
            tr.opacity = parse_keyable(child, 1.0, unit)
        elif name == "skew":
            tr.skew = parse_keyable(child, (0.0, 0.0), unit)
    for k, v in el.attrib.items():
        name = _strip_ns(k)
        if name in TRANSFORM_TAGS:
            setattr(tr, name if name != "position" else "location", Keyable.const(_as_value(v)))
        elif name == "size":
            try:
                tr.size = float(v)
            except ValueError:
                pass
    return tr


def parse_scene(xml_text: str | bytes, base_dir: str | None = None) -> Scene:
    root = ET.fromstring(xml_text)
    if _strip_ns(root.tag) != "scene":
        for child in root:
            if _strip_ns(child.tag) == "scene":
                root = child
                break

    total_raw = float(_attr(root, "totalTime", 0) or 0)
    unit = detect_time_unit(total_raw if total_raw else None)

    scene = Scene(
        width=int(float(_attr(root, "width", 1080))),
        height=int(float(_attr(root, "height", 1080))),
        fps=_parse_fps(_attr(root, "fps", "30")),
        duration=(total_raw * unit) if total_raw else 3.0,
        background=parse_color(_attr(root, "bgcolor", "#00000000")),
        name=_attr(root, "title", "scene") or "scene",
    )
    scene.meta["ffver"] = _attr(root, "ffver")
    scene.meta["amver"] = _attr(root, "amver")
    scene.meta["source"] = "alight-motion"

    media: dict[str, tuple[int, int]] = {}
    for el in root:
        if _strip_ns(el.tag) == "media":
            uri = _attr(el, "uri")
            if uri:
                try:
                    media[uri] = (int(float(_attr(el, "width", 0))), int(float(_attr(el, "height", 0))))
                except (TypeError, ValueError):
                    media[uri] = (0, 0)

    index = 0
    for el in root:
        tag = _strip_ns(el.tag)
        if tag not in ELEMENT_TAGS:
            continue
        index += 1
        layer = _parse_element(el, tag, unit, index, scene, media)
        if layer is not None:
            scene.layers.append(layer)

    if scene.duration <= 0:
        ends = [l.end for l in scene.layers if l.end < 1e9]
        scene.duration = max(ends) if ends else 3.0
    return scene


def _parse_fps(value: str) -> float:
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            return float(num) / max(float(den), 1e-9)
        return float(value)
    except (ValueError, TypeError):
        return 30.0


def _parse_element(
    el: ET.Element,
    tag: str,
    unit: float,
    index: int,
    scene: Scene,
    media: dict[str, tuple[int, int]] | None = None,
) -> Layer | None:
    kind = ELEMENT_TAGS[tag]
    eid = _attr(el, "id", str(index))
    name = str(eid)
    start = float(_attr(el, "startTime", 0) or 0) * unit
    end_raw = _attr(el, "endTime")
    end = float(end_raw) * unit if end_raw is not None else scene.duration
    if end <= start:
        end = scene.duration

    layer = Layer(
        kind="group" if tag in ("scene", "group") else kind,
        name=name,
        start=start,
        end=end,
        hidden=str(_attr(el, "hidden", "false")).lower() == "true",
        parent=_attr(el, "parent"),
        blend=(_attr(el, "blending") or "normal").lower(),
    )

    fill_type = (_attr(el, "fillType") or "").lower()
    src = _attr(el, "fillImage") or _attr(el, "src") or _attr(el, "uri")
    if tag == "text":
        layer.kind = "text"
    elif tag in ("scene", "group"):
        layer.kind = "group"
    elif src and (fill_type in ("media", "image", "video", "") or src.startswith("file")):
        layer.kind = "image"
        layer.src = src
    else:
        layer.kind = "solid"

    fill_attr = _attr(el, "fillColor") or _attr(el, "color")
    if fill_attr:
        layer.fill = parse_color(fill_attr)
    layer.media_fill = (_attr(el, "mediaFillMode") or "fill").lower()

    for child in el:
        ctag = _strip_ns(child.tag)
        if ctag == "transform":
            layer.transform = _parse_transform(child, unit)
        elif ctag in ("fillColor", "color"):
            kb = parse_keyable(child, layer.fill, unit)
            layer.fill = parse_color(kb.at(0.0))
            layer._fill_keyable = kb  # type: ignore[attr-defined]
        elif ctag in ("text", "textData", "span"):
            layer.text = _parse_text(child, layer)
        elif ctag in ("stroke", "border", "shadow", "glow", "gradient", "media"):
            continue  # outgoing: decorations are not composited yet
        elif ctag in TRANSFORM_TAGS:
            setattr(layer.transform, ctag, parse_keyable(child, getattr(layer.transform, ctag).value, unit))
        else:
            ref = _parse_effect_any(child, unit)
            if ref:
                layer.effects.append(ref)

    if layer.kind == "text" and layer.text is None:
        layer.text = TextSpec(value=_attr(el, "text") or "Text")
    w_a, h_a = _attr(el, "width"), _attr(el, "height")
    if w_a and h_a:
        layer.size = (int(float(w_a)), int(float(h_a)))
    elif layer.kind == "image":
        dims = (media or {}).get(layer.src or "", (0, 0))
        layer.size = dims if dims[0] > 0 and dims[1] > 0 else (scene.width, scene.height)
    return layer


def _parse_text(el: ET.Element, layer: Layer) -> TextSpec:
    spec = TextSpec(
        value=_attr(el, "value") or _attr(el, "text") or "Text",
        size=float(_attr(el, "size", 120) or 120),
        color=parse_color(_attr(el, "color", "#ffffffff")),
        align=(_attr(el, "align") or "center").lower(),
    )
    if spec.value.startswith("\n"):
        spec.value = spec.value.strip() or "Text"
    return spec


def _parse_effect_any(el: ET.Element, unit: float) -> EffectRef | None:
    """Heuristic: a child tag that is not a known property is an effect entry."""
    name = _strip_ns(el.tag)
    if name in ("kf", "keyframe"):
        return None
    eid = _attr(el, "id") or _attr(el, "effectId") or _attr(el, "src") or _attr(el, "effect")
    if not eid and name in ("effect", "fx", "visualEffect"):
        eid = _attr(el, "type") or _attr(el, "name")
    if not eid:
        return None
    return _parse_effect(el, unit)


def load(path: str) -> Scene:
    with open(path, "rb") as fh:
        return parse_scene(fh.read())
