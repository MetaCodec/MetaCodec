"""Shared encoding plans and command adapters for MetaCodec backends."""

import argparse
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional, Tuple


@dataclass(frozen=True)
class Encoder:
    executable: str
    extension: str
    points: tuple
    options: tuple = ()
    setting: str = "crf"
    maximum: int = 63
    cpu_used: Optional[int] = None


CPU_SPEEDS = {
    "vp9": {"fast": 5, "balanced": 3, "quality": 1},
    "av1": {"fast": 8, "balanced": 6, "quality": 4},
    "av2": {"fast": 9, "balanced": 8, "quality": 6},
}
ENCODERS = {
    "h264": Encoder("libx264", "h264", (18, 24, 30, 36), ("-preset", "medium"), maximum=51),
    "h265": Encoder("libx265", "hevc", (18, 24, 30, 36), ("-preset", "medium"), maximum=51),
    "vp9": Encoder("libvpx-vp9", "ivf", (20, 32, 44, 56), ("-row-mt", "1", "-b:v", "0"),
                   cpu_used=CPU_SPEEDS["vp9"]["balanced"]),
    "av1": Encoder("libaom-av1", "ivf", (20, 32, 44, 56), ("-row-mt", "1", "-b:v", "0"),
                   cpu_used=CPU_SPEEDS["av1"]["balanced"]),
    "h266": Encoder("vvencapp", "vvc", (24, 30, 36, 42), ("medium",), "qp"),
    "av2": Encoder("avmenc", "ivf", (96, 132, 168, 204), ("--end-usage=q",), "qp", 255,
                   cpu_used=CPU_SPEEDS["av2"]["fast"]),
}
FFMPEG = ["-hide_banner", "-nostdin", "-nostats"]
SPEED_PRESETS = {"fast": "fast", "balanced": "medium", "quality": "slow"}
PRESETS = {
    "h264": ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo"),
    "h265": ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow", "placebo"),
    "h266": ("faster", "fast", "medium", "slow", "slower", "medium_lowDecEnergy"),
}


@dataclass(frozen=True)
class EncodingPlan:
    """A strategy's backend-independent request. Bitrate is expressed in bits/s.

    Speed names select backend settings, whose costs vary across encoders.
    Threads maps to backend thread controls rather than a CPU usage limit.
    """

    codec: str
    quality: Optional[float] = None
    bitrate_bps: Optional[int] = None
    threads: int = 4
    speed: Optional[str] = None
    preset: Optional[str] = None
    alf: str = "preset"
    decoded_picture_hash: bool = False

    def __post_init__(self):
        if self.codec not in ENCODERS:
            raise ValueError(f"unknown codec: {self.codec}")
        if (self.quality is None) == (self.bitrate_bps is None):
            raise ValueError("specify exactly one of quality or bitrate_bps")
        if type(self.threads) is not int or self.threads < -1:
            raise ValueError("threads must be an integer of at least -1")
        if self.threads <= 0 and self.codec != "h266":
            raise ValueError("automatic and blocking thread modes require the VVenC adapter")
        if self.quality is not None:
            if (not isinstance(self.quality, (int, float)) or isinstance(self.quality, bool)
                    or not math.isfinite(self.quality) or not 0 <= self.quality <= ENCODERS[self.codec].maximum):
                raise ValueError(f"{self.codec} quality must be from 0 to {ENCODERS[self.codec].maximum}")
            if ENCODERS[self.codec].setting == "qp" and self.quality != int(self.quality):
                raise ValueError(f"{self.codec} QP must be an integer")
        if self.bitrate_bps is not None:
            if self.codec not in PRESETS:
                raise ValueError(f"{self.codec} adapter does not support target bitrate")
            if type(self.bitrate_bps) is not int or self.bitrate_bps <= 0:
                raise ValueError("bitrate_bps must be a positive integer")
        if self.speed is not None and self.preset is not None:
            raise ValueError("specify speed or preset, not both")
        if self.speed is not None and self.speed not in SPEED_PRESETS:
            raise ValueError(f"unsupported speed for {self.codec}: {self.speed}")
        if self.preset is not None and self.preset not in PRESETS.get(self.codec, ()):
            raise ValueError(f"unsupported preset for {self.codec}: {self.preset}")
        if self.alf not in ("preset", "off"):
            raise ValueError("alf must be preset or off")
        if self.codec != "h266" and (self.alf != "preset" or self.decoded_picture_hash):
            raise ValueError("ALF and decoded-picture hashes require the VVenC adapter")

    @property
    def native_preset(self):
        return self.preset or SPEED_PRESETS.get(self.speed, "medium")

    @property
    def cpu_used(self):
        return CPU_SPEEDS.get(self.codec, {}).get(self.speed, ENCODERS[self.codec].cpu_used)


@dataclass(frozen=True)
class EncodingResult:
    plan: EncodingPlan
    command: Tuple[str, ...]
    elapsed_seconds: float
    bytes: int


def capabilities(codec):
    config = ENCODERS[codec]
    return {
        "quality_setting": config.setting,
        "quality_range": [0, config.maximum],
        "bit_depths": [8, 10],
        "bitrate_bps": codec in PRESETS,
        "speeds": list(SPEED_PRESETS),
        "presets": list(PRESETS.get(codec, ())),
        "extension": config.extension,
    }


def encoding_command(source, target, plan, bitdepth, executable):
    """Map a validated plan to argv without running the encoder."""
    config = ENCODERS[plan.codec]
    if bitdepth not in (None, 8, 10) or (bitdepth is None and plan.codec != "h266"):
        raise ValueError("the adapter requires 8-bit or 10-bit 4:2:0 input")
    if plan.codec == "h266":
        command = [executable, "-i", str(source), "--y4m", "-o", str(target),
                   "--preset", plan.native_preset, "--threads", str(plan.threads), "-v", "1"]
        if bitdepth is not None:
            command += ["--internal-bitdepth", str(bitdepth)]
        if plan.bitrate_bps is not None:
            command += ["--bitrate", str(plan.bitrate_bps), "--passes", "2"]
        else:
            command += ["--qp", str(int(plan.quality))]
        if plan.alf == "off":
            command += ["--additional", "ALF=0 CCALF=0"]
        if plan.decoded_picture_hash:
            command += ["--decodedpicturehash", "1"]
        return command
    if plan.codec == "av2":
        return [executable, "--ivf", "--quiet", f"--threads={plan.threads}",
                f"--bit-depth={bitdepth}", f"--input-bit-depth={bitdepth}",
                f"--qp={int(plan.quality)}", f"--cpu-used={plan.cpu_used}",
                *config.options, "-o", str(target), str(source)]
    if plan.codec in ("h264", "h265"):
        options = ["-preset", plan.native_preset]
    else:
        options = ["-cpu-used", str(plan.cpu_used), *config.options]
    if plan.codec == "h265":
        options += ["-x265-params", f"pools={plan.threads}:frame-threads=1"]
    rate = ["-crf", str(plan.quality)]
    if plan.bitrate_bps is not None:
        rate = ["-b:v", str(plan.bitrate_bps)]
    pixel_format = "yuv420p" if bitdepth == 8 else "yuv420p10le"
    return [executable, *FFMPEG, "-v", "error", "-xerror", "-f", "yuv4mpegpipe",
            "-i", str(source), "-map", "0:v:0", "-c:v", config.executable,
            "-threads:v", str(plan.threads), "-pix_fmt", f"+{pixel_format}",
            *rate, *options, "-f", config.extension, str(target)]


def execute_plan(source, target, plan, bitdepth, executable):
    import vvc

    command = encoding_command(source, target, plan, bitdepth, executable)
    _, elapsed = vvc.run(command)
    size = Path(target).stat().st_size
    if not size:
        raise ValueError("encoder produced no bitstream")
    return EncodingResult(plan, tuple(command), elapsed, size)


def main():
    import vvc

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capabilities", help="list adapter capabilities")
    encode = commands.add_parser("encode", help="encode progressive 4:2:0 Y4M")
    encode.add_argument("source", type=Path)
    encode.add_argument("output", type=Path)
    encode.add_argument("--codec", choices=ENCODERS, required=True)
    rate = encode.add_mutually_exclusive_group(required=True)
    rate.add_argument("--quality", type=float)
    rate.add_argument("--bitrate-kbps", type=int)
    encode.add_argument("--threads", type=int, default=4)
    speed = encode.add_mutually_exclusive_group()
    speed.add_argument("--speed", choices=SPEED_PRESETS)
    speed.add_argument("--preset")
    encode.add_argument("--executable", help="FFmpeg, vvencapp or avmenc binary")
    args = parser.parse_args()
    try:
        if args.command == "capabilities":
            vvc.json_report({codec: capabilities(codec) for codec in ENCODERS})
            return 0
        plan = EncodingPlan(args.codec, quality=args.quality,
                            bitrate_bps=args.bitrate_kbps * 1000 if args.bitrate_kbps is not None else None,
                            threads=args.threads, speed=args.speed, preset=args.preset)
        info = vvc.y4m_info(args.source)
        binary = "ffmpeg"
        if args.codec in ("h266", "av2"):
            binary = ENCODERS[args.codec].executable
        executable = args.executable
        if not executable and args.codec == "av2":
            local = vvc.ROOT / ".build" / "obj-avm" / "avmenc"
            executable = str(local) if local.is_file() else None
        executable = executable or vvc.backend(binary)
        result = vvc.output_file(args.output, lambda path: execute_plan(args.source, path, plan, info.depth, executable))
        vvc.json_report({"plan": asdict(plan), "executable": Path(executable).name,
                         "native_preset": plan.native_preset if plan.codec in PRESETS else None,
                         "cpu_used": plan.cpu_used,
                         "output": args.output.name, "elapsed_seconds": result.elapsed_seconds,
                         "bytes": result.bytes})
    except (OSError, ValueError) as error:
        print(f"encoding: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
