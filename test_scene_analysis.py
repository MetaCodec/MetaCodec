"""Synthetic shot boundaries, bit depths and malformed-input regressions."""

import tempfile
import unittest
from pathlib import Path

from scene_analysis import analyze


class SceneAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name) / "clip.y4m"

    def write_clip(self, frames, depth=8):
        chroma = "420" if depth == 8 else "420p10"
        with self.source.open("wb") as handle:
            handle.write(f"YUV4MPEG2 W4 H4 F30000:1001 Ip C{chroma}\n".encode())
            for frame in frames:
                handle.write(b"FRAME Xtag=test\n")
                for value in frame + [1 << (depth - 1)] * 8:
                    handle.write(value.to_bytes(1 if depth == 8 else 2, "little"))

    def test_cuts_cover_all_frames_and_exclude_transition_activity(self):
        self.write_clip([[0] * 16] * 3 + [[255] * 16] * 2)
        report = analyze(self.source)
        first, second = report["scenes"]
        self.assertEqual((first["start_frame"], first["end_frame"]), (0, 3))
        self.assertEqual((second["start_frame"], second["end_frame"]), (3, 5))
        self.assertEqual(first["mean_luma"], 0)
        self.assertEqual(second["mean_luma"], 1)
        self.assertEqual(second["temporal_activity"], 0)
        self.assertAlmostEqual(second["start_seconds"], 3 * 1001 / 30000)

    def test_equivalent_8_and_10_bit_clips(self):
        reports = []
        for depth in (8, 10):
            high = (1 << depth) - 1
            self.write_clip([[0, high] * 8, [high, 0] * 8], depth)
            reports.append(analyze(self.source)["scenes"])
        self.assertEqual(reports[0], reports[1])
        self.assertEqual(len(reports[0]), 1)  # Same histogram despite motion.
        self.assertEqual(reports[0][0]["temporal_activity"], 1)
        self.assertGreater(reports[0][0]["spatial_activity"], 0)

    def test_single_frame_and_minimum_length(self):
        self.write_clip([[0] * 16])
        self.assertEqual(analyze(self.source)["scenes"][0]["temporal_activity"], 0)
        self.write_clip([[0] * 16] * 2 + [[255] * 16])
        self.assertEqual(len(analyze(self.source, min_scene_frames=2)["scenes"]), 1)

    def test_invalid_configuration(self):
        for kwargs in ({"cut_threshold": 0}, {"cut_threshold": float("nan")},
                       {"cut_threshold": 2}, {"grid_size": 1}, {"grid_size": 257},
                       {"min_scene_frames": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                analyze(self.source, **kwargs)

    def test_malformed_frames_and_out_of_range_samples(self):
        self.write_clip([[0] * 16])
        data = self.source.read_bytes()
        for invalid in (data[:-1], data.replace(b"FRAME", b"WRONG"), data.split(b"FRAME")[0]):
            self.source.write_bytes(invalid)
            with self.assertRaises(ValueError):
                analyze(self.source)
        self.write_clip([[1024] * 16], depth=10)
        with self.assertRaisesRegex(ValueError, "exceeds declared bit depth"):
            analyze(self.source)


if __name__ == "__main__":
    unittest.main()
