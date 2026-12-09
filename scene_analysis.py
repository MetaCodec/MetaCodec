"""Analyze progressive 4:2:0 Y4M for codec-independent shot boundaries and content metrics."""

import argparse
import math
import sys
from dataclasses import asdict
from pathlib import Path

import vvc


def _sample_luma(handle, info, grid_size):
    """Sample a fixed spatial grid, keeping memory independent of frame count."""
    columns, rows = min(grid_size, info.width), min(grid_size, info.height)
    xs = [(2 * x + 1) * info.width // (2 * columns) for x in range(columns)]
    ys = [(2 * y + 1) * info.height // (2 * rows) for y in range(rows)]
    sample_bytes = 1 if info.depth == 8 else 2
    origin = handle.tell()
    values = []
    for y in ys:
        handle.seek(origin + y * info.width * sample_bytes)
        row = handle.read(info.width * sample_bytes)
        if len(row) != info.width * sample_bytes:
            raise ValueError("truncated Y4M frame")
        for x in xs:
            offset = x * sample_bytes
            value = int.from_bytes(row[offset:offset + sample_bytes], "little")
            if value >= 1 << info.depth:
                raise ValueError("luma sample exceeds declared bit depth")
            values.append(value / ((1 << info.depth) - 1))
    handle.seek(origin + info.width * info.height * 3 // 2 * sample_bytes)
    return values, columns


def _histogram(values):
    counts = [0] * 16
    for value in values:
        counts[min(15, int(value * 16))] += 1 / len(values)
    return counts


def _texture(values, columns):
    total, edges = 0.0, 0
    for index, value in enumerate(values):
        if index % columns:
            total += abs(value - values[index - 1])
            edges += 1
        if index >= columns:
            total += abs(value - values[index - columns])
            edges += 1
    return total / edges


def analyze(source, cut_threshold=0.35, grid_size=64, min_scene_frames=1):
    """Detect hard cuts using normalized luma histogram distance.

    Frame ranges are zero-based, end-exclusive. Temporal change excludes shot
    transitions. Metrics are heuristics on sampled luma, not quality estimates.
    """
    if not math.isfinite(cut_threshold) or not 0 < cut_threshold <= 1:
        raise ValueError("cut_threshold must be finite and in (0, 1]")
    if type(grid_size) is not int or not 2 <= grid_size <= 256:
        raise ValueError("grid_size must be an integer from 2 to 256")
    if type(min_scene_frames) is not int or min_scene_frames < 1:
        raise ValueError("min_scene_frames must be a positive integer")
    source = Path(source)
    info = vvc.y4m_info(source)
    scenes = []
    start = 0
    brightness = texture = temporal = 0.0
    previous = previous_histogram = None

    def finish(end):
        count = end - start
        scenes.append({
            "start_frame": start, "end_frame": end, "frames": count,
            "start_seconds": float(start / info.fps),
            "end_seconds": float(end / info.fps),
            "mean_luma": brightness / count,
            "spatial_activity": texture / count,
            "temporal_activity": temporal / max(1, count - 1),
        })

    with source.open("rb") as handle:
        handle.readline(4096)
        for index in range(info.frames):
            marker = handle.readline(4096)
            if marker.split(maxsplit=1)[:1] != [b"FRAME"] or not marker.endswith(b"\n"):
                raise ValueError("invalid Y4M frame header")
            values, columns = _sample_luma(handle, info, grid_size)
            histogram = _histogram(values)
            distance = (sum(abs(a - b) for a, b in zip(histogram, previous_histogram)) / 2
                        if previous_histogram is not None else 0)
            # Require both adjacent shots to meet the requested minimum length.
            cut = (previous is not None and distance >= cut_threshold
                   and index - start >= min_scene_frames
                   and info.frames - index >= min_scene_frames)
            if cut:
                finish(index)
                start = index
                brightness = texture = temporal = 0.0
            elif previous is not None:
                temporal += sum(abs(a - b) for a, b in zip(values, previous)) / len(values)
            brightness += sum(values) / len(values)
            texture += _texture(values, columns)
            previous, previous_histogram = values, histogram
        finish(info.frames)

    return {
        "schema": 1,
        "source": {"name": source.name, **asdict(info), "fps": str(info.fps)},
        "analysis": {"method": "sampled-luma-histogram", "histogram_bins": 16,
                     "grid_size": grid_size, "cut_threshold": cut_threshold,
                     "min_scene_frames": min_scene_frames,
                     "frame_ranges": "zero-based, end-exclusive",
                     "normalization": "full code range for declared bit depth"},
        "scenes": scenes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--cut-threshold", type=float, default=0.35)
    parser.add_argument("--grid-size", type=int, default=64)
    parser.add_argument("--min-scene-frames", type=int, default=1)
    args = parser.parse_args()
    try:
        vvc.json_report(analyze(args.source, args.cut_threshold, args.grid_size,
                                args.min_scene_frames))
    except (OSError, ValueError, ZeroDivisionError) as error:
        print(f"scene_analysis: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
