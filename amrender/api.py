"""FastAPI service: preset + image -> png / mp4.

    uvicorn amrender.api:app --host 0.0.0.0 --port 8000

Endpoints
    GET  /health
    GET  /presets                 list bundled example presets
    GET  /effects                 effect catalogue (315 from the APK + our CPU coverage)
    POST /render                  multipart: preset?, image?, time, format -> image
    POST /render/video            multipart: preset?, image? -> mp4
    POST /preset/inspect          multipart: preset -> parsed scene as JSON
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from . import Renderer, load_preset, parse_preset
from . import effects as fx
from .model import Scene

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
EXAMPLES_DIR = BASE_DIR.parent / "examples"
OUT_DIR = Path(os.environ.get("AMR_OUTPUT_DIR", "/tmp/amrender-out"))
OUT_DIR.mkdir(parents=True, exist_ok=True)

API_KEY = os.environ.get("AMR_API_KEY")
MAX_SIDE = int(os.environ.get("AMR_MAX_SIDE", "1920"))

app = FastAPI(
    title="AM Preset Render API",
    version="1.0.0",
    description="Apply Alight-Motion style presets to an image and export PNG/MP4.",
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _check_key(key: str | None) -> None:
    if API_KEY and key != API_KEY:
        raise HTTPException(status_code=401, detail="invalid api key")


def _read_preset(preset: UploadFile | None, preset_name: str | None, preset_json: str | None) -> Scene:
    if preset is not None and preset.filename:
        raw = preset.file.read()
        try:
            return parse_preset(raw)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, f"preset could not be parsed: {exc}") from exc
    if preset_json:
        try:
            return parse_preset(preset_json)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, f"preset_json invalid: {exc}") from exc
    if preset_name:
        path = EXAMPLES_DIR / f"{preset_name}.json"
        if not path.exists():
            raise HTTPException(404, f"unknown preset '{preset_name}'")
        return load_preset(str(path))
    raise HTTPException(400, "no preset given (upload a .am/.json file or pass preset_name)")


def _save_upload(image: UploadFile | None) -> str | None:
    if image is None or not image.filename:
        return None
    suffix = os.path.splitext(image.filename)[1] or ".png"
    path = OUT_DIR / f"in-{uuid.uuid4().hex[:10]}{suffix}"
    with open(path, "wb") as fh:
        fh.write(image.file.read())
    return str(path)


def _guard_size(scene: Scene) -> None:
    if max(scene.width, scene.height) > MAX_SIDE:
        raise HTTPException(
            413,
            f"scene {scene.width}x{scene.height} exceeds AMR_MAX_SIDE={MAX_SIDE}; "
            "scale the preset down or raise the env var",
        )


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #
@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": app.version}


@app.get("/presets")
def presets() -> dict[str, Any]:
    items = []
    if EXAMPLES_DIR.exists():
        for f in sorted(EXAMPLES_DIR.glob("*.json")):
            try:
                meta = json.loads(f.read_text(encoding="utf-8"))
                items.append(
                    {
                        "name": f.stem,
                        "title": meta.get("name", f.stem),
                        "description": meta.get("description", ""),
                        "size": [meta.get("width"), meta.get("height")],
                        "fps": meta.get("fps"),
                        "duration": meta.get("duration"),
                    }
                )
            except Exception:  # noqa: BLE001
                continue
    return {"count": len(items), "presets": items}


@app.get("/effects")
def effect_catalogue(q: str | None = None, only_supported: bool = False) -> dict[str, Any]:
    db_path = DATA_DIR / "effects.json"
    items = []
    if db_path.exists():
        data = json.loads(db_path.read_text(encoding="utf-8"))
        for eff in data["effects"]:
            supported = fx.resolve(eff["id"]) is not None
            if only_supported and not supported:
                continue
            if q and q.lower() not in (eff["id"] + " " + (eff.get("name") or "")).lower():
                continue
            items.append(
                {
                    "id": eff["id"],
                    "name": eff.get("name"),
                    "category": eff.get("category"),
                    "supported_by_cpu_renderer": supported,
                }
            )
    return {"count": len(items), "effects": items}


@app.post("/preset/inspect")
def inspect(preset: UploadFile = File(...)) -> JSONResponse:
    scene = _read_preset(preset, None, None)
    return JSONResponse(_scene_to_dict(scene))


@app.post("/render")
def render(
    preset: UploadFile | None = File(None),
    image: UploadFile | None = File(None),
    preset_name: str | None = Form(None),
    preset_json: str | None = Form(None),
    time: float = Form(0.0),
    fmt: str = Form("png"),
    scale: float = Form(1.0),
    x_api_key: str | None = Form(None),
) -> Response:
    _check_key(x_api_key)
    scene = _read_preset(preset, preset_name, preset_json)
    _guard_size(scene)
    if time < 0:
        time = 0.0
    if time > scene.duration:
        time = scene.duration
    img_path = _save_upload(image)
    renderer = Renderer(scene, img_path, scale=scale)
    frame = renderer.render_frame(time)
    buf = io.BytesIO()
    if fmt.lower() in ("jpg", "jpeg"):
        frame.convert("RGB").save(buf, format="JPEG", quality=92)
        return Response(buf.getvalue(), media_type="image/jpeg")
    frame.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png")


@app.post("/render/video")
def render_video(
    preset: UploadFile | None = File(None),
    image: UploadFile | None = File(None),
    preset_name: str | None = Form(None),
    preset_json: str | None = Form(None),
    crf: int = Form(20),
    scale: float = Form(1.0),
    x_api_key: str | None = Form(None),
) -> FileResponse:
    _check_key(x_api_key)
    scene = _read_preset(preset, preset_name, preset_json)
    _guard_size(scene)
    img_path = _save_upload(image)
    out = OUT_DIR / f"render-{uuid.uuid4().hex[:10]}.mp4"
    Renderer(scene, img_path, scale=scale).render_video(str(out), crf=crf)
    return FileResponse(out, media_type="video/mp4", filename=out.name)


def _scene_to_dict(scene: Scene) -> dict[str, Any]:
    def kb(k) -> Any:
        if not k.keys:
            return _jsonable(k.value)
        return {
            "easing": k.keys[0][2],
            "keys": [[round(t, 4), _jsonable(v)] for t, v, _ in k.keys],
        }

    layers = []
    for l in scene.layers:
        layers.append(
            {
                "name": l.name,
                "kind": l.kind,
                "start": round(l.start, 4),
                "end": None if l.end > 1e8 else round(l.end, 4),
                "parent": l.parent,
                "blend": l.blend,
                "fill": [round(c, 3) for c in l.fill],
                "src": l.src,
                "size": list(l.size),
                "transform": {
                    "location": kb(l.transform.location),
                    "scale": kb(l.transform.scale),
                    "rotation": kb(l.transform.rotation),
                    "opacity": kb(l.transform.opacity),
                    "pivot": kb(l.transform.pivot),
                },
                "effects": [
                    {"id": e.effect_id, "params": {k: kb(v) for k, v in e.params.items()}}
                    for e in l.effects
                ],
                "text": None
                if l.text is None
                else {
                    "value": l.text.value,
                    "size": l.text.size,
                    "align": l.text.align,
                    "color": [round(c, 3) for c in l.text.color],
                },
            }
        )
    return {
        "name": scene.name,
        "width": scene.width,
        "height": scene.height,
        "fps": scene.fps,
        "duration": round(scene.duration, 4),
        "background": [round(c, 3) for c in scene.background],
        "frames": scene.frame_count,
        "meta": scene.meta,
        "layers": layers,
    }


def _jsonable(v: Any) -> Any:
    if isinstance(v, tuple):
        return [round(float(x), 4) for x in v]
    if isinstance(v, (int, float)):
        return round(float(v), 4)
    return v
