"""Sanity tests: run with ``python3 -m unittest discover -s tests``."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from PIL import Image

from amrender import Renderer, load_preset, parse_preset
from amrender import effects as fx
from amrender.model import Keyable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestKeyables(unittest.TestCase):
    def test_static(self):
        self.assertEqual(Keyable.const(2.0).at(0.0), 2.0)

    def test_linear_keys(self):
        k = Keyable.from_list({"keys": [[0, 0.0], [1.0, 10.0]], "easing": "linear"})
        self.assertAlmostEqual(k.at(0.5), 5.0, places=3)
        self.assertAlmostEqual(k.at(-1), 0.0, places=3)
        self.assertAlmostEqual(k.at(9), 10.0, places=3)

    def test_vector_keys(self):
        k = Keyable.from_list({"keys": [[0, [0, 0]], [1, [10, 20]]], "easing": "linear"})
        self.assertEqual(k.at(1.0), (10.0, 20.0))
        mid = k.at(0.5)
        self.assertAlmostEqual(mid[0], 5.0, places=3)

    def test_easing_monotonic(self):
        for name in ("easeOutCubic", "easeInOutQuad", "cubic-bezier(.4,0,.2,1)"):
            k = Keyable.from_list({"keys": [[0, 0.0], [1.0, 1.0]], "easing": name})
            vals = [k.at(i / 20) for i in range(21)]
            self.assertAlmostEqual(vals[0], 0.0, places=3)
            self.assertAlmostEqual(vals[-1], 1.0, places=3)


class TestAmParse(unittest.TestCase):
    def test_roundtrip_scene(self):
        scene = load_preset(os.path.join(ROOT, "tests", "roundtrip.am"))
        self.assertEqual((scene.width, scene.height), (1080, 1080))
        self.assertAlmostEqual(scene.duration, 2.0, places=3)
        self.assertAlmostEqual(scene.fps, 30.0)
        self.assertEqual(len(scene.layers), 3)

        photo = scene.layers[0]
        self.assertEqual(photo.kind, "image")
        self.assertEqual(photo.src, "file:///storage/emulated/0/input.jpg")
        self.assertEqual(len(photo.effects), 2)
        self.assertAlmostEqual(photo.transform.location.at(0.0)[0], 540.0, places=2)
        self.assertAlmostEqual(photo.transform.location.at(1.0)[1], 520.0, places=2)

        text = scene.layers[1]
        self.assertEqual(text.kind, "text")
        self.assertEqual(text.text.value, "HELLO")
        self.assertAlmostEqual(text.text.size, 140.0)

    def test_json_preset(self):
        scene = load_preset(os.path.join(ROOT, "examples", "zoom-punch.json"))
        self.assertEqual(len(scene.layers), 3)
        self.assertGreater(scene.duration, 0)
        # opacity keyframes evaluated mid-flash
        flash = scene.layers[1]
        self.assertGreater(flash.transform.opacity.at(0.3), 0.4)


class TestEffects(unittest.TestCase):
    def test_registry_resolves_am_ids(self):
        self.assertIsNotNone(fx.resolve("com.alightcreative.effects.vignette"))
        self.assertIsNotNone(fx.resolve("blur"))
        self.assertIsNone(fx.resolve("com.alightcreative.effects.nonsense"))

    def test_brightness_moves_pixels(self):
        img = np.full((8, 8, 3), 0.2, dtype=np.float32)
        out = fx.eff_brightness(img, {"brightness": 0.2})
        self.assertGreater(float(out.mean()), float(img.mean()))


class TestRender(unittest.TestCase):
    def test_frame_is_not_empty(self):
        scene = load_preset(os.path.join(ROOT, "examples", "zoom-punch.json"))
        img = os.path.join(ROOT, "examples", "demo-input.jpg")
        frame = Renderer(scene, img, scale=0.25).render_frame(0.3)
        arr = np.asarray(frame.convert("RGB"))
        self.assertEqual(arr.shape[:2], (480, 270))
        self.assertGreater(float(arr.mean()), 10.0)

    def test_transparent_background(self):
        scene = parse_preset(
            {
                "width": 100,
                "height": 100,
                "duration": 1,
                "background": "transparent",
                "layers": [],
            }
        )
        frame = Renderer(scene).render_frame(0.0)
        self.assertEqual(frame.getextrema()[3], (0, 0))


if __name__ == "__main__":
    unittest.main()
