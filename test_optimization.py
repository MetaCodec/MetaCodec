"""Selection and output-publication regressions for shared optimization."""

import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from encoding import EncodingPlan
from optimization import QualityConstraints, optimize, select_candidate


class OptimizationTests(unittest.TestCase):
    def test_quality_and_both_speed_thresholds_filter_candidates(self):
        rows = [
            dict(bytes=10, psnr_y_db=29, encode_fps=100, decode_fps=100),
            dict(bytes=20, psnr_y_db=35, encode_fps=5, decode_fps=100),
            dict(bytes=30, psnr_y_db=35, encode_fps=100, decode_fps=5),
            dict(bytes=40, psnr_y_db=35, encode_fps=30, decode_fps=100),
            dict(bytes=40, psnr_y_db=35, encode_fps=40, decode_fps=100),
        ]
        self.assertIs(select_candidate(rows, QualityConstraints(30, 20, 20)), rows[4])
        self.assertIsNone(select_candidate(rows, QualityConstraints(50)))
        lossless = dict(bytes=50, psnr_y_db="inf", encode_fps=30, decode_fps=100)
        self.assertIs(select_candidate([lossless], QualityConstraints(50)), lossless)

    def test_invalid_thresholds_rejected(self):
        for value in (-1, float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                QualityConstraints(value)

    def test_selected_bitstream_published_without_reencoding(self):
        self.exercise_output(QualityConstraints(30), expected=b"chosen")

    def test_no_feasible_candidate_leaves_output_absent(self):
        self.exercise_output(QualityConstraints(50), expected=None)

    def exercise_output(self, constraints, expected):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.y4m"
            source.write_bytes(b"YUV4MPEG2 W2 H2 F24:1 Ip C420\nFRAME\n" + bytes(6))
            output = Path(directory) / "output.h264"
            plans = [EncodingPlan("h264", quality=quality) for quality in (20, 30, 40)]
            args = SimpleNamespace(encode_repeats=1, decode_repeats=1, decode_threads=1)
            temporary_streams = []

            def sample(source, info, codec, point, folder, args, plan, keep_stream):
                self.assertTrue(keep_stream)
                if point == 40:
                    self.assertFalse(temporary_streams[0].exists())
                    self.assertEqual(temporary_streams[1].exists(), expected is not None)
                stream = folder / "stream.h264"
                payload = b"chosen" if point == 30 else b"larger-payload"
                stream.write_bytes(payload)
                temporary_streams.append(stream)
                return dict(bytes=len(payload), psnr_y_db=40 if point == 20 else 35,
                            encode_fps=30, decode_fps=100, plan=asdict(plan))

            with patch("codec_bench.prepare_backends", return_value=({}, {})), \
                    patch("codec_bench.sample", side_effect=sample) as measure:
                report = optimize(source, output, plans + plans, constraints, args)
            self.assertEqual(measure.call_count, 3)
            self.assertTrue(all(not stream.exists() for stream in temporary_streams))
            self.assertEqual(len(report["measurements"]), 3)
            if expected is None:
                self.assertIsNone(report["selected"])
                self.assertFalse(output.exists())
            else:
                self.assertEqual(output.read_bytes(), expected)
                self.assertEqual(report["selected"]["plan"]["quality"], 30)
                with self.assertRaisesRegex(ValueError, "already exists"):
                    optimize(source, output, plans, constraints, args)
                self.assertEqual(output.read_bytes(), expected)


if __name__ == "__main__":
    unittest.main()
