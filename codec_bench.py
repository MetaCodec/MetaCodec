#!/usr/bin/env python3
"""Run software encoder sweeps and compare reports at overlapping quality."""

import argparse
import hashlib
import json
import math
import re
import shutil
import statistics
import struct
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

import vvc


@dataclass(frozen=True)
class Encoder:
    executable: str
    extension: str
    points: tuple
    options: tuple = ()
    setting: str = "crf"
    maximum: int = 63


ENCODERS = {
    "h264": Encoder("libx264", "h264", (18, 24, 30, 36), ("-preset", "medium"), maximum=51),
    "h265": Encoder("libx265", "hevc", (18, 24, 30, 36), ("-preset", "medium"), maximum=51),
    "vp9": Encoder("libvpx-vp9", "ivf", (20, 32, 44, 56), ("-cpu-used", "3", "-row-mt", "1", "-b:v", "0")),
    "av1": Encoder("libaom-av1", "ivf", (20, 32, 44, 56), ("-cpu-used", "6", "-row-mt", "1", "-b:v", "0")),
    "h266": Encoder("vvencapp", "vvc", (24, 30, 36, 42), ("medium",), "qp"),
    "av2": Encoder("avmenc", "ivf", (96, 132, 168, 204), ("--cpu-used=9", "--end-usage=q"),
                   "qp", 255),
}
DEFAULT_CODECS = ("h264", "h265", "vp9", "av1", "h266")
FFMPEG = ["-hide_banner", "-nostdin", "-nostats"]


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def encode_clip(source, target, info, codec, point, args):
    config = ENCODERS[codec]
    if codec == "h266":
        return vvc.encode(source, target, config.options[0], point, None, args.threads,
                          "preset", bitdepth=info.depth, executable=args.vvenc)
    if codec == "av2":
        return vvc.run([args.avmenc, "--ivf", "--quiet", f"--threads={args.threads}",
                        f"--bit-depth={info.depth}", f"--input-bit-depth={info.depth}",
                        f"--qp={point}", *config.options, "-o", str(target), str(source)])[1]
    options = list(config.options)
    if codec == "h265":
        options += ["-x265-params", f"pools={args.threads}:frame-threads=1"]
    command = [args.ffmpeg, *FFMPEG, "-v", "error", "-xerror", "-f", "yuv4mpegpipe",
               "-i", str(source), "-map", "0:v:0", "-c:v", config.executable,
               "-threads:v", str(args.threads), "-pix_fmt", f"+{info.pixel_format}",
               "-crf", str(point), *options, "-f", config.extension, str(target)]
    return vvc.run(command)[1]


def decode_clip(source, output, info, codec, args):
    if codec == "av2":
        options = ["--noblit"] if output is None else ["-o", str(output)]
        return vvc.run([args.avmdec, f"--threads={args.decode_threads}", *options, str(source)])[1]
    command = [args.ffmpeg, *FFMPEG, "-v", "error", "-xerror", "-hwaccel", "none",
               "-threads", str(args.decode_threads), "-i", str(source), "-map", "0:v:0",
               "-fps_mode", "passthrough", "-pix_fmt", f"+{info.pixel_format}"]
    if output is None:
        command += ["-f", "null", "-"]
    else:
        command += ["-strict", "-1", "-f", "yuv4mpegpipe", str(output)]
    return vvc.run(command)[1]


def perceptual_score(source, decoded, args):
    graph = ("[0:v]settb=1/1,setpts=N[ref];[1:v]settb=1/1,setpts=N[enc];"
             "[enc][ref]libvmaf=n_threads=1:model=version=vmaf_v0.6.1neg")
    log, _ = vvc.run([args.ffmpeg, *FFMPEG, "-xerror", "-filter_complex_threads", "1",
                      "-i", str(source), "-i", str(decoded), "-filter_complex", graph, "-f", "null", "-"])
    match = re.search(r"VMAF score:\s*([0-9.]+)", log)
    if not match:
        raise ValueError("FFmpeg did not report VMAF-NEG")
    return float(match[1])


def ivf_payload_bytes(path):
    size = 0
    length = path.stat().st_size
    with path.open("rb") as stream:
        header = stream.read(32)
        if len(header) != 32 or header[:4] != b"DKIF" or header[6:8] != b"\x20\x00":
            raise ValueError("expected a standard 32-byte IVF header")
        while stream.tell() < length:
            record = stream.read(12)
            if len(record) != 12:
                raise ValueError("truncated IVF frame header")
            frame_size = struct.unpack_from("<I", record)[0]
            if stream.tell() + frame_size > length:
                raise ValueError("truncated IVF frame payload")
            size += frame_size
            stream.seek(frame_size, 1)
    return size


def packet_bytes(stream, args):
    if stream.suffix == ".ivf":
        return ivf_payload_bytes(stream)
    packets, _ = vvc.run([args.ffprobe, "-v", "error", "-select_streams", "v:0",
                          "-show_entries", "packet=size", "-of", "csv=p=0", str(stream)])
    return sum(int(line) for line in packets.splitlines() if line.strip())


def sample(source, info, codec, point, folder, args, on_reconstruction=None):
    stream = folder / f"stream.{ENCODERS[codec].extension}"
    decoded = folder / "decoded.y4m"
    encode_times = []
    for repeat in range(args.encode_repeats):
        if repeat:
            stream.unlink()
        encode_times.append(encode_clip(source, stream, info, codec, point, args))
    decode_clip(stream, decoded, info, codec, args)
    reconstruction = vvc.y4m_info(decoded)
    if reconstruction.depth != info.depth:
        raise ValueError(f"{codec} decoded at {reconstruction.depth} bits, expected {info.depth}")
    y_psnr, average_psnr = vvc.compare_frames(source, decoded, info, reconstruction, ffmpeg=args.ffmpeg)
    size = packet_bytes(stream, args)
    if size <= 0:
        raise ValueError("encoded stream contains no video payload")
    times = [decode_clip(stream, None, info, codec, args) for _ in range(args.decode_repeats)]
    row = {
        "codec": codec,
        "setting": ENCODERS[codec].setting,
        "value": point,
        "bytes": size,
        "kbps": float(size * 8 * info.fps / (info.frames * 1000)),
        "encode_fps": info.frames / statistics.median(encode_times),
        "decode_fps": info.frames / statistics.median(times),
        "psnr_y_db": "inf" if y_psnr == "inf" else float(y_psnr),
        "psnr_average_db": "inf" if average_psnr == "inf" else float(average_psnr),
    }
    if args.vmaf:
        row["vmaf_neg"] = perceptual_score(source, decoded, args)
    if on_reconstruction is not None:
        on_reconstruction(decoded)
    stream.unlink()
    decoded.unlink()
    return row


def build_report(args, on_point=None):
    args.ffmpeg = args.ffmpeg or vvc.backend("ffmpeg")
    args.ffprobe = args.ffprobe or vvc.backend("ffprobe")
    versions = {name: vvc.run([getattr(args, name), "-version"])[0].splitlines()[0]
                for name in ("ffmpeg", "ffprobe")}
    codecs = tuple(dict.fromkeys(args.codecs))
    binaries = {}
    if "h266" in codecs:
        args.vvenc = args.vvenc or vvc.backend("vvencapp")
        versions["vvenc"] = vvc.run([args.vvenc, "--version"])[0].splitlines()[0]
        binaries["vvenc"] = sha256(Path(shutil.which(args.vvenc) or args.vvenc))
    if "av2" in codecs:
        for name in ("avmenc", "avmdec"):
            local = vvc.ROOT / ".build" / "obj-avm" / name
            executable = getattr(args, name) or (str(local) if local.is_file() else shutil.which(name))
            if not executable:
                raise ValueError(f"missing {name}; run ./build.sh --av2 or provide a binary")
            setattr(args, name, executable)
        for name, label in (("avmenc", "Encoder"), ("avmdec", "Decoder")):
            log, _ = vvc.run([getattr(args, name), "--help"])
            match = re.search(rf"AOMedia Project AV2 {label} [^\s]+", log)
            versions[name] = match[0] if match else name
    for codec in codecs:
        if args.points and any(point < 0 or point > ENCODERS[codec].maximum for point in args.points):
            raise ValueError(f"{codec} points must be from 0 to {ENCODERS[codec].maximum}")
    clips = []
    for source in args.sources:
        if not source.is_file():
            raise ValueError(f"input must be a regular file: {source.name}")
        info = vvc.y4m_info(source)
        clip = {"name": source.name, "sha256": sha256(source),
                **asdict(info), "fps": str(info.fps), "measurements": []}
        if any(existing["sha256"] == clip["sha256"] for existing in clips):
            raise ValueError(f"duplicate source content: {source.name}")
        print(f"Measuring {source.name} ({info.frames} frames)", file=sys.stderr)
        with tempfile.TemporaryDirectory() as directory:
            for codec in codecs:
                print(f"  {codec}", file=sys.stderr)
                points = dict.fromkeys(args.points or ENCODERS[codec].points)
                for point in points:
                    if on_point:
                        on_point(codec, point)
                    clip["measurements"].append(sample(source, info, codec, point, Path(directory), args))
        clips.append(clip)
    return {"schema": 1, "versions": versions, "binary_sha256": binaries,
            "encode_threads": args.threads, "encode_repeats": args.encode_repeats,
            "decode_threads": args.decode_threads, "decode_repeats": args.decode_repeats,
            "vmaf_model": "vmaf_v0.6.1neg" if args.vmaf else None,
            "encoders": {codec: asdict(ENCODERS[codec]) for codec in codecs}, "clips": clips}


def curve(clip, codec, metric):
    points = []
    measurements = [row for row in clip["measurements"] if row["codec"] == codec]
    for row in sorted(measurements, key=lambda row: (row["kbps"], -float(row[metric]))):
        quality = float(row[metric])
        if math.isfinite(quality) and (not points or quality > points[-1][0]):
            points.append((quality, math.log(row["kbps"]), math.log(row["encode_fps"])))
    if len(points) < 2:
        raise ValueError(f"{clip['name']} / {codec}: need at least two finite, distinct quality points")
    return points


def mean_over(points, lower, upper, column):
    area = 0.0
    for a, b in zip(points, points[1:]):
        start, stop = max(a[0], lower), min(b[0], upper)
        if start < stop:
            slope = (b[column] - a[column]) / (b[0] - a[0])
            left, right = a[column] + (start - a[0]) * slope, a[column] + (stop - a[0]) * slope
            area += (left + right) * (stop - start) / 2
    return area / (upper - lower)


def compare_reports(args):
    base, candidate = (json.loads(path.read_text()) for path in (args.baseline, args.candidate))
    for report in (base, candidate):
        if report.get("schema") != 1:
            raise ValueError("unsupported benchmark report schema")
    if base["encode_threads"] != candidate["encode_threads"]:
        raise ValueError("encode thread settings must match")
    if args.metric == "vmaf_neg" and (not base["vmaf_model"] or base["vmaf_model"] != candidate["vmaf_model"]):
        raise ValueError("both reports must use the same VMAF model")
    old, new = ({clip["sha256"]: clip for clip in report["clips"]} for report in (base, candidate))
    if any(len(clips) != len(report["clips"]) for clips, report in ((old, base), (new, candidate))):
        raise ValueError("reports contain duplicate clip hashes")
    if not old or old.keys() != new.keys():
        raise ValueError("reports must contain the same source clips")
    rows = []
    for digest, original in old.items():
        a = curve(original, args.baseline_codec, args.metric)
        b = curve(new[digest], args.candidate_codec, args.metric)
        lower, upper = max(a[0][0], b[0][0]), min(a[-1][0], b[-1][0])
        if lower >= upper:
            raise ValueError(f"{original['name']}: quality ranges do not overlap")
        rate = mean_over(b, lower, upper, 1) - mean_over(a, lower, upper, 1)
        speed = mean_over(b, lower, upper, 2) - mean_over(a, lower, upper, 2)
        rows.append({"name": original["name"], "quality_range": [lower, upper],
                     "bd_rate_percent": round(100 * math.expm1(rate), 4),
                     "encode_fps_ratio": round(math.exp(speed), 4)})
    return {"metric": args.metric, "interpolation": "piecewise-linear in log-rate and log-FPS",
            "baseline_codec": args.baseline_codec, "candidate_codec": args.candidate_codec,
            "clips": rows}


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sweep = commands.add_parser("run", help="run encoding sweeps")
    sweep.add_argument("sources", nargs="+", type=lambda value: Path(value).absolute())
    sweep.add_argument("--codecs", nargs="+", choices=ENCODERS, default=DEFAULT_CODECS)
    sweep.add_argument("--points", nargs="+", type=int,
                       help="override encoder-specific CRF/QP points")
    sweep.add_argument("--threads", type=vvc.positive_int, default=4)
    sweep.add_argument("--encode-repeats", type=vvc.positive_int, default=1)
    sweep.add_argument("--decode-threads", type=vvc.positive_int, default=1)
    sweep.add_argument("--decode-repeats", type=vvc.positive_int, default=3)
    sweep.add_argument("--vmaf", action="store_true", help="also measure VMAF-NEG")
    sweep.add_argument("--ffmpeg", help="FFmpeg binary")
    sweep.add_argument("--ffprobe", help="FFprobe binary")
    sweep.add_argument("--vvenc", help="alternate vvencapp binary for testing patches")
    sweep.add_argument("--avmenc", help="AV2 reference encoder binary")
    sweep.add_argument("--avmdec", help="AV2 reference decoder binary")
    compare = commands.add_parser("compare", help="compare reports over a common quality interval")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("--baseline-codec", choices=ENCODERS, required=True)
    compare.add_argument("--candidate-codec", choices=ENCODERS, required=True)
    compare.add_argument("--metric", choices=("psnr_y_db", "psnr_average_db", "vmaf_neg"), default="psnr_y_db")
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        report = build_report(args) if args.command == "run" else compare_reports(args)
        vvc.json_report(report)
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as error:
        print(f"codec_bench: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
