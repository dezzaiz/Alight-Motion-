# LAPORAN TEARDOWN — Alight Motion 5.0.273 (XAPK)

Tanggal: 18 Desember 2026
Target: `com.alightcreative.motion` v5.0.273.1028425 (XAPK, 192 MB)
Output kerja: `am-preset-api/` (engine + HTTP API yang jalan, lihat README)

---

## 1. Ringkasan (baca ini dulu)

Paket yang lu kirim udah gua bongkar sampai ke lapisan render.

Kesimpulan besarnya:

1. **Di dalam APK nggak ada API server buat ngedit.** Semua proses edit — transform layer,
   effect, keyframe, sampai encode video — dijalankan **lokal di HP**, lewat GPU (OpenGL ES)
   + 315 file shader GLSL yang ditanam di `assets/effects/`. Jadi nggak ada endpoint
   `POST /edit` yang bisa lu tembak dari server.
2. Yang **ada** di server cuma urusan akun/langganan, bagi-bagi project (`alight.link`),
   daftar template publik, iklan, dan crash/analytics.
3. Karena itu, jalan yang gua ambil: **bongkar format project/preset-nya** (`.am`, XML), terus
   gua tulis ulang mesin rendernya sendiri di Python + numpy, dan gua bungkus jadi HTTP API:
   `preset + gambar masuk -> PNG / MP4 keluar`. Itu udah jadi, jalan, dan ada 4 preset contoh.
4. Kalau nanti mau **1:1 pixel-perfect** sama app-nya, langkah lanjutannya jelas: eksekusi
   shader GLSL asli (semua 315 sudah gua ekstrak ke `amrender/data/effects.json`), bukan
   implementasi numpy kayak sekarang.

---

## 2. Isi paket

```
com.alightcreative.motion.apk   144 MB   base APK
config.arm64_v8a.apk             53 MB   native libs
config.xxhdpi.apk                2.7 MB  resource density
config.en.apk                    246 KB  bahasa
manifest.json                             metadata XAPK
```

Di dalam base APK:

| Bagian | Ukuran | Isi |
|---|---|---|
| `classes*.dex` (10 file) | ~88 MB | kode app (Kotlin/Compose) + SDK iklan |
| `assets/effects/` | 18 MB | **320 file XML effect**, isinya parameter + shader GLSL |
| `assets/` lainnya | 22 MB | font, lottie, sample media, thumbnail |
| `res/` | 37 MB | resource Android |
| `lib/arm64-v8a/` | ~56 MB | `libalight-nanovg.so` (vector), `libalight-giflib.so`, `libnative-imagetranscoder.so`, `libpairipcore.so`, `libjavet-v8-android` (V8 JS engine), plus SDK iklan/crash |

Catatan teknis:
- `libpairipcore.so` = **PairIP** (proteksi anti-tamper + Play Integrity). Artinya APK yang
  di-repack/modif bakal nolak jalan. Analisa tetap bisa (static), tapi buat hook runtime
  butuh root + Frida, bukan repack.
- `libjavet-v8-android` (45 MB) → app bawa mesin JavaScript V8. Dipakai buat script/animasi
  di dalam app, bukan buat edit dari luar.

---

## 3. Di mana "mesin edit"-nya

Rantai render (dari hasil baca kode + aset):

```
project (.am XML)
   └─ SceneSerializerKt        baca/tulis dokumen scene
        └─ SceneElementKt      baca layer (shape/text/scene/nullobj/camera)
             ├─ TransformKt    location / pivot / scale / skew / rotation / opacity (keyable)
             ├─ KeyableSerializerKt   keyframe <kf t v e> + easing
             └─ VisualEffectKt / VisualEffectParserKt  stack effect per layer
                  └─ assets/effects/*.xml  (fragment shader GLSL)
                       └─ GPU (OpenGL ES) → per-frame compositing
                            └─ MediaCodec → MP4/GIF
```

Yang penting: **effect itu shader**, bukan kode Java. Contoh `bend.xml`: parameternya
`amount`, `offset`, `oppositeType`, dan body-nya fungsi `bend()` versi GLSL. Jadi nggak ada
"rumus" yang bisa dicuri dalam bentuk Java — yang bisa diambil ya shader-nya (dan itu udah
gua ambil semua).

Ringkasan status di app:

| Fitur | Dijalankan di | Bisa dipanggil dari luar? |
|---|---|---|
| Edit / render / export | HP (GPU + MediaCodec) | ❌ tidak ada API-nya |
| Preset & project | file lokal `.am` | ✅ formatnya udah kebaca (lihat §5) |
| Template publik | server alightcreative.com | ✅ daftar + metadata |
| Share project (alight.link) | Firebase Storage + backend | ✅ link resolve, isi paket butuh app |
| Akun / langganan / IAP | backend sendiri | ⚠️ ada, tapi cuma buat billing |

---

## 4. Host & endpoint yang ketemu di dalam APK

Hasil scan string di 10 dex + `res/`:

| Host / URL | Fungsi |
|---|---|
| `https://alightcreative.com/appdata/am/…` | data app: `elements/recommendations.json`, `tutorial-data/android.json` |
| `https://alight-creative-staging.firebaseapp.com/…` | versi staging dari data di atas |
| `https://alightcreative.com/am/share/u/<uid>/p/<pid>` | halaman share project (dipakai `alight.link`) |
| `https://alightcreative.com/elements?embed=true` | browser element/effect |
| `https://alight-fonts.firebaseapp.com/appdata/fontthumbs/…` | thumbnail font |
| `https://alight-motion.bendingspoons.com` | domain produk (Bending Spoons) |
| `https://api.pico.bendingspoonsapps.com` (+ `.staging…`) | backend SDK internal (event/analytics) |
| `https://spidersense.bendingspoons.com` | SDK internal Bending Spoons |
| `https://builds.mosaic-matrix.bendingspoons.com/AlightMotionAndroid/versioning.json` | cek versi build |
| `https://firebasestorage.googleapis.com/v0/b/alight-creative.appspot.com/o/share/…` | isi paket project + thumbnail |
| `alight.page.link` | deep link (Dynamic Links) menuju halaman share |
| `api.picox.bendingspoons.com/v1/events` | telemetry |
| Ads: applovin, vungle, ironsource, mintegral, fyber, smaato, pubnative, inner-active, unity | SDK iklan (bukan fitur app) |
| Firebase (auth, firestore, crashlytics, appcheck, integrity) | akun + crash + proteksi |

Alur share project (ini yang paling dekat ke "API"):

```
alight.link/<kode>
   → alight.page.link            (302)
   → alightcreative.com/am/share/u/<uid>/p/<pid>
        <meta og:description> "contains 1 project, total 144.8 kb"
        thumbnail: firebasestorage ... /share/u/<uid>/p/<pid>/thumb-small.jpg?alt=media&token=…
   → app manggil backend sendiri:  RequestProjectDownloadRequest { uid, pid, platform,
                                   appBuild, liteVersion, acctTestMode }
   → dapat URL paket, download, buka project
```

Jadi untuk narik preset orang lain **resmi**, yang dibutuhkan itu request ke backend app
(`RequestProjectDownloadRequest`), bukan URL publik — token Firebase-nya per-file.

---

## 5. Format preset/project `.am` (hasil reverse)

Ini inti yang lu butuhin, karena dari sini semua alur "preset → gambar → export" dibangun.

Dokumen XML, satu file = satu project:

```xml
<scene title width height exportWidth exportHeight precompose bgcolor
       totalTime fps modifiedTime amver ffver am="com.alightcreative.motion/5.0.273.1028425"
       amplatform retime thumbnailTime retimeIn retimeOut>
    <media uri filename title type duration fps sig width height/>
    <bookmark t hear/>
    <shape|text|scene|drawing|nullobj|camera|audio
           id label tag hidden startTime endTime fillType blending
           fillImage fillVideo src mediaFillMode parent speed presetId templatePPId>
        <transform>
            <location value="x,y"  |  <kf t v e s/>… />
            <pivot/> <scale/> <skew/> <rotation/> <opacity/>
        </transform>
        <fillColor/> <gradient/> <gain/> <speedMap/> <border/> <stroke/> <shadow/>
        <effect id="com.alightcreative.effects.xxx" param1 param2 …/>
    </shape>
</scene>
```

Detail yang gua konfirmasi dari kode serialiser (bukan nebak):

- **Tag layer**: `shape`, `text`, `scene`, `drawing`, `nullobj`, `camera`, `audio`.
  Gambar **bukan** tipe sendiri — gambar itu `<shape>` dengan `fillType="media"` +
  `fillImage="file://…"`. Video sama, pakai `fillVideo`.
- **Waktu**: integer, di build sekarang satuannya **mikrodetik** (`totalTime="2000000"` = 2 detik).
  Parser gua auto-detect (µs / ms / detik).
- **Transform**: `location` (Vector3, tapi dipakai x,y), `pivot`, `scale` (Vector2),
  `skew` (Vector2), `rotation` (derajat), `opacity` (0..1). Masing-masing **keyable**.
- **Keyframe**:
  ```xml
  <location value="540.000000,540.000000"/>                  <!-- statis -->
  <location><kf t="0" v="540,540"/><kf t="1000000" v="600,520" e="easeOutCubic"/></location>
  ```
  `v` untuk vektor = `"%.6f,%.6f"`, warna = `#AARRGGBB` (urutan Android, alfa di depan),
  easing nempel di keyframe yang jadi **awal** segmen.
- **Effect**: `<effect id="…" param="…"/>`; id-nya `com.alightcreative.effects.*` atau
  `com.alightcreative.blend.*`. Param boleh statis (atribut) atau keyable (child tag).
- **Hierarchy**: atribut `parent="<id>"` → transform ortu ikut ke anak (null object).
- **Media**: `<media uri type width height/>` di root, dipakai buat daftar aset.

Parser di `amrender/amparse.py` ngikutin kontrak ini, plus toleran: tag/attr yang nggak
dikenal dilewati, bukan bikin gagal.

---

## 6. Yang gua bangun (udah jalan)

`am-preset-api/` — mesin render CPU + HTTP API:

```
POST /render        preset + gambar + time  -> PNG/JPG
POST /render/video  preset + gambar         -> MP4 (H.264)
POST /preset/inspect  preset                -> JSON hasil parsing (layer, keyframe, effect)
GET  /effects       315 effect hasil ekstrak APK + status dukungan
GET  /presets       4 preset contoh siap pakai
GET  /health
```

Yang didukung: transform + keyframe (location/scale/rotation/pivot/opacity), easing
(linear, quad/cubic/quart/expo/circ/back/elastic, cubic-bezier), hierarki parent,
21 blend mode, layer teks (TTF + CJK), solid/rounded/ellipse, dan 25 keluarga effect di CPU
(brightness, contrast, saturation, hue, exposure, gamma, levels, invert, grayscale, sepia,
posterize, threshold, blur, sharpen, vignette, grain, tint, warmth, pixelate, chromatic, glow).

Preset contoh: `zoom-punch`, `slide-reveal`, `glitch-flash`, `neon-text`.
Demo video + still ada di folder output.

Performa (8 vCPU, tanpa GPU): 1080x1920 ≈ 1 detik/frame; setengah resolusi ≈ 0,3 detik/frame.

---

## 7. Batasannya (jujur)

Yang **belum** 1:1 dengan app:

1. **Shader effect.** App jalanin GLSL di GPU. Gua implementasi ulang sebagian di numpy.
   Sisanya (295 effect: warp, displacement, fractal, glitch berat, dll) butuh GL context.
   Shader aslinya udah gua simpan semua di `data/effects.json`, jadi tinggal dijalankan
   lewat EGL/OSMesa/moderngl di mesin yang ada GPU-nya.
2. **Masking & stroke/shadow/gradient** — udah kebaca dari file, belum digambar.
3. **Video & audio layer** — engine sekarang khusus gambar.
4. **Text shaping** — app pakai font + shaping sendiri; kita pakai TTF biasa. Untuk teks
   latin/Indonesia aman, untuk layout rumit bisa beda dikit.

Kalau mau dinaikin: prioritas 1 = jalankan shader asli (paling besar efeknya ke kemiripan),
prioritas 2 = mask, prioritas 3 = video layer.

---

## 8. Catatan

- Semua analisa di sini **statis** (baca file, dex, aset). Nggak ada traffic app yang disadap,
  nggak ada akun yang dipakai, nggak ada server mereka yang disentuh.
- Preset `.am` yang lu punya sendiri formatnya kebaca, jadi lu bisa langsung tes:
  `python3 -m amrender.cli inspect --preset file.am` buat lihat isinya.
- Proteksi PairIP bikin repack/modif APK nggak jalan. Kalau nanti butuh hook runtime,
  arahnya Frida di device root, bukan patch APK.
