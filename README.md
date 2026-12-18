# AM Preset Render API

Apply **Alight Motion style presets** to an image and export a **PNG** or **MP4** — from an
HTTP endpoint, a CLI, or straight from Python. No phone, no emulator, no APK required at
runtime; this is a self-contained CPU renderer that understands both Alight Motion `.am`
project files and a compact JSON preset format.

```
preset (.am | .json)  +  input image   ->   PNG frame  /  MP4 video
```

---

## 1. Quick start

```bash
pip install -r requirements.txt

# one frame
python3 -m amrender.cli png --preset examples/zoom-punch.json \
        --image examples/demo-input.jpg --time 0.30 --out frame.png

# whole clip (half resolution keeps it fast)
python3 -m amrender.cli mp4 --preset examples/zoom-punch.json \
        --image examples/demo-input.jpg --out demo.mp4 --scale 0.5

# what ships in the box
python3 -m amrender.cli list

# dump how a preset was parsed
python3 -m amrender.cli inspect --preset tests/roundtrip.am
```

HTTP service:

```bash
uvicorn amrender.api:app --host 0.0.0.0 --port 8000
```

```bash
curl -X POST http://localhost:8000/render \
     -F preset=@examples/zoom-punch.json \
     -F image=@photo.jpg \
     -F time=0.35 -F scale=0.6 -o frame.png

curl -X POST http://localhost:8000/render/video \
     -F preset=@examples/glitch-flash.json \
     -F image=@photo.jpg \
     -F scale=0.5 -F crf=20 -o out.mp4
```

---

## 2. Endpoints

| Method | Path | Body | Returns |
|---|---|---|---|
| GET  | `/health` | – | `{status, version}` |
| GET  | `/presets` | – | bundled presets with size/fps/duration |
| GET  | `/effects` | `?q=` `?only_supported=true` | 315 effects extracted from the APK + whether the CPU renderer covers them |
| GET  | `/docs` | – | Swagger UI |
| POST | `/preset/inspect` | `preset` | parsed scene as JSON (layers, keyframes, effects) |
| POST | `/render` | `preset` or `preset_name` or `preset_json`, `image`, `time`, `fmt=png\|jpg`, `scale` | one frame |
| POST | `/render/video` | same + `crf`, `scale` | MP4 (H.264, yuv420p, faststart) |

Environment variables:

| Var | Default | Meaning |
|---|---|---|
| `AMR_API_KEY` | unset | if set, clients must send `x_api_key` |
| `AMR_MAX_SIDE` | `1920` | refuse presets bigger than this (protects the box) |
| `AMR_OUTPUT_DIR` | `/tmp/amrender-out` | scratch dir for uploads / rendered files |

Python:

```python
from amrender import load_preset, Renderer

scene = load_preset("examples/zoom-punch.json")
Renderer(scene, "photo.jpg", scale=0.5).render_video("out.mp4")
Renderer(scene, "photo.jpg").render_png(0.3, "frame.png")
```

---

## 3. Preset formats

### 3.1 JSON (recommended for generated presets)

```json
{
  "name": "my-preset",
  "width": 1080, "height": 1920, "fps": 30, "duration": 2.0,
  "background": "transparent",
  "layers": [
    {
      "type": "image",
      "src": "$INPUT",
      "start": 0.0, "end": 2.0,
      "blend": "normal",
      "transform": {
        "location": {"easing": "easeOutCubic",
                     "keys": [[0.0, 540, 960], [0.3, 600, 900]]},
        "scale": {"keys": [[0.0, 1.0], [0.3, 1.15]]},
        "rotation": {"keys": [[0.0, 0], [0.3, -2]]},
        "opacity": {"keys": [[0.0, 0.0], [0.2, 1.0]]},
        "pivot": [0, 0]
      },
      "effects": [
        {"id": "brightness", "brightness": 0.08},
        {"id": "vignette", "amount": 0.45}
      ]
    },
    {
      "type": "text",
      "text": {"value": "HELLO", "size": 180, "color": "#ff3ef0ff",
               "align": "center", "bold": true},
      "transform": {"location": [540, 1500]},
      "effects": [{"id": "glow", "amount": 0.6}]
    }
  ]
}
```

* `src: "$INPUT"` = the image uploaded with the request.
* Colours in JSON are CSS style `#RRGGBBAA`. Colours inside `.am` files are
  `#AARRGGBB` (Android), the parser knows the difference.
* Times are **seconds**. `location` = scene position of the layer centre (pixels,
  origin top-left). `pivot` = offset of the rotation/scale anchor from the centre.
* Keyframes: `[[t, value], ...]` or `{"t":…, "v":…, "e":"easing"}`; the easing on a
  key governs the segment that leaves it.
* Easing names: `linear`, `step`, `ease`, `easeIn/Out/InOut` + `Quad|Cubic|Quart|Expo|Circ|Back`,
  `smooth`, or `cubic-bezier(.4,0,.2,1)`.

### 3.2 Alight Motion `.am` files

The reader follows the serialiser contract reversed out of the APK
(`SceneSerializerKt`, `SceneElementKt`, `KeyableSerializerKt`, `TransformKt`):

```xml
<scene width height exportWidth exportHeight bgcolor totalTime fps ffver amver ...>
  <media uri="file:///…/photo.jpg" type="image/jpeg" width height/>
  <shape id startTime endTime fillType="media" fillImage="…" mediaFillMode="fill">
    <transform>
      <location><kf t="0" v="540.000000,540.000000"/>
                <kf t="1000000" v="600.000000,520.000000" e="easeOutCubic"/></location>
      <scale value="1.000000,1.000000"/>
      <rotation value="0.0"/><opacity value="1.0"/>
    </transform>
    <fillColor value="#ffffffff"/>
    <effect id="com.alightcreative.effects.vignette" amount="0.4"/>
  </shape>
  <text id startTime endTime>
    <transform><location value="540.000000,900.000000"/></transform>
    <text value="HELLO" size="140" color="#ffffffff" align="center"/>
  </text>
</scene>
```

Supported element tags: `shape`, `text`, `drawing`, `scene`/`group`, `nullobj`,
`camera`, `audio`. Time values are auto-detected (microseconds in shipped builds,
seconds in hand-written files), and `parent="…"` builds a proper transform hierarchy.
`file://…` media URIs are matched against the uploaded image, so you can drop an
existing preset on a new photo without editing the file.

---

## 4. What the renderer covers

| Feature | Status |
|---|---|
| Layer transforms (location / scale / rotation / pivot / opacity) | ✅ keyframed |
| Keyframe easing (linear, quad/cubic/expo/back/elastic, cubic-bezier) | ✅ |
| Parent / group hierarchies (null objects) | ✅ |
| Blend modes: normal, add, screen, multiply, overlay, soft/hard-light, difference, exclusion, dodge, burn, lighten, darken, hue/sat/color/luminosity | ✅ |
| Text layers (TTF, CJK fallback, alignment, multi-line) | ✅ |
| Solid fills, rounded rect / ellipse | ✅ |
| CPU effects | ✅ 25 families (brightness, contrast, saturation, hue, exposure, gamma, levels, invert, grayscale, sepia, posterize, threshold, blur, sharpen, vignette, grain, tint, warmth, pixelate, chromatic, glow) |
| Masks (`clippingMask`), strokes/borders, shadows, gradients | ⚠️ parsed but not composited yet |
| Video layers, audio | ❌ (images only) |
| The remaining GPU shader effects (315 in `data/effects.json`) | ⚠️ shader source is included, needs a GL context to run |

The APK's real renderer is GPU based: every effect is a fragment shader, and
`data/effects.json` contains all 315 of them (id, parameters, GLSL). To reach 1:1
fidelity you run those shaders instead of the numpy implementations — the effect
metadata is already extracted for that step.

---

## 5. Performance

Measured on 8 vCPU, no GPU:

| Output | Per frame | 2 s @ 30 fps |
|---|---|---|
| 1080x1920 | ~1.0 s | ~60 s |
| 540x960 (`scale=0.5`) | ~0.3 s | ~18 s |
| 378x672 (`scale=0.35`) | ~0.2 s | ~12 s |

Rendering is CPU bound per frame; run the service with a small worker pool and a
queue for production use (`uvicorn --workers N` plus an external queue).

---

## 6. Tests

```bash
python3 -m unittest discover -s tests -v
```

10 tests cover keyframe evaluation, easing, `.am` parsing, JSON presets, effect
resolution, rendering and transparent backgrounds.

---

## 7. Layout

```
amrender/
  model.py      scenes, layers, keyables, easing, colour parsing
  amparse.py    .am XML reader
  jsonpreset.py JSON preset reader
  effects.py    CPU effect implementations + AM effect-id mapping
  renderer.py   compositor (affine warp, blend, effects, ffmpeg writer)
  api.py        FastAPI service
  cli.py        command line
  data/effects.json   315 effects extracted from the APK (with GLSL)
examples/       4 ready presets + demo input image
tests/          unittest suite + roundtrip .am fixture
tools/          extract_effects.py (rebuild data/effects.json from an APK)
```
