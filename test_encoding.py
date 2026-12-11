"""Regression checks for shared plans and existing encoder entry points."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import codec_bench
import encoding
import vvc


class EncodingTests(unittest.TestCase):
    def test_legacy_vvc_bitrate_uses_bits_per_second(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "stream.vvc"

            def run(command):
                output.write_bytes(b"stream")
                self.assertEqual(command[command.index("--bitrate") + 1], "123456")
                self.assertEqual(command[command.index("--passes") + 1], "2")
                self.assertIn("ALF=0 CCALF=0", command)
                self.assertIn("--decodedpicturehash", command)
                self.assertNotIn("--qp", command)
                return "", 0.25

            with patch.object(vvc, "run", side_effect=run):
                elapsed = vvc.encode(Path("input.y4m"), output, "fast", None, 123456,
                                     2, "off", dph=True, executable="vvencapp")
            self.assertEqual(elapsed, 0.25)

    def test_benchmark_routes_all_codecs_through_plans(self):
        args = SimpleNamespace(ffmpeg="ffmpeg", vvenc="alternate-vvenc", avmenc="avmenc", threads=2)
        info = vvc.Y4M(128, 96, 24, 10, 8)
        for codec in encoding.ENCODERS:
            with self.subTest(codec=codec), patch.object(codec_bench, "execute_plan") as execute:
                execute.return_value.elapsed_seconds = 0.5
                self.assertEqual(codec_bench.encode_clip(Path("in.y4m"), Path("out"), info,
                                                        codec, 30, args), 0.5)
                request = execute.call_args.args
                self.assertEqual(request[2], encoding.EncodingPlan(codec, quality=30, threads=2))
                self.assertEqual(request[3], 10)
                expected = {"h266": "alternate-vvenc", "av2": "avmenc"}.get(codec, "ffmpeg")
                self.assertEqual(request[4], expected)

    def test_shared_speed_and_bitrate_mapping(self):
        for codec in ("h264", "h265", "h266"):
            with self.subTest(codec=codec):
                plan = encoding.EncodingPlan(codec, bitrate_bps=125000, speed="quality")
                command = encoding.encoding_command("in.y4m", "out", plan, 10, "encoder")
                key = "--preset" if codec == "h266" else "-preset"
                self.assertEqual(command[command.index(key) + 1], "slow")
                key = "--bitrate" if codec == "h266" else "-b:v"
                self.assertEqual(command[command.index(key) + 1], "125000")
                self.assertNotIn("-crf", command)
                self.assertNotIn("--qp", command)

    def test_cpu_used_profiles_preserve_rate_mode_and_default(self):
        expected_speeds = {
            "vp9": (5, 3, 1, 3),
            "av1": (8, 6, 4, 6),
            "av2": (9, 8, 6, 9),
        }
        for codec, values in expected_speeds.items():
            self.assertEqual(encoding.capabilities(codec)["speeds"], ["fast", "balanced", "quality"])
            for speed, value in zip(("fast", "balanced", "quality", None), values):
                with self.subTest(codec=codec, speed=speed):
                    plan = encoding.EncodingPlan(codec, quality=30, speed=speed)
                    command = encoding.encoding_command("in.y4m", "out.ivf", plan, 10, "encoder")
                    self.assertEqual(plan.cpu_used, value)
                    if codec == "av2":
                        self.assertEqual([arg for arg in command if arg.startswith("--cpu-used=")],
                                         [f"--cpu-used={value}"])
                        self.assertIn("--end-usage=q", command)
                    else:
                        self.assertEqual(command.count("-cpu-used"), 1)
                        self.assertEqual(command[command.index("-cpu-used") + 1], str(value))
                        self.assertEqual(command[command.index("-b:v") + 1], "0")

    def test_unsupported_requests_fail_before_execution(self):
        cases = [
            {"codec": "h264"},
            {"codec": "h265", "quality": 30, "bitrate_bps": 100000},
            {"codec": "av1", "bitrate_bps": 100000},
            {"codec": "vp9", "quality": 30, "speed": "realtime"},
            {"codec": "av2", "quality": 30, "preset": "slow"},
            {"codec": "av2", "quality": 30.5},
            {"codec": "h264", "quality": float("nan")},
            {"codec": "h265", "quality": 52},
            {"codec": "h264", "quality": 30, "alf": "off"},
            {"codec": "h266", "quality": 30, "speed": "fast", "preset": "medium"},
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                encoding.EncodingPlan(**case)


if __name__ == "__main__":
    unittest.main()
