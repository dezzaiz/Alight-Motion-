"""CPU implementations of the effect families Alight Motion ships as GLSL.

The APK stores 315 effects as fragment shaders (``amrender/data/effects.json``).
Running GLSL needs a GPU; this module covers the effects that can be reproduced
faithfully on the CPU with numpy, and resolves Alight Motion parameter names to
our canonical ones.

Every effect receives float32 RGB in 0..1 and returns the same shape.
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np

EffectFn = Callable[..., np.ndarray]


# --------------------------------------------------------------------------- #
# parameter plumbing
# --------------------------------------------------------------------------- #
ALIASES: dict[str, tuple[str, ...]] = {
    "amount": ("amount", "strength", "intensity", "value", "level", "mix"),
    "brightness": ("brightness", "bright", "luma", "amount", "value"),
    "contrast": ("contrast", "amount", "value"),
    "saturation": ("saturation", "saturate", "amount", "value"),
    "hue": ("huerotate", "hue", "degrees", "angle", "amount"),
    "exposure": ("exposure", "stops", "amount", "value"),
    "gamma": ("gamma", "amount", "value"),
    "black": ("black", "blackpoint", "inblack", "low"),
    "white": ("white", "whitepoint", "inwhite", "high"),
    "radius": ("radius", "size", "amount", "blur", "sigma"),
    "sharpen": ("sharpen", "amount", "strength"),
    "vignette": ("amount", "strength", "intensity", "vignette"),
    "grain": ("amount", "strength", "noise", "intensity"),
    "tint_color": ("color", "tint", "tintcolor", "targetcolor", "col"),
    "pixelate": ("size", "amount", "pixels", "blocksize"),
    "chromatic": ("amount", "strength", "shift", "distance"),
    "glow": ("amount", "strength", "intensity", "radius"),
    "posterize": ("levels", "steps", "amount", "value"),
    "warmth": ("amount", "temperature", "warmth", "value"),
}


def _norm_key(k: str) -> str:
    return k.replace("_", "").replace("-", "").replace(" ", "").lower()


def pget(params: dict[str, Any], name: str, default: float = 0.0) -> float:
    """Fetch a numeric param by canonical name, honouring aliases."""
    flat = {_norm_key(k): v for k, v in params.items()}
    for alias in ALIASES.get(name, (name,)):
        v = flat.get(_norm_key(alias))
        if isinstance(v, (int, float)):
            return float(v)
    # last resort: single numeric param
    nums = [float(v) for v in params.values() if isinstance(v, (int, float))]
    if len(nums) == 1:
        return nums[0]
    return default


def pcolor(params: dict[str, Any], name: str, default=(1, 1, 1)):
    for key in ALIASES.get(name, (name,)):
        v = params.get(key)
        if isinstance(v, (tuple, list)) and len(v) >= 3:
            vals = [float(x) for x in v[:3]]
            return tuple(x / 255.0 if x > 1.0 else x for x in vals)
    return default


def _luma(rgb: np.ndarray) -> np.ndarray:
    return rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


# --------------------------------------------------------------------------- #
# effects
# --------------------------------------------------------------------------- #
def eff_brightness(rgb, params, **kw):
    return np.clip(rgb + pget(params, "brightness", 0.0), 0, 4)


def eff_contrast(rgb, params, **kw):
    c = pget(params, "contrast", 1.0)
    if c > 8:  # AM sometimes stores percent
        c /= 100.0
    return np.clip((rgb - 0.5) * c + 0.5, 0, 4)


def eff_saturation(rgb, params, **kw):
    s = pget(params, "saturation", 1.0)
    if s > 8:
        s /= 100.0
    g = _luma(rgb)[..., None]
    return np.clip(g + (rgb - g) * s, 0, 4)


def eff_huerotate(rgb, params, **kw):
    import colorsys  # noqa: F401  (kept for reference)

    deg = pget(params, "hue", 0.0)
    angle = np.deg2rad(deg)
    cos_a, sin_a = np.cos(angle), np.sin(angle)
    m = np.array(
        [
            [0.213 + cos_a * 0.787 - sin_a * 0.213, 0.715 - cos_a * 0.715 - sin_a * 0.715, 0.072 - cos_a * 0.072 + sin_a * 0.928],
            [0.213 - cos_a * 0.213 + sin_a * 0.143, 0.715 + cos_a * 0.285 + sin_a * 0.140, 0.072 - cos_a * 0.072 - sin_a * 0.283],
            [0.213 - cos_a * 0.213 - sin_a * 0.787, 0.715 - cos_a * 0.715 + sin_a * 0.715, 0.072 + cos_a * 0.928 + sin_a * 0.072],
        ],
        dtype=np.float32,
    )
    return np.clip(rgb @ m.T, 0, 4)


def eff_exposure(rgb, params, **kw):
    ev = pget(params, "exposure", 0.0)
    if abs(ev) > 8:
        ev /= 100.0
    return np.clip(rgb * (2.0 ** ev), 0, 8)


def eff_gamma(rgb, params, **kw):
    g = pget(params, "gamma", 1.0)
    if g <= 0.01:
        g = 0.01
    return np.clip(np.power(np.clip(rgb, 0, 1), 1.0 / g), 0, 4)


def eff_levels(rgb, params, **kw):
    lo = pget(params, "black", 0.0)
    hi = pget(params, "white", 1.0)
    if hi <= lo:
        hi = lo + 1e-3
    return np.clip((rgb - lo) / (hi - lo), 0, 4)


def eff_invert(rgb, params, **kw):
    amt = pget(params, "amount", 1.0)
    return np.clip(rgb * (1 - amt) + (1.0 - rgb) * amt, 0, 4)


def eff_grayscale(rgb, params, **kw):
    amt = pget(params, "amount", 1.0)
    g = _luma(rgb)[..., None]
    return np.clip(rgb * (1 - amt) + g * amt, 0, 4)


def eff_sepia(rgb, params, **kw):
    amt = pget(params, "amount", 1.0)
    m = np.array(
        [[0.393, 0.769, 0.189], [0.349, 0.686, 0.168], [0.272, 0.534, 0.131]],
        dtype=np.float32,
    )
    return np.clip(rgb * (1 - amt) + (rgb @ m.T) * amt, 0, 4)


def eff_posterize(rgb, params, **kw):
    n = max(2.0, pget(params, "posterize", 4.0))
    if n < 2:
        n = 2
    return np.clip(np.floor(np.clip(rgb, 0, 1) * n) / (n - 1), 0, 1)


def eff_threshold(rgb, params, **kw):
    th = pget(params, "amount", 0.5)
    g = _luma(rgb)[..., None]
    return np.clip((g > th).astype(np.float32) * np.ones_like(rgb), 0, 1)


def _box_blur(rgb: np.ndarray, radius: int) -> np.ndarray:
    if radius < 1:
        return rgb
    k = radius * 2 + 1
    pad = np.pad(rgb, ((radius, radius), (radius, radius), (0, 0)), mode="edge")
    acc = np.zeros_like(pad)
    # separable box blur via cumulative sums for speed
    cs = np.cumsum(pad, axis=0)
    cs = np.concatenate([np.zeros((1, pad.shape[1], pad.shape[2]), np.float32), cs], axis=0)
    acc = (cs[k:] - cs[:-k])
    cs = np.cumsum(acc, axis=1)
    cs = np.concatenate([np.zeros((acc.shape[0], 1, acc.shape[2]), np.float32), cs], axis=1)
    acc = (cs[:, k:] - cs[:, :-k]) / float(k * k)
    return acc[: rgb.shape[0], : rgb.shape[1]]


def eff_blur(rgb, params, **kw):
    r = pget(params, "radius", 4.0)
    if r > 64:
        r /= 100.0
    return _box_blur(rgb, int(round(r)))


def eff_sharpen(rgb, params, **kw):
    amt = pget(params, "sharpen", 1.0)
    if amt > 8:
        amt /= 100.0
    blurred = _box_blur(rgb, 1)
    return np.clip(rgb + (rgb - blurred) * amt, 0, 4)


def eff_vignette(rgb, params, **kw):
    h, w = rgb.shape[:2]
    amt = pget(params, "vignette", 0.6)
    if amt > 1.5:
        amt /= 100.0
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = (xx / max(w - 1, 1) - 0.5) * 2
    dy = (yy / max(h - 1, 1) - 0.5) * 2
    d = np.sqrt(dx * dx + dy * dy) / np.sqrt(2)
    mask = np.clip(1.0 - amt * d ** 2, 0, 1)[..., None]
    return np.clip(rgb * mask, 0, 4)


def eff_grain(rgb, params, seed=0, **kw):
    amt = pget(params, "grain", 0.08)
    if amt > 1:
        amt /= 100.0
    rng = np.random.default_rng(seed)
    noise = rng.normal(0.0, amt, rgb.shape[:2]).astype(np.float32)[..., None]
    return np.clip(rgb + noise, 0, 4)


def eff_tint(rgb, params, **kw):
    color = pcolor(params, "tint_color", (1, 0.3, 0.3))
    amt = pget(params, "amount", 0.5)
    if amt > 1:
        amt /= 100.0
    g = _luma(rgb)[..., None]
    tinted = g * np.array(color, dtype=np.float32)
    return np.clip(rgb * (1 - amt) + tinted * amt, 0, 4)


def eff_warmth(rgb, params, **kw):
    amt = pget(params, "warmth", 0.0)
    if abs(amt) > 4:
        amt /= 100.0
    gain = np.array([1.0 + 0.25 * amt, 1.0, 1.0 - 0.25 * amt], dtype=np.float32)
    return np.clip(rgb * gain, 0, 4)


def eff_pixelate(rgb, params, **kw):
    size = int(max(1, round(pget(params, "pixelate", 8.0))))
    if size < 2:
        return rgb
    h, w = rgb.shape[:2]
    small = rgb[::size, ::size]
    ys = np.minimum(np.arange(h) // size, small.shape[0] - 1)
    xs = np.minimum(np.arange(w) // size, small.shape[1] - 1)
    return small[ys][:, xs]


def eff_chromatic(rgb, params, **kw):
    amt = int(round(pget(params, "chromatic", 4.0)))
    if amt < 1:
        return rgb
    out = rgb.copy()
    out[..., 0] = np.roll(rgb[..., 0], amt, axis=1)
    out[..., 2] = np.roll(rgb[..., 2], -amt, axis=1)
    return np.clip(out, 0, 4)


def eff_glow(rgb, params, **kw):
    amt = pget(params, "glow", 0.5)
    if amt > 1:
        amt /= 100.0
    r = int(max(2, round(pget(params, "radius", 12.0))))
    bright = np.clip(rgb - 0.6, 0, 1) * 2.5
    halo = _box_blur(bright, r)
    return np.clip(rgb + halo * amt, 0, 4)


def eff_shake(rgb, params, t=0.0, **kw):  # geometry effect handled in renderer
    return rgb


REGISTRY: dict[str, EffectFn] = {
    "brightness": eff_brightness,
    "contrast": eff_contrast,
    "saturation": eff_saturation,
    "hue": eff_huerotate,
    "huerotate": eff_huerotate,
    "exposure": eff_exposure,
    "gamma": eff_gamma,
    "levels": eff_levels,
    "invert": eff_invert,
    "grayscale": eff_grayscale,
    "sepia": eff_sepia,
    "posterize": eff_posterize,
    "threshold": eff_threshold,
    "blur": eff_blur,
    "gaussianblur": eff_blur,
    "sharpen": eff_sharpen,
    "vignette": eff_vignette,
    "grain": eff_grain,
    "noise": eff_grain,
    "tint": eff_tint,
    "colorize": eff_tint,
    "warmth": eff_warmth,
    "temperature": eff_warmth,
    "pixelate": eff_pixelate,
    "chromatic": eff_chromatic,
    "chromaticaberration": eff_chromatic,
    "glow": eff_glow,
}

# Alight Motion effect id -> our implementation key.
ID_MAP = {
    "com.alightcreative.blend.overlay": None,  # handled as blend mode
    "com.alightcreative.effects.brightnesscontrast": "brightness",
    "com.alightcreative.effects.brightness": "brightness",
    "com.alightcreative.effects.contrast": "contrast",
    "com.alightcreative.effects.saturation": "saturation",
    "com.alightcreative.effects.hueshift": "hue",
    "com.alightcreative.effects.invert": "invert",
    "com.alightcreative.effects.grayscale": "grayscale",
    "com.alightcreative.effects.posterize": "posterize",
    "com.alightcreative.effects.blur": "blur",
    "com.alightcreative.effects.vignette": "vignette",
    "com.alightcreative.effects.grain": "grain",
    "com.alightcreative.effects.pixelate": "pixelate",
}


def resolve(effect_id: str) -> EffectFn | None:
    """Map an Alight Motion effect id to a CPU implementation (or None)."""
    if effect_id in ID_MAP:
        key = ID_MAP[effect_id]
        return REGISTRY.get(key) if key else None
    tail = effect_id.rsplit(".", 1)[-1].replace("-", "").replace("_", "").lower()
    if tail in REGISTRY:
        return REGISTRY[tail]
    for key in REGISTRY:
        if key in tail or tail in key:
            return REGISTRY[key]
    return None
