"""Select an encoding plan from measured candidates under quality and speed constraints."""

import argparse
import math
import os
import shutil
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

import codec_bench
import vvc
from encoding import ENCODERS, PRESETS, SPEED_PRESETS, EncodingPlan


@dataclass(frozen=True)
class QualityConstraints:
    min_psnr_y: float
    min_encode_fps: float = 0
    min_decode_fps: float = 0

    def __post_init__(self):
        for name, value in asdict(self).items():
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")

    def accepts(self, row):
        return (float(row["psnr_y_db"]) >= self.min_psnr_y
                and row["encode_fps"] >= self.min_encode_fps
                and row["decode_fps"] >= self.min_decode_fps)


def select_candidate(rows, constraints):
    """Minimize payload among measured feasible points, breaking ties by speed."""
    return min((row for row in rows if constraints.accepts(row)),
               key=lambda row: (row["bytes"], -row["encode_fps"], -row["decode_fps"]),
               default=None)


def optimize(source, output, plans: Iterable[EncodingPlan], constraints, args):
    """Measure full-clip candidates and publish the selected, already measured stream."""
    source, output = Path(source), Path(output)
    plans = tuple(dict.fromkeys(plans))
    if not plans:
        raise ValueError("provide at least one encoding plan")
    if any(plan.quality is None for plan in plans):
        raise ValueError("automatic selection requires quality-mode plans")
    if args.encode_repeats < 1 or args.decode_repeats < 1 or args.decode_threads < 1:
        raise ValueError("measurement repeats and decode threads must be positive")
    if os.path.lexists(output):
        raise ValueError(f"output already exists: {output.name}")
    if not source.is_file():
        raise ValueError(f"input must be a regular file: {source.name}")
    info = vvc.y4m_info(source)
    args.codecs = tuple(dict.fromkeys(plan.codec for plan in plans))
    versions, binaries = codec_bench.prepare_backends(args)
    report = {
        "schema": 1,
        "source": {"name": source.name, "sha256": codec_bench.sha256(source),
                   **asdict(info), "fps": str(info.fps)},
        "constraints": asdict(constraints),
        "objective": "minimum measured video payload, then maximum encode and decode FPS",
        "versions": versions,
        "binary_sha256": binaries,
        "encode_repeats": args.encode_repeats,
        "decode_repeats": args.decode_repeats,
        "decode_threads": args.decode_threads,
        "measurements": [],
        "selected": None,
    }
    with tempfile.TemporaryDirectory() as directory:
        selected = selected_stream = None
        for index, plan in enumerate(plans):
            speed_setting = (f"preset {plan.native_preset}" if plan.codec in PRESETS
                             else f"cpu-used {plan.cpu_used}")
            print(f"Measuring {plan.codec}, quality {plan.quality}, {speed_setting}", file=sys.stderr)
            folder = Path(directory) / str(index)
            folder.mkdir()
            row = codec_bench.sample(source, info, plan.codec, plan.quality, folder, args,
                                     plan=plan, keep_stream=True)
            report["measurements"].append(row)
            stream = folder / f"stream.{ENCODERS[plan.codec].extension}"
            candidates = (row,) if selected is None else (selected, row)
            if select_candidate(candidates, constraints) is row:
                if selected_stream is not None:
                    selected_stream.unlink()
                selected, selected_stream = row, stream
            else:
                stream.unlink()
        if selected_stream is not None:
            vvc.output_file(output, lambda target: shutil.copyfile(selected_stream, target))
            report["selected"] = selected
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--codec", choices=ENCODERS, required=True)
    parser.add_argument("--points", nargs="+", type=int, help="candidate CRF/QP values")
    parser.add_argument("--speeds", nargs="+", choices=SPEED_PRESETS,
                        help="candidate speed profiles for the selected codec")
    parser.add_argument("--min-psnr-y", type=float, required=True)
    parser.add_argument("--min-encode-fps", type=float, default=0)
    parser.add_argument("--min-decode-fps", type=float, default=0)
    parser.add_argument("--threads", type=vvc.positive_int, default=4)
    parser.add_argument("--decode-threads", type=vvc.positive_int, default=1)
    parser.add_argument("--encode-repeats", type=vvc.positive_int, default=1)
    parser.add_argument("--decode-repeats", type=vvc.positive_int, default=3)
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--vvenc")
    parser.add_argument("--avmenc")
    parser.add_argument("--avmdec")
    args = parser.parse_args()
    args.vmaf = False
    try:
        constraints = QualityConstraints(args.min_psnr_y, args.min_encode_fps, args.min_decode_fps)
        speeds = args.speeds or (["fast", "balanced"] if args.codec in PRESETS else [None])
        plans = [EncodingPlan(args.codec, quality=point, threads=args.threads, speed=speed)
                 for speed in speeds for point in (args.points or ENCODERS[args.codec].points)]
        report = optimize(args.source, args.output, plans, constraints, args)
        vvc.json_report(report)
        if report["selected"] is None:
            print("optimization: no measured candidate met all thresholds", file=sys.stderr)
            return 1
    except (OSError, ValueError) as error:
        print(f"optimization: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
