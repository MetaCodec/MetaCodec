#!/usr/bin/env python3
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from fractions import Fraction
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRESETS = ("faster", "fast", "medium", "slow", "slower", "medium_lowDecEnergy")
DEFAULT_SWEEP = ("faster", "medium", "medium_lowDecEnergy")
CHROMA_DEPTH = {
    b"420": 8, b"420jpeg": 8, b"420mpeg2": 8, b"420paldv": 8, b"420p10": 10,
}


@dataclass(frozen=True)
class Y4M:
    width: int
    height: int
    fps: Fraction
    depth: int
    frames: int

    @property
    def pixel_format(self):
        return "yuv420p" if self.depth == 8 else "yuv420p10le"


def y4m_info(path, digest=None):
    with path.open("rb") as handle:
        header = handle.readline(4096)
        words = header.split()
        if words[:1] != [b"YUV4MPEG2"] or not header.endswith(b"\n"):
            raise ValueError("expected a YUV4MPEG2 header")
        fields = {token[:1]: token[1:] for token in words[1:]}
        width = int(fields.get(b"W", b"0"))
        height = int(fields.get(b"H", b"0"))
        fps = Fraction(fields.get(b"F", b"0").decode().replace(":", "/"))
        depth = CHROMA_DEPTH.get(fields.get(b"C", b"420"))
        if width < 2 or height < 2 or width % 2 or height % 2 or fps <= 0:
            raise ValueError("Y4M requires positive FPS and positive even dimensions")
        if depth is None or fields.get(b"I", b"p") not in (b"p", b"?"):
            raise ValueError("expected progressive 4:2:0 Y4M at 8 or 10 bits")
        frame_bytes = width * height * 3 // 2 * ((depth + 7) // 8)
        end = os.fstat(handle.fileno()).st_size
        frames = 0
        for marker in iter(lambda: handle.readline(4096), b""):
            if marker.split(maxsplit=1)[0:1] != [b"FRAME"] or not marker.endswith(b"\n"):
                raise ValueError("invalid Y4M frame header")
            if handle.tell() + frame_bytes > end:
                raise ValueError("truncated Y4M frame")
            if digest is None:
                handle.seek(frame_bytes, os.SEEK_CUR)
            else:
                remaining = frame_bytes
                while remaining:
                    chunk = handle.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise ValueError("truncated Y4M frame")
                    digest.update(chunk)
                    remaining -= len(chunk)
            frames += 1
        if not frames:
            raise ValueError("Y4M contains no frames")
        return Y4M(width, height, fps, depth, frames)


def backend(name):
    if name in ("vvencapp", "vvdecapp"):
        local = ROOT / ".build" / name.removesuffix("app") / "bin" / "release-static" / name
        if local.is_file() and os.access(local, os.X_OK):
            return str(local)
    installed = shutil.which(name)
    if installed:
        return installed
    raise ValueError(f"missing {name}. Run ./build.sh for the codec tools or install FFmpeg for measurements.")


def run(command):
    start = time.perf_counter()
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace")
    elapsed = time.perf_counter() - start
    if result.returncode:
        raise ValueError(f"{Path(command[0]).name} exited with status {result.returncode}\n{result.stdout.strip()}")
    return result.stdout, elapsed


def encode(source, target, preset, qp, bitrate, threads, alf, dph=False,
           bitdepth=None, executable=None):
    command = [executable or backend("vvencapp"), "-i", str(source), "--y4m", "-o", str(target),
               "--preset", preset, "--threads", str(threads), "-v", "1"]
    if bitdepth is not None:
        command += ["--internal-bitdepth", str(bitdepth)]
    if bitrate is not None:
        command += ["--bitrate", str(bitrate), "--passes", "2"]
    else:
        command += ["--qp", str(qp)]
    if alf == "off":
        command += ["--additional", "ALF=0 CCALF=0"]
    if dph:
        command += ["--decodedpicturehash", "1"]
    _, duration = run(command)
    if not target.stat().st_size:
        raise ValueError("encoder produced no bitstream")
    return duration


def decode(source, target, threads):
    command = [backend("vvdecapp"), "-b", str(source), "-t", str(threads), "-v", "1", "-dph"]
    if target is not None:
        command += ["-o", str(target), "--y4m"]
    return run(command)[1]


def output_file(path, operation):
    if os.path.lexists(path):
        raise ValueError(f"output already exists: {path.name}")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".vvc-") as directory:
        temporary = Path(directory) / path.name
        result = operation(temporary)
        # Link atomically without replacing a path created by another process.
        os.link(temporary, path)
    return result


def compare_frames(source, output, info, decoded, ffmpeg=None):
    if (info.width, info.height, info.frames) != (decoded.width, decoded.height, decoded.frames):
        raise ValueError("decoded resolution or frame count differs from source")
    # Use frame indexes as timestamps. Raw VVC may lack an exact presentation rate.
    filters = (f"[0:v]format={decoded.pixel_format},settb=1/1,setpts=N[ref];"
               "[1:v]settb=1/1,setpts=N[dec];[dec][ref]psnr=repeatlast=0")
    log, _ = run([ffmpeg or backend("ffmpeg"), "-hide_banner", "-nostdin", "-nostats",
                  "-filter_complex_threads", "1", "-i", str(source), "-i", str(output),
                  "-filter_complex", filters, "-f", "null", "-"])
    match = re.search(r"PSNR y:(\S+).*?average:(\S+)", log)
    if match is None:
        raise ValueError("FFmpeg did not report PSNR")
    return match.groups()


def verify(source, threads):
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "decoded.y4m"
        decode(source, output, threads)
        digest = hashlib.sha256()
        decoded = y4m_info(output, digest)
    log, _ = run([backend("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-xerror",
                  "-hwaccel", "none", "-c:v", "vvc", "-f", "vvc", "-i", str(source),
                  "-map", "0:v:0", "-pix_fmt", f"+{decoded.pixel_format}",
                  "-c:v", "rawvideo", "-threads:v", "1", "-fps_mode", "passthrough",
                  "-f", "hash", "-hash", "sha256", "-"])
    if log.strip() != "SHA256=" + digest.hexdigest():
        raise ValueError("VVdeC and FFmpeg native VVC decoded different samples")
    return {"frames": decoded.frames, "pixel_format": decoded.pixel_format, "sha256": digest.hexdigest()}


def stream_path(directory, preset, qp, alf):
    return directory / f"{preset}-{qp}-{alf}.266"


def measure(source, info, directory, args):
    rows = []
    settings = (dict.fromkeys(values) for values in (args.presets, args.qps, args.alf))
    for preset, qp, alf in product(*settings):
        stream = stream_path(directory, preset, qp, alf)
        decoded = directory / "decoded.y4m"
        enc_time = encode(source, stream, preset, qp, None, args.encode_threads, alf)
        decode(stream, decoded, args.decode_threads)
        metrics = y4m_info(decoded)
        y_psnr, average_psnr = compare_frames(source, decoded, info, metrics)
        times = [decode(stream, None, args.decode_threads) for _ in range(args.repeats)]
        size = stream.stat().st_size
        rows.append({
            "preset": preset, "qp": qp, "alf": alf, "bytes": size,
            "kbps": round(float(size * 8 * info.fps / info.frames / 1000), 3),
            "psnr_y_db": y_psnr if y_psnr == "inf" else float(y_psnr),
            "psnr_average_db": average_psnr if average_psnr == "inf" else float(average_psnr),
            "encode_fps": round(info.frames / enc_time, 3),
            "decode_fps": info.frames / statistics.median(times),
        })
        decoded.unlink()
    return rows


def json_report(result):
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))


def benchmark(args):
    info = y4m_info(args.source)
    report = {
        "source": {**asdict(info), "fps": str(info.fps)},
        "encode_threads": args.encode_threads,
        "decode_threads": args.decode_threads,
        "decode_repeats": args.repeats,
        "versions": {name: run([backend(name), flag])[0].splitlines()[0]
                     for name, flag in (("vvencapp", "--version"), ("vvdecapp", "--version"),
                                        ("ffmpeg", "-version"))},
    }
    with tempfile.TemporaryDirectory() as folder:
        directory = Path(folder)
        rows = measure(args.source, info, directory, args)
        report["measurements"] = rows
        if args.command == "tune":
            candidates = [row for row in rows if row["decode_fps"] >= args.min_decode_fps
                          and float(row["psnr_y_db"]) >= args.min_psnr_y]
            if not candidates:
                json_report(report)
                raise ValueError("no candidate met both thresholds")
            winner = min(candidates, key=lambda row: (row["bytes"], -row["decode_fps"]))
            stream = stream_path(directory, winner["preset"], winner["qp"], winner["alf"])
            output_file(args.output, lambda path: shutil.copyfile(stream, path))
            report["selected"] = winner
    json_report(report)


def positive_int(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def positive_number(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a finite positive number")
    return value


def parse_args():
    parser = argparse.ArgumentParser(description="Software VVC encode, decode and preset evaluation")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("encode", "decode", "verify", "bench", "tune"):
        command = commands.add_parser(name)
        command.add_argument("source", type=lambda value: Path(value).absolute())
        if name in ("encode", "decode", "tune"):
            command.add_argument("output", type=lambda value: Path(value).absolute())
        if name in ("encode", "decode", "verify"):
            command.add_argument("--threads", type=positive_int, default=4)
        if name in ("bench", "tune"):
            command.add_argument("--presets", nargs="+", choices=PRESETS, default=DEFAULT_SWEEP)
            command.add_argument("--qps", nargs="+", type=int, choices=range(64), default=[27, 32])
            command.add_argument("--encode-threads", type=positive_int, default=4)
            command.add_argument("--decode-threads", type=positive_int, default=1)
            command.add_argument("--repeats", type=positive_int, default=3)
            command.add_argument("--alf", nargs="+", choices=("preset", "off"), default=["preset"])
        if name == "encode":
            command.add_argument("--preset", choices=PRESETS, default="medium")
            command.add_argument("--alf", choices=("preset", "off"), default="preset")
            rate = command.add_mutually_exclusive_group()
            rate.add_argument("--qp", type=int, choices=range(64), default=32)
            rate.add_argument("--bitrate", type=positive_int, help="two-pass target in bits/s")
        if name == "tune":
            command.add_argument("--min-decode-fps", type=positive_number, required=True)
            command.add_argument("--min-psnr-y", type=positive_number, required=True)
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        if not args.source.is_file():
            raise ValueError("input must be a regular file")
        if args.command == "encode":
            y4m_info(args.source)
            output_file(args.output, lambda path: encode(args.source, path, args.preset, args.qp,
                                                          args.bitrate, args.threads, args.alf, dph=True))
        elif args.command == "decode":
            def write_decoded(path):
                decode(args.source, path, args.threads)
                y4m_info(path)

            output_file(args.output, write_decoded)
        elif args.command == "verify":
            json_report(verify(args.source, args.threads))
        else:
            benchmark(args)
    except (OSError, ValueError, ZeroDivisionError) as error:
        print(f"vvc: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
