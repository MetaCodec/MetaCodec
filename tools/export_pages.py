#!/usr/bin/env python3
"""Measure the two Pages clips and export lossless reconstructions."""

import argparse
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import codec_bench
import vvc


CLIPS = (
    ("meadow", "花丛与溪流", "高频纹理 · 草叶、花瓣与水面", "12.15"),
    ("bird", "枝头小鸟", "主体运动 · 羽毛、轮廓与渐变背景", "16.10"),
)
CREDITS = {
    "title": "Big Buck Bunny",
    "credit": "© 2008 Blender Foundation",
    "project": "https://peach.blender.org/about/",
    "license": "https://creativecommons.org/licenses/by/3.0/",
    "source": "https://github.com/renesas-rz/media/tree/main/Big_Buck_Bunny",
}
POINTS = {"h264": (24, 33, 42), "h265": (24, 33, 42), "vp9": (32, 43, 56),
          "av1": (32, 43, 56), "h266": (27, 36, 45), "av2": (132, 200)}
FRAMES = (0, 2, 5)


def images(ffmpeg, source, destination):
    destination.mkdir(parents=True, exist_ok=True)
    selections = "+".join(f"eq(n,{index})" for index in FRAMES)
    vvc.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-i", str(source),
             "-vf", f"select='{selections}'", "-fps_mode", "passthrough",
             "-c:v", "libwebp", "-lossless", "1", "-start_number", "0",
             str(destination / "%d.webp")])


def export(source, destination, selection):
    args = SimpleNamespace(
        ffmpeg=vvc.backend("ffmpeg"), ffprobe=vvc.backend("ffprobe"),
        vvenc=vvc.backend("vvencapp"),
        avmenc=str(ROOT / ".build" / "obj-avm" / "avmenc"),
        avmdec=str(ROOT / ".build" / "obj-avm" / "avmdec"),
        threads=4, decode_threads=1, encode_repeats=2, decode_repeats=3, vmaf=True,
    )
    destination.mkdir(parents=True, exist_ok=True)
    report_path = destination / "benchmark.json"
    current = json.loads(report_path.read_text()) if report_path.exists() else {}
    clips = {clip["id"]: clip for clip in current.get("clips", [])}
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        for clip_id, title, detail, start in CLIPS:
            reference = folder / f"{clip_id}.y4m"
            vvc.run([args.ffmpeg, "-hide_banner", "-v", "error", "-ss", start,
                     "-i", str(source), "-an", "-vf", "fps=6,scale=480:270:flags=lanczos",
                     "-frames:v", "6", "-pix_fmt", "yuv420p", str(reference)])
            info = vvc.y4m_info(reference)
            digest = codec_bench.sha256(reference)
            existing = clips.get(clip_id, {})
            if existing.get("sha256") != digest:
                existing = {}
            rows = [row for row in existing.get("rows", []) if row["codec"] not in selection]
            images(args.ffmpeg, reference, destination / "assets" / clip_id / "source")
            for codec in selection:
                for point in POINTS[codec]:
                    print(f"{clip_id} {codec} {point}", flush=True)
                    if codec == "av2":
                        # The reference encoder is slow. Record one pass explicitly.
                        args.encode_repeats = 1
                    else:
                        args.encode_repeats = 2
                    output = destination / "assets" / clip_id / f"{codec}-{point}"
                    row = codec_bench.sample(
                        reference, info, codec, point, folder, args,
                        on_reconstruction=lambda y4m: images(args.ffmpeg, y4m, output),
                    )
                    rows.append(row)
            clips[clip_id] = {"id": clip_id, "title": title, "detail": detail, "sha256": digest,
                              "width": info.width, "height": info.height, "frameRate": float(info.fps),
                              "totalFrames": info.frames, "frames": FRAMES, "rows": rows}
            result = {"schema": 1, "credits": CREDITS, "clips": list(clips.values()),
                      "method": {"encodeThreads": args.threads, "decodeThreads": args.decode_threads,
                                 "encodeRepeats": 2, "av2EncodeRepeats": 1, "decodeRepeats": 3,
                                 "vmafModel": "vmaf_v0.6.1neg"}}
            report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="the attributed 30-second source MP4")
    parser.add_argument("--destination", type=Path, default=ROOT / "docs")
    parser.add_argument("--codecs", nargs="+", choices=POINTS, default=tuple(POINTS))
    options = parser.parse_args()
    export(options.source.resolve(), options.destination.resolve(), tuple(dict.fromkeys(options.codecs)))
