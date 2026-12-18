"""Core data model: scenes, layers, keyable properties, transforms."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence


# --------------------------------------------------------------------------- #
# Easing
# --------------------------------------------------------------------------- #
def _clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def _cubic_bezier(p1x: float, p1y: float, p2x: float, p2y: float):
    """CSS style cubic-bezier easing (Newton iteration on x)."""

    def bx(t: float) -> float:
        return 3 * (1 - t) ** 2 * t * p1x + 3 * (1 - t) * t ** 2 * p2x + t ** 3

    def by(t: float) -> float:
        return 3 * (1 - t) ** 2 * t * p1y + 3 * (1 - t) * t ** 2 * p2y + t ** 3

    def dbx(t: float) -> float:
        return (
            3 * (1 - t) ** 2 * p1x
            + 6 * (1 - t) * t * (p2x - p1x)
            + 3 * t ** 2 * (1 - p2x)
        )

    def ease(u: float) -> float:
        u = _clamp01(u)
        if u <= 0.0:
            return 0.0
        if u >= 1.0:
            return 1.0
        t = u
        for _ in range(8):
            x = bx(t) - u
            if abs(x) < 1e-6:
                break
            d = dbx(t)
            if abs(d) < 1e-6:
                break
            t -= x / d
        return by(t)

    return ease


_EASINGS: dict[str, Any] = {
    "linear": lambda u: u,
    "step": lambda u: 0.0 if u < 1.0 else 1.0,
    "ease": _cubic_bezier(0.25, 0.1, 0.25, 1.0),
    "easein": lambda u: u * u,
    "easeout": lambda u: 1 - (1 - u) ** 2,
    "easeinout": lambda u: 2 * u * u if u < 0.5 else 1 - (-2 * u + 2) ** 2 / 2,
    "easeinoutcubic": lambda u: 4 * u ** 3 if u < 0.5 else 1 - (-2 * u + 2) ** 3 / 2,
    "easeoutcubic": lambda u: 1 - (1 - u) ** 3,
    "easeincubic": lambda u: u ** 3,
    "easeoutquad": lambda u: 1 - (1 - u) ** 2,
    "easeinquad": lambda u: u * u,
    "easeoutquart": lambda u: 1 - (1 - u) ** 4,
    "easeinoutquad": lambda u: 2 * u * u if u < 0.5 else 1 - (-2 * u + 2) ** 2 / 2,
    "easeoutexpo": lambda u: 1.0 if u >= 1 else 1 - 2 ** (-10 * u),
    "easeinexpo": lambda u: 0.0 if u <= 0 else 2 ** (10 * u - 10),
    "easeoutback": lambda u: 1 + 2.70158 * (u - 1) ** 3 + 1.70158 * (u - 1) ** 2,
    "easeinback": lambda u: 2.70158 * u ** 3 - 1.70158 * u ** 2,
    "easeoutelastic": lambda u: 1.0
    if u in (0.0, 1.0)
    else 2 ** (-10 * u) * math.sin((u * 10 - 0.75) * (2 * math.pi / 3)) + 1,
    "easeinoutcirc": lambda u: (
        1 - math.sqrt(max(0.0, 1 - (2 * u) ** 2))
        if u >= 0.5
        else (1 - math.sqrt(max(0.0, 1 - (2 * u) ** 2))) / 2
    ),
    "smooth": lambda u: u * u * (3 - 2 * u),
}


def get_easing(name: str | None):
    """Resolve an easing name coming from a preset.

    Unknown names degrade to smoothstep so a preset never fails to render.
    Supports ``cubic-bezier(a,b,c,d)`` / ``cubic(...)`` strings.
    """
    if not name:
        return _EASINGS["linear"]
    key = name.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
    if key in _EASINGS:
        return _EASINGS[key]
    for prefix in ("cubicbezier(", "cubic(", "bezier("):
        if key.startswith(prefix) and key.endswith(")"):
            try:
                nums = [float(v) for v in key[len(prefix) : -1].split(",")]
                if len(nums) == 4:
                    return _cubic_bezier(*nums)
            except ValueError:
                pass
    # AM serialises some easings as name with a payload, e.g. "easeInOut.3"
    for known, fn in _EASINGS.items():
        if key.startswith(known):
            return fn
    return _EASINGS["smooth"]


def lerp(a, b, u: float):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a + (b - a) * u
    return tuple(av + (bv - av) * u for av, bv in zip(a, b))


# --------------------------------------------------------------------------- #
# Keyable property
# --------------------------------------------------------------------------- #
@dataclass
class Keyable:
    """A property that may be static or animated.

    ``keys`` holds ``(time_seconds, value, easing_name)`` triples. ``easing_name``
    applies to the segment that *starts* at that key (Alight stores the easing on
    the keyframe the segment leaves).
    """

    value: Any
    keys: list[tuple[float, Any, str | None]] = field(default_factory=list)

    # -- factory helpers ---------------------------------------------------- #
    @classmethod
    def const(cls, value: Any) -> "Keyable":
        return cls(value=value, keys=[])

    @classmethod
    def from_list(cls, data: Sequence, default: Any = 0.0) -> "Keyable":
        """Accepts [x, y], a scalar, or {"keys": [...], "easing": "..."}."""
        if isinstance(data, Keyable):
            return data
        if isinstance(data, dict):
            raw = data.get("keys") or data.get("kf") or []
            default_easing = data.get("easing")
            keys = []
            for k in raw:
                if isinstance(k, dict):
                    t = float(k.get("t", k.get("time", 0.0)))
                    v = k.get("v", k.get("value", default))
                    keys.append((t, _as_value(v), k.get("e", default_easing)))
                else:
                    t, v = float(k[0]), k[1]
                    e = k[2] if len(k) > 2 else default_easing
                    keys.append((t, _as_value(v), e))
            keys.sort(key=lambda kk: kk[0])
            return cls(value=keys[0][1] if keys else default, keys=keys)
        if isinstance(data, (int, float)):
            return cls.const(float(data))
        return cls.const(_as_value(data))

    # -- evaluation --------------------------------------------------------- #
    def at(self, t: float) -> Any:
        if not self.keys:
            return self.value
        keys = self.keys
        if t <= keys[0][0]:
            return keys[0][1]
        if t >= keys[-1][0]:
            return keys[-1][1]
        for i in range(len(keys) - 1):
            t0, v0, e0 = keys[i]
            t1, v1, _ = keys[i + 1]
            if t0 <= t <= t1:
                span = t1 - t0
                u = 0.0 if span <= 1e-9 else (t - t0) / span
                return lerp(v0, v1, get_easing(e0)(u))
        return keys[-1][1]


def _as_value(v):
    if isinstance(v, str):
        v = v.strip()
        if v.startswith("#"):
            return parse_color(v)
        if "," in v:
            try:
                return tuple(float(p) for p in v.split(","))
            except ValueError:
                return v
        try:
            return float(v)
        except ValueError:
            return v
    if isinstance(v, list):
        return tuple(_num(x) for x in v)
    return v


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return x


def parse_color(value, order: str = "argb") -> tuple[float, float, float, float]:
    """Hex / list colour -> rgba floats 0..1.

    ``order`` selects the 8-digit byte order:
      * ``argb`` - Alight Motion (``#AARRGGBB``, Android convention)
      * ``rgba`` - CSS / JSON presets (``#RRGGBBAA``)
    """
    if isinstance(value, (tuple, list)):
        vals = [float(v) for v in value]
        if len(vals) == 3:
            vals.append(1.0)
        if max(vals) > 1.0:
            vals = [v / 255.0 for v in vals]
        return tuple(vals)  # type: ignore[return-value]
    if not isinstance(value, str):
        return (1.0, 1.0, 1.0, 1.0)
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        if len(s) == 8:
            if order == "argb":
                a, r, g, b = (int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4, 6))
            else:
                r, g, b, a = (int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4, 6))
            return (r, g, b, a)
        if len(s) == 6:
            r, g, b = (int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
            return (r, g, b, 1.0)
    except ValueError:
        pass
    return (1.0, 1.0, 1.0, 1.0)


def parse_color_css(value) -> tuple[float, float, float, float]:
    """``#RRGGBBAA`` colours as used by the JSON preset format."""
    return parse_color(value, order="rgba")


# --------------------------------------------------------------------------- #
# Transform / layer / scene
# --------------------------------------------------------------------------- #
@dataclass
class Transform:
    location: Keyable = field(default_factory=lambda: Keyable.const((0.0, 0.0)))
    pivot: Keyable = field(default_factory=lambda: Keyable.const((0.0, 0.0)))
    scale: Keyable = field(default_factory=lambda: Keyable.const((1.0, 1.0)))
    rotation: Keyable = field(default_factory=lambda: Keyable.const(0.0))
    opacity: Keyable = field(default_factory=lambda: Keyable.const(1.0))
    skew: Keyable = field(default_factory=lambda: Keyable.const((0.0, 0.0)))
    size: float = 1.0

    def at(self, t: float) -> "ResolvedTransform":
        return ResolvedTransform(
            location=_vec2(self.location.at(t)),
            pivot=_vec2(self.pivot.at(t)),
            scale=_vec2(self.scale.at(t)),
            rotation=float(self.rotation.at(t) or 0.0),
            opacity=float(self.opacity.at(t) or 0.0),
            skew=_vec2(self.skew.at(t)),
            size=self.size,
        )


@dataclass
class ResolvedTransform:
    location: tuple[float, float]
    pivot: tuple[float, float]
    scale: tuple[float, float]
    rotation: float
    opacity: float
    skew: tuple[float, float] = (0.0, 0.0)
    size: float = 1.0


def _vec2(v) -> tuple[float, float]:
    if isinstance(v, (tuple, list)):
        if len(v) >= 2:
            return (float(v[0]), float(v[1]))
        if len(v) == 1:
            return (float(v[0]), 0.0)
    try:
        return (float(v), float(v))
    except (TypeError, ValueError):
        return (0.0, 0.0)


@dataclass
class EffectRef:
    """One entry of a layer's visual-effect stack."""

    effect_id: str
    params: dict[str, Keyable] = field(default_factory=dict)
    enabled: bool = True

    def params_at(self, t: float) -> dict[str, Any]:
        return {k: v.at(t) for k, v in self.params.items()}


@dataclass
class TextSpec:
    value: str = "Text"
    size: float = 120.0
    color: tuple[float, float, float, float] = (1, 1, 1, 1)
    font: str | None = None
    align: str = "center"
    tracking: float = 0.0
    line_spacing: float = 1.1
    bold: bool = False


@dataclass
class Layer:
    kind: str = "solid"  # image | solid | text | group
    name: str = ""
    start: float = 0.0
    end: float = 1e9
    hidden: bool = False
    parent: str | None = None
    transform: Transform = field(default_factory=Transform)
    effects: list[EffectRef] = field(default_factory=list)
    blend: str = "normal"
    fill: tuple[float, float, float, float] = (1, 1, 1, 1)
    src: str | None = None            # image path or "$INPUT"
    media_fill: str = "fill"          # fill | fit | stretch
    size: tuple[int, int] = (400, 400)
    text: TextSpec | None = None
    shape: str = "rect"               # rect | ellipse
    radius: float = 0.0

    def visible_at(self, t: float) -> bool:
        return not self.hidden and self.start <= t <= self.end


@dataclass
class Scene:
    width: int = 1080
    height: int = 1080
    fps: float = 30.0
    duration: float = 3.0
    background: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    layers: list[Layer] = field(default_factory=list)
    name: str = "scene"
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def frame_count(self) -> int:
        return max(1, int(round(self.duration * self.fps)) + 1)
