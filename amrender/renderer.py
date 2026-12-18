"""Frame compositor: evaluates keyframes, warps layers, blends and grades.

This is the CPU renderer that turns a parsed Alight-Motion style scene into
actual pixels, so the API can answer ``preset + image -> png/mp4``.
"""
from __future__ import annotations

import math
import os
import subprocess
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import effects as fx
from .model import Layer, ResolvedTransform, Scene, TextSpec

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
FONT_CJK = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
]


# --------------------------------------------------------------------------- #
# 2x3 affine helpers
# --------------------------------------------------------------------------- #
def mat_mul(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Compose two 2x3 affine matrices (a applied after b)."""
    m = np.eye(3, dtype=np.float64)
    m[:2, :3] = a
    n = np.eye(3, dtype=np.float64)
    n[:2, :3] = b
    return (m @ n)[:2, :3]


def mat_from_transform(tr: ResolvedTransform) -> np.ndarray:
    """Local -> scene matrix for a layer."""
    rot = math.radians(tr.rotation)
    cos_a, sin_a = math.cos(rot), math.sin(rot)
    sx = tr.scale[0] * tr.size
    sy = tr.scale[1] * tr.size
    r = np.array([[cos_a, -sin_a], [sin_a, cos_a]], dtype=np.float64)
    lin = r @ np.array([[sx, 0.0], [0.0, sy]], dtype=np.float64)
    m = np.zeros((2, 3), dtype=np.float64)
    m[:2, :2] = lin
    m[:, 2] = np.array(tr.location, dtype=np.float64)
    return m


def mat_invert(m: np.ndarray) -> np.ndarray:
    a, b, c = m[0]
    d, e, f = m[1]
    det = a * e - b * d
    if abs(det) < 1e-12:
        return np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    ia, ib = e / det, -b / det
    id_, ie = -d / det, a / det
    return np.array(
        [[ia, ib, -(ia * c + ib * f)], [id_, ie, -(id_ * c + ie * f)]], dtype=np.float64
    )


# --------------------------------------------------------------------------- #
# blend modes
# --------------------------------------------------------------------------- #
def _blend_arrays(base: np.ndarray, top: np.ndarray, mode: str) -> np.ndarray:
    mode = (mode or "normal").lower().replace("_", "-")
    if mode in ("normal", "source-over", ""):
        return top
    b, t = base, top
    if mode in ("add", "linear-dodge", "plus"):
        out = b + t
    elif mode == "multiply":
        out = b * t
    elif mode == "screen":
        out = 1 - (1 - b) * (1 - t)
    elif mode == "overlay":
        out = np.where(b <= 0.5, 2 * b * t, 1 - 2 * (1 - b) * (1 - t))
    elif mode == "soft-light":
        out = np.where(
            t <= 0.5,
            b - (1 - 2 * t) * b * (1 - b),
            b + (2 * t - 1) * (np.where(b <= 0.25, ((16 * b - 12) * b + 4) * b, np.sqrt(b)) - b),
        )
    elif mode == "hard-light":
        out = np.where(t <= 0.5, 2 * b * t, 1 - 2 * (1 - b) * (1 - t))
    elif mode == "difference":
        out = np.abs(b - t)
    elif mode == "exclusion":
        out = b + t - 2 * b * t
    elif mode == "lighten":
        out = np.maximum(b, t)
    elif mode == "darken":
        out = np.minimum(b, t)
    elif mode == "color-dodge":
        out = np.where(t >= 1.0, 1.0, np.minimum(1.0, b / np.maximum(1e-6, 1 - t)))
    elif mode == "color-burn":
        out = np.where(t <= 0.0, 0.0, 1 - np.minimum(1.0, (1 - b) / np.maximum(1e-6, t)))
    elif mode in ("hue", "saturation", "color", "luminosity"):
        out = _blend_hsl(b, t, mode)
    else:
        out = t
    return np.clip(out, 0, 4)


def _rgb_to_hsv(rgb: np.ndarray) -> np.ndarray:
    mx = rgb.max(axis=-1)
    mn = rgb.min(axis=-1)
    d = mx - mn
    h = np.zeros_like(mx)
    mask = d > 1e-9
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    with np.errstate(invalid="ignore", divide="ignore"):
        idx = (mx == r) & mask
        h[idx] = ((g[idx] - b[idx]) / d[idx]) % 6
        idx = (mx == g) & mask
        h[idx] = (b[idx] - r[idx]) / d[idx] + 2
        idx = (mx == b) & mask
        h[idx] = (r[idx] - g[idx]) / d[idx] + 4
    h = h / 6.0
    s = np.where(mx > 1e-9, d / np.maximum(mx, 1e-9), 0.0)
    return np.stack([h, s, mx], axis=-1)


def _hsv_to_rgb(hsv: np.ndarray) -> np.ndarray:
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    i = np.floor(h * 6.0)
    f = h * 6.0 - i
    p = v * (1 - s)
    q = v * (1 - f * s)
    t = v * (1 - (1 - f) * s)
    i = i.astype(np.int32) % 6
    out = np.zeros(hsv.shape[:-1] + (3,), dtype=np.float32)
    for k, (r, g, b) in enumerate(
        [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)]
    ):
        m = i == k
        out[..., 0][m] = r[m]
        out[..., 1][m] = g[m]
        out[..., 2][m] = b[m]
    return out


def _blend_hsl(b: np.ndarray, t: np.ndarray, mode: str) -> np.ndarray:
    hb = _rgb_to_hsv(b)
    ht = _rgb_to_hsv(t)
    out = hb.copy()
    if mode == "hue":
        out[..., 0] = ht[..., 0]
    elif mode == "saturation":
        out[..., 1] = ht[..., 1]
    elif mode == "color":
        out[..., 0] = ht[..., 0]
        out[..., 1] = ht[..., 1]
    elif mode == "luminosity":
        out[..., 2] = ht[..., 2]
    return _hsv_to_rgb(out)


# --------------------------------------------------------------------------- #
# layer source bitmaps
# --------------------------------------------------------------------------- #
def _font(size: int, bold: bool = False, text: str = "") -> ImageFont.FreeTypeFont:
    needs_cjk = any(ord(ch) > 0x2E80 for ch in text)
    if needs_cjk:
        for path in FONT_CJK:
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    pass
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                pass
    return ImageFont.load_default()


def build_text_image(spec: TextSpec) -> Image.Image:
    font = _font(max(8, int(spec.size)), spec.bold, spec.value)
    lines = spec.value.split("\n")
    pad = int(spec.size * 0.25)
    widths, heights = [], []
    probe = Image.new("RGBA", (8, 8))
    draw = ImageDraw.Draw(probe)
    for line in lines:
        box = draw.textbbox((0, 0), line or " ", font=font)
        widths.append(box[2] - box[0])
        heights.append(box[3] - box[1])
    w = max(widths or [1]) + pad * 2
    line_h = int(max(heights or [1]) * spec.line_spacing)
    h = line_h * len(lines) + pad * 2
    img = Image.new("RGBA", (max(1, w), max(1, h)), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    color = tuple(int(round(c * 255)) for c in spec.color)
    for i, line in enumerate(lines):
        box = draw.textbbox((0, 0), line or " ", font=font)
        lw = box[2] - box[0]
        x = pad
        if spec.align == "center":
            x = (w - lw) / 2 - box[0]
        elif spec.align == "right":
            x = w - lw - pad - box[0]
        draw.text((x, pad + i * line_h - box[1]), line, font=font, fill=color)
    return img


def build_solid_image(layer: Layer) -> Image.Image:
    w, h = layer.size
    color = tuple(int(round(c * 255)) for c in layer.fill)
    img = Image.new("RGBA", (max(1, w), max(1, h)), color)
    if layer.shape == "ellipse":
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).ellipse((0, 0, img.size[0] - 1, img.size[1] - 1), fill=255)
        img.putalpha(mask.point(lambda v: int(v * layer.fill[3])))
    elif layer.radius > 0:
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, img.size[0] - 1, img.size[1] - 1), radius=int(layer.radius), fill=255
        )
        img.putalpha(mask.point(lambda v: int(v * layer.fill[3])))
    return img


def fit_image(img: Image.Image, box: tuple[int, int], mode: str) -> Image.Image:
    """mediaFillMode: fill(crop) | fit(letterbox) | stretch."""
    bw, bh = box
    if mode in ("stretch", "fill"):  # AM "fill" stretches to bounds
        return img.resize((max(1, bw), max(1, bh)), Image.LANCZOS)
    scale = min(bw / img.width, bh / img.height)
    new = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
    resized = img.resize(new, Image.LANCZOS)
    canvas = Image.new("RGBA", (max(1, bw), max(1, bh)), (0, 0, 0, 0))
    canvas.paste(resized, ((bw - new[0]) // 2, (bh - new[1]) // 2), resized)
    return canvas


# --------------------------------------------------------------------------- #
# renderer
# --------------------------------------------------------------------------- #
class Renderer:
    def __init__(
        self,
        scene: Scene,
        input_image: str | Image.Image | None = None,
        scale: float = 1.0,
    ):
        self.scene = scene
        self.input = input_image
        self.scale = max(0.05, min(4.0, float(scale)))
        # H.264 + yuv420p needs even dimensions, so round down to even
        self.width = max(2, int(round(scene.width * self.scale)) // 2 * 2)
        self.height = max(2, int(round(scene.height * self.scale)) // 2 * 2)
        self._cache: dict[Any, Image.Image] = {}

    # -- source ------------------------------------------------------------- #
    def _load_input(self) -> Image.Image | None:
        if self.input is None:
            return None
        if isinstance(self.input, Image.Image):
            return self.input.convert("RGBA")
        key = ("input", self.input)
        if key not in self._cache:
            self._cache[key] = Image.open(self.input).convert("RGBA")
        return self._cache[key]

    def _layer_image(self, layer: Layer) -> Image.Image:
        if layer.kind == "text" and layer.text is not None:
            spec = layer.text
            key = ("text", spec.value, spec.size, spec.font, spec.align, spec.color)
            if key not in self._cache:
                self._cache[key] = build_text_image(spec)
            return self._cache[key]
        if layer.kind == "image":
            if layer.src in (None, "$INPUT", "input", "") and self.input is not None:
                img = self._load_input()
            else:
                try:
                    img = Image.open(layer.src).convert("RGBA")
                except Exception:
                    img = None
            if img is None:
                return build_solid_image(layer)
            if layer.size != (img.width, img.height):
                if layer.media_fill == "fit":
                    img = fit_image(img, layer.size, "fit")
                elif layer.media_fill == "original":
                    pass
                else:
                    img = img.resize(layer.size, Image.LANCZOS)
            return img
        return build_solid_image(layer)

    # -- world matrices ----------------------------------------------------- #
    def _world_matrix(self, layer: Layer, t: float, size: tuple[int, int] | None = None) -> np.ndarray:
        by_name = {l.name: l for l in self.scene.layers}
        chain: list[Layer] = []
        cur: Layer | None = layer
        guard = 0
        while cur is not None and guard < 32:
            chain.append(cur)
            cur = by_name.get(cur.parent) if cur.parent else None
            guard += 1
        m = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
        for lyr in reversed(chain):
            lyr_size = None if lyr is not layer else size
            m = mat_mul(m, _local_matrix(lyr, lyr.transform.at(t), lyr_size))
        if abs(self.scale - 1.0) > 1e-6:
            m = mat_mul(np.array([[self.scale, 0.0, 0.0], [0.0, self.scale, 0.0]]), m)
        return m

    # -- main --------------------------------------------------------------- #
    def render_frame(self, t: float) -> Image.Image:
        sc = self.scene
        W, H = self.width, self.height
        canvas = np.zeros((H, W, 4), dtype=np.float32)
        bg = sc.background
        canvas[..., :3] = bg[:3]
        canvas[..., 3] = bg[3]

        by_name = {l.name: l for l in sc.layers}
        for layer in sc.layers:
            # inherited visibility from parents
            if layer.kind == "group" or layer.kind == "null":
                continue
            if not self._visible(layer, by_name, t):
                continue
            src = self._layer_image(layer)
            rgba = self._apply_effects(layer, src, t)
            m = self._world_matrix(layer, t, src.size)
            alpha = float(np.clip(self._inherited_opacity(layer, by_name, t), 0, 1))
            canvas = self._composite(canvas, rgba, m, alpha, layer.blend)
        return _to_pil(canvas)

    def _visible(self, layer: Layer, by_name: dict[str, Layer], t: float) -> bool:
        cur = layer
        guard = 0
        while cur is not None:
            if not cur.visible_at(t):
                return False
            cur = by_name.get(cur.parent) if cur.parent else None
            guard += 1
            if guard > 32:
                break
        return True

    def _inherited_opacity(self, layer: Layer, by_name: dict[str, Layer], t: float) -> float:
        op = 1.0
        cur = layer
        guard = 0
        while cur is not None:
            op *= float(cur.transform.at(t).opacity)
            cur = by_name.get(cur.parent) if cur.parent else None
            guard += 1
            if guard > 32:
                break
        return op

    def _apply_effects(self, layer: Layer, img: Image.Image, t: float) -> Image.Image:
        if not layer.effects:
            return img
        arr = np.asarray(img, dtype=np.float32) / 255.0
        rgb, alpha = arr[..., :3].copy(), arr[..., 3:].copy()
        for ref in layer.effects:
            if not ref.enabled:
                continue
            fn = fx.resolve(ref.effect_id)
            if fn is None:
                continue
            params = ref.params_at(t)
            rgb = fn(rgb, params, seed=int(t * 1000) + hash(ref.effect_id) % 1000, t=t)
        out = np.concatenate([np.clip(rgb, 0, 1), alpha], axis=-1)
        return Image.fromarray((out * 255).astype(np.uint8), "RGBA")

    def _composite(
        self,
        canvas: np.ndarray,
        layer_img: Image.Image,
        m: np.ndarray,
        opacity: float,
        blend: str,
    ) -> np.ndarray:
        H, W = canvas.shape[:2]
        if opacity <= 0.001:
            return canvas
        inv = mat_invert(m)
        data = (inv[0, 0], inv[0, 1], inv[0, 2], inv[1, 0], inv[1, 1], inv[1, 2])
        warped = layer_img.transform(
            (W, H), Image.AFFINE, data, resample=Image.BICUBIC, fillcolor=(0, 0, 0, 0)
        )
        top = np.asarray(warped, dtype=np.float32) / 255.0
        ta = top[..., 3:4] * opacity
        base_premult = canvas[..., :3] * canvas[..., 3:4]
        top_rgb = top[..., :3]
        blended = _blend_arrays(
            np.where(canvas[..., 3:4] > 1e-6, canvas[..., :3] / np.maximum(canvas[..., 3:4], 1e-6), 0.0),
            top_rgb,
            blend,
        )
        out_rgb = base_premult + (blended * ta) - base_premult * ta
        out_a = canvas[..., 3:4] + ta * (1 - canvas[..., 3:4])
        out_rgb = np.where(out_a > 1e-6, out_rgb / np.maximum(out_a, 1e-6), 0.0)
        out = np.concatenate([np.clip(out_rgb, 0, 1), np.clip(out_a, 0, 1)], axis=-1)
        return out

    # -- output ------------------------------------------------------------- #
    def render_png(self, t: float, path: str) -> str:
        img = self.render_frame(t)
        img.save(path)
        return path

    def render_video(self, path: str, crf: int = 20, preset: str = "medium") -> str:
        sc = self.scene
        ff = _ffmpeg_bin()
        cmd = [
            ff, "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{self.width}x{self.height}",
            "-r", f"{sc.fps}",
            "-i", "-",
            "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            path,
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        try:
            for i in range(sc.frame_count):
                t = i / sc.fps
                frame = self.render_frame(t)
                proc.stdin.write(np.asarray(frame.convert("RGBA"), dtype=np.uint8).tobytes())
        finally:
            proc.stdin.close()
            err = proc.stderr.read() if proc.stderr else b""
            proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {err.decode('utf-8', 'ignore')[:400]}")
        return path


def _local_matrix(
    layer: Layer, tr: ResolvedTransform, size: tuple[int, int] | None = None
) -> np.ndarray:
    """Layer -> parent matrix.

    ``location`` is the scene position of the layer's anchor (its centre by
    default), ``pivot`` offsets that anchor inside the layer, ``scale`` and
    ``rotation`` happen around it. ``size`` is the real pixel size of the layer
    bitmap, so text layers (whose box is only known after rasterising) centre
    correctly.
    """
    if layer.kind in ("group", "null"):
        center = np.zeros(2, dtype=np.float64)
    else:
        real = size or layer.size
        center = np.array([real[0] / 2.0, real[1] / 2.0], dtype=np.float64)

    rot = math.radians(tr.rotation)
    cos_a, sin_a = math.cos(rot), math.sin(rot)
    sx = tr.scale[0] * tr.size
    sy = tr.scale[1] * tr.size
    lin = np.array([[cos_a * sx, -sin_a * sy], [sin_a * sx, cos_a * sy]], dtype=np.float64)
    anchor = center + np.array(tr.pivot, dtype=np.float64)
    loc = np.array(tr.location, dtype=np.float64)
    m = np.zeros((2, 3), dtype=np.float64)
    m[:, :2] = lin
    m[:, 2] = loc - lin @ anchor
    return m


def _to_pil(arr: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(arr, 0, 1) * 255).astype(np.uint8), "RGBA")


def _ffmpeg_bin() -> str:
    from shutil import which

    return which("ffmpeg") or "ffmpeg"
