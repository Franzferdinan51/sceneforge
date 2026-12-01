"""SceneForge unit tests — no vauss/ComfyUI needed.

Run: python3 -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sceneforge.pipeline import extract_metrics, orbit_command, slugify, substitute


class TestSlugify(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(slugify("A Duck Detective!"), "a-duck-detective")

    def test_fallback(self):
        self.assertEqual(slugify("!!!"), "scene")
        self.assertEqual(slugify(None), "scene")

    def test_length_cap(self):
        self.assertLessEqual(len(slugify("x" * 100)), 40)


class TestOrbitCommand(unittest.TestCase):
    def test_shape(self):
        cmd = orbit_command("ffmpeg", "in.png", "out.mp4", seconds=10, fps=25)
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("-frames:v", cmd)
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "250")
        joined = " ".join(cmd)
        self.assertIn("zoompan", joined)
        self.assertNotIn("-loop", joined)  # the runaway-output trap

    def test_frames_scale_with_duration(self):
        cmd = orbit_command("ffmpeg", "in.png", "out.mp4", seconds=6, fps=30)
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "180")


class TestSubstitute(unittest.TestCase):
    def test_nested(self):
        wf = {"a": {"inputs": {"text": "{{prompt}}", "seed": "{{seed}}"}}, "b": [1, "{{prompt}}"]}
        out = substitute(wf, {"prompt": "a duck", "seed": 42})
        self.assertEqual(out["a"]["inputs"]["text"], "a duck")
        self.assertEqual(out["a"]["inputs"]["seed"], "42")
        self.assertEqual(out["b"], [1, "a duck"])


class TestExtractMetrics(unittest.TestCase):
    def test_finds_nested(self):
        report = {"candidates": [{"eval": {"brush_psnr": 30.08, "cc_ssim": 0.896,
                                           "lpips_alex": 0.057}}],
                  "other": {"cc_psnr": 28.1}}
        m = extract_metrics(report)
        self.assertEqual(m["psnr"], 30.08)
        self.assertEqual(m["ssim"], 0.896)
        self.assertEqual(m["lpips"], 0.057)

    def test_empty(self):
        self.assertEqual(extract_metrics({}), {})


if __name__ == "__main__":
    unittest.main()
