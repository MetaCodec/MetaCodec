# MetaCodec

MetaCodec 是面向多种视频格式的通用编解码优化架构。MetaCodec 组织下的编码器仓库可以通过适配层接入，共用主仓库的分析和优化策略。

- **主仓库**负责通用接入接口和可复用的优化，例如场景分析、ROI、按镜头选参和码率分配策略。评测用于验证这些策略和各编码器改动对画质、码率和速度的影响。
- **各编码器仓库**负责格式相关的内核优化，例如块划分、运动估计、并行调度和 SIMD。编码器适配器将通用策略映射到各内核支持的参数。

**当前进度**：仓库已具备六种格式的评测基线，以及基于 VVenC/VVdeC 的 H.266 编解码和调参工具。统一适配接口和共享优化模块仍在建设。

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
