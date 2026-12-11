# MetaCodec

MetaCodec 是面向多种视频格式的通用编解码优化架构。MetaCodec 组织下的编码器仓库可以通过适配层接入，共用主仓库的分析和优化策略。

- **主仓库**负责通用接入接口和可复用的优化，例如场景分析、ROI、按镜头选参和码率分配策略。评测用于验证这些策略和各编码器改动对画质、码率和速度的影响。
- **各编码器仓库**负责格式相关的内核优化，例如块划分、运动估计、并行调度和 SIMD。编码器适配器将通用策略映射到各内核支持的参数。

**当前进度**：仓库已具备六种格式的评测基线，以及基于 VVenC/VVdeC 的 H.266 编解码和调参工具。已提供统一编码计划、适配层、按画质及速度约束自动选参的策略，以及基础镜头检测和内容统计。按镜头选参、ROI 和码率分配仍在建设。

## 统一编码入口

策略模块通过不可变的 `EncodingPlan` 指定格式、质量或目标码率、速度和线程参数，适配器负责生成并执行编码命令。`execute_plan` 返回实际命令、耗时和码流大小。

```sh
python3 encoding.py capabilities
python3 encoding.py encode input.y4m output.hevc --codec h265 --quality 28 --speed fast
python3 encoding.py encode input.y4m output.vvc --codec h266 --bitrate-kbps 500 --speed balanced
```

六种格式均支持质量模式和 `fast`、`balanced`、`quality` 档。H.264、H.265、H.266 使用各自的预设。VP9、AV1、AV2 使用后端的 `cpu-used`，三档依次为 VP9 `5/3/1`、AV1 `8/6/4`、AV2 `9/8/6`。各格式的质量刻度和速度档位需要分别评测。H.264、H.265、H.266 还支持目标码率，Python 接口使用 bits/s，命令行 `--bitrate-kbps` 使用 kb/s。通过 `capabilities` 可查询支持的选项。

## 通用自动选参

```sh
python3 optimization.py input.y4m output.hevc --codec h265 --points 22 28 34 --speeds fast balanced --min-psnr-y 35 --min-encode-fps 24
python3 optimization.py input.y4m output.ivf --codec av1 --points 24 32 40 --speeds fast balanced quality --min-psnr-y 35
```

对候选参数进行全片试编码，在满足 PSNR-Y、编码 FPS 和可选解码 FPS 下限的测点中，选择视频载荷最小的一份码流。直接保存该实测码流，并输出包含测点和选中计划的 JSON。没有候选达标时退出码为 1，输出测量报告。六种格式均支持用 `--speeds` 搜索多个速度档。不传 `--speeds` 时，H.264、H.265、H.266 测 `fast` 和 `balanced`，VP9、AV1 测 `balanced`，AV2 测 `fast`。试编码耗时随候选数量增加。

## 通用场景分析

```sh
python3 scene_analysis.py input.y4m > scenes.json
python3 scene_analysis.py input.y4m --cut-threshold 0.35 --min-scene-frames 12 > scenes.json
```

无需第三方 Python 库或编码器，支持逐行 4:2:0、8/10 位 Y4M。默认每帧采样最多 64×64 个亮度点，以相邻帧的 16 桶亮度直方图距离检测硬切镜头。阈值范围为 `(0, 1]`，越低越敏感；`--min-scene-frames` 限制检测出的镜头长度（片源本身更短时保留整片）。

JSON 包含从零开始、右端不含的帧区间、秒数和每个镜头的平均亮度、空间变化及帧间变化。三项统计均按位深的完整码值范围归一化到 `[0, 1]`；帧间变化不包含已检测的切镜跳变。Python 可调用 `scene_analysis.analyze()`，供后续按镜头选参和码率分配复用，目前不会自动修改编码计划。

这是基于采样亮度的启发式分析：闪光可能误判为切镜，淡入淡出、相似亮度分布或纯色度变化可能漏检。空间变化和帧间变化用于描述内容，不代表感知画质或实测编码复杂度。

## 评测入口

| 入口 | 能做什么 |
| --- | --- |
| [浏览器评测](https://metacodec.github.io/MetaCodec/browser.html) | 无需安装。用内置片源或本机视频，通过 WebCodecs 实测当前设备支持的 H.264、H.265、VP9、AV1。支持情况取决于浏览器和设备。 |
| [公开评测](https://metacodec.github.io/MetaCodec/) | 对照六种格式的重建帧、指标曲线和原始测点。数据来自短样片，适合演示评测流程。 |
| [本地软件评测](#本地浏览器评测) | 通过网页或命令行调用软件编码器，支持 H.264、H.265、H.266、VP9、AV1 和实验性的 AV2 参考后端。 |

浏览器评测的片源在标签页内处理，H.266 和 AV2 的浏览器后端尚未接入。

## 本地浏览器评测

需要 Python 3.9+、FFmpeg 和 FFprobe。H.264、H.265、VP9、AV1 分别使用 FFmpeg 的 `libx264`、`libx265`、`libvpx-vp9`、`libaom-av1`。H.266 评测需要 FFmpeg 的原生 VVC 解码器，VMAF-NEG 需要 `libvmaf` 滤镜。

```sh
./build.sh                      # 构建 VVenC / VVdeC
# ./build.sh --av2              # 同时构建 AVM 参考实现
python3 local_bench.py          # 打开终端显示的本地地址，选择 MP4 或 Y4M
```

构建需要 Git、C/C++ 编译器和 CMake 3.16+。本地网页的 JSON 报告可在 [Pages 报告查看器](https://metacodec.github.io/MetaCodec/local.html) 中打开。也可直接使用逐行 4:2:0 Y4M 运行命令行评测。

```sh
python3 codec_bench.py run input.y4m --codecs h265 h266 av1 > report.json
python3 codec_bench.py compare report.json report.json --baseline-codec h265 --candidate-codec h266
```

`compare` 在同一片源的重叠画质区间计算 BD-rate 和编码速度比值。比较 VVenC 补丁时，可用 `run --codecs h266 --vvenc <候选二进制>` 指定候选构建。 H.266 内核改动在 VVenC Fork 中维护。 [MetaCodec/vvenc 接入与同步](https://github.com/MetaCodec/vvenc#metacodec-maintenance)

## H.266 命令行

```sh
python3 vvc.py encode input.y4m output.266 --preset fast --qp 32
python3 vvc.py decode output.266 decoded.y4m
```

`verify` 用 VVdeC 和 FFmpeg 交叉校验解码输出。预设测量和自动选参见 `vvc.py bench --help` 与 `vvc.py tune --help`。

## 许可

项目源码使用 MIT，第三方编码器保留各自的许可。VVenC 和 VVdeC 的 Clear BSD 许可均未授予专利权。 [MIT](LICENSE) · [VVenC](https://github.com/fraunhoferhhi/vvenc/blob/v1.14.0/LICENSE.txt) · [VVdeC](https://github.com/fraunhoferhhi/vvdec/blob/v3.3.0/LICENSE.txt) · [AVM](https://github.com/AOMediaCodec/avm/blob/v1.0.0/LICENSE)

公开样片取自《Big Buck Bunny》，© 2008 Blender Foundation，使用 CC BY 3.0，经过缩放、抽帧和重编码。 [片源与许可](https://metacodec.github.io/MetaCodec/#method)
