# OpenVVC Lab

H.266/VVC 纯 CPU 软件编解码和调参原型。编码和解码内核分别来自 [VVenC](https://github.com/fraunhoferhhi/vvenc/tree/v1.14.0) 和 [VVdeC](https://github.com/fraunhoferhhi/vvdec/tree/v3.3.0)。本项目实现命令行、独立解码交叉校验和面向播放端的参数搜索。

## 构建与试用

需要 Git、CMake 3.15 或以上、C++ 编译器、Python 3.9 或以上。以下流程已在 macOS ARM64 上验证。生成示例素材、做指标测试和交叉校验需要 FFmpeg，`verify` 要求其中包含名为 `vvc` 的原生解码器。

```sh
./build.sh
mkdir -p .build/demo
ffmpeg -f lavfi -i testsrc2=size=320x192:rate=30 -frames:v 60 \
  -pix_fmt yuv420p .build/demo/in.y4m
python3 vvc.py encode .build/demo/in.y4m .build/demo/out.266 --preset fast --qp 32
python3 vvc.py decode .build/demo/out.266 .build/demo/decoded.y4m
python3 vvc.py verify .build/demo/out.266
```

`encode` 接收 8 位或 10 位逐行 4:2:0 Y4M，输出 Annex B 裸码流。默认按 QP 编码，可用 `--bitrate 300000` 改为双遍目标码率，单位为 bit/s。VVenC 默认使用 10 位内部编码。直接用 `encode` 生成的码流带有重建图像哈希 SEI，`decode` 遇到该 SEI 时会校验。解码输出为 Y4M。`verify` 让 FFmpeg 内置的 CPU 解码器和 VVdeC 各解一遍，对按顺序拼接的全部 YUV 平面比较 SHA-256。

构建产物放在 `.build/`，上游标签和提交由构建脚本固定。CLI 优先使用本地构建的后端，也可使用 PATH 上的 `vvencapp` 和 `vvdecapp`。

## 画质、码率和解码成本

```sh
python3 vvc.py bench .build/demo/in.y4m \
  --presets faster medium medium_lowDecEnergy --qps 27 32 --alf preset off
python3 vvc.py tune .build/demo/in.y4m .build/demo/tuned.266 \
  --presets faster medium --qps 27 32 --alf preset off \
  --min-psnr-y 35 --min-decode-fps 30 --decode-threads 1
python3 vvc.py verify .build/demo/tuned.266
```

- `--alf preset` 保留 VVenC 预设的设置，`--alf off` 同时关闭 ALF 和 CCALF，可逐项比较同一预设和 QP 的结果。`medium_lowDecEnergy` 是 VVenC 自带的低解码能耗预设。
- `bench` 输出码流字节数、平均码率、Y 和全分量 PSNR、编解码 FPS。PSNR 按帧号对齐。编码 FPS 含进程启动及读写，解码 FPS 取多次无 YUV 输出的运行时间中位数，包含进程启动和码流读取。短素材的吞吐波动较大。FPS 衡量吞吐，能耗需要独立测量。
- `tune` 实际编码每个候选。它从达到 Y-PSNR 和单机解码吞吐阈值的候选中选择字节数最少的码流，字节数相同时选解码更快的。输出时直接采用已经测过的码流。若全部失败，报告各候选并返回非零状态。这是离线搜索，开销随候选数量增加。

## 跨格式评测

`codec_bench.py` 使用同一组逐行 4:2:0 Y4M 源片比较多个 CPU 编码器。默认后端是 FFmpeg 的 libx264、libx265、libvpx-vp9、libaom-av1 和本地 VVenC。需要 `ffmpeg`、`ffprobe`、上述软件编码器以及 FFmpeg 的原生 VVC 解码能力。`--vmaf` 另外需要 FFmpeg 的 libvmaf 滤镜。

```sh
python3 codec_bench.py run .build/demo/in.y4m --vmaf > .build/baselines.json
python3 codec_bench.py compare .build/baselines.json .build/baselines.json \
  --baseline-codec h265 --candidate-codec h266 --metric vmaf_neg
```

`run` 可以接收多段源片。每个编码器默认测四个 CRF 或 QP 点，也可用 `--points` 指定。各编码器的 CRF/QP 标度和速度预设分别定义，比较时使用实际码率、重建画质和实测 FPS。编码输出保持输入位深，解码后验证位深、尺寸和帧数。码率按视频载荷计算，IVF 文件头和帧封装头不计入。

报告记录码率、Y-PSNR、全分量 PSNR、可选的 VMAF-NEG、编解码 FPS、源文件 SHA-256 和版本。`compare` 只在同片源的重叠画质区间内做分段线性积分，输出每段素材的 BD-rate 和等画质编码 FPS 比值；它要求每条曲线至少有两个有效点。时间包含进程启动和读写。使用 `--encode-repeats 3` 可以取多次编码的时间中位数。正式评测应独占机器并使用足够长、覆盖不同内容的片源。

### H.266 补丁对照

用 `run --codecs h266 --vvenc /path/to/candidate/vvencapp` 运行候选，使用同一批素材、线程数和测试点再运行上游原版。用 `compare --baseline-codec h266 --candidate-codec h266` 比较两份报告。报告记录 VVenC 可执行文件的 SHA-256，便于区分同版本号的不同构建。

### AV2 参考后端

```sh
./build.sh --av2
ffmpeg -f lavfi -i testsrc2=size=128x96:rate=30 -frames:v 6 -pix_fmt yuv420p .build/demo/av2-in.y4m
python3 codec_bench.py run .build/demo/av2-in.y4m --codecs av2 --points 132 168
```

AV2 可选后端使用 AOMedia AVM v1.0.0 的 `avmenc` 和 `avmdec`，可通过 `--avmenc`、`--avmdec` 指定外部构建。初次构建需要下载依赖，在 x86 环境可能还需要汇编工具。参考实现的编码耗时较长。AV2 的解码 FPS 来自 avmdec，其余格式由 FFmpeg 解码，解码速度报告反映所选实现。

## GitHub Pages 展示

[Codec Lab 在线展示](https://cosmicwalter.github.io/openvvc-lab/) 包含逐帧画面对照、交互曲线和原始测点下载。页面从 `main` 分支的 `docs/` 发布。

重建展示数据需要 VVenC、AVM、FFmpeg（含 libvmaf 和 libwebp）及 FFprobe。下列命令使用获许可的公开节选，生成页面的 JSON 和无损 WebP 预览。

```sh
./build.sh --av2
mkdir -p .build/pages
curl -fL 'https://raw.githubusercontent.com/renesas-rz/media/main/Big_Buck_Bunny/big_buck_bunny_1080p_30fps_30s.mp4' \
  -o .build/pages/bbb.mp4
python3 tools/export_pages.py .build/pages/bbb.mp4
python3 -m http.server 8765 -d docs
```

页面素材取自《Big Buck Bunny》，© 2008 Blender Foundation，使用 CC BY 3.0，经过缩放、抽帧和重编码。关联链接见页面测试方法。此许可适用于页面中的片源图像及其重建图。

## 验证记录

已验证 8 位和 10 位输入、QP 和双遍码率编码，以及 VVdeC 与 FFmpeg 的样本级一致性。ITU–T/JVET 的 ALF 一致性样本 `ALF_A_Huawei_3` 也通过了 VVdeC 的参考 YUV MD5 校验和双解码器比对。 [测试样本](https://www.itu.int/wftp3/av-arch/jvet-site/bitstream_exchange/VVC/FDIS/ALF_A_Huawei_3.zip)

一次 720p30、10 位、60 帧的合成片源实验，在 `medium`、QP 32、单解码线程下得到以下结果。

| ALF/CCALF | 码率 (kb/s) | Y-PSNR (dB) | 解码 (fps) |
| --- | ---: | ---: | ---: |
| 预设 | 464.6 | 38.56 | 457 |
| 关闭 | 448.8 | 38.52 | 634 |

复现时用 FFmpeg 的 `testsrc2=size=1280x720:rate=30` 生成 60 帧，指定 `-strict -1 -pix_fmt yuv420p10le` 输出 Y4M，再用 `bench` 指定 `--presets medium --qps 32 --alf preset off`。这组数字只描述该合成片源和该次测量。

## 技术来源

- **腾讯 Tencent266/O266**。公开论文介绍了 SIMD、数据级和任务级并行，也分别报告移动 ARM 和桌面平台的解码表现。本项目通过 VVdeC 接入 CPU SIMD 和多线程，支持显式设置解码线程数。公开的 O266player 提供播放器源码，解码器评估包以二进制形式分发，其条款限制反编译。 [腾讯团队论文解读](https://developer.cloud.tencent.com/article/1943193) · [O266player](https://github.com/TencentCloud/O266player)
- **阿里 Ali266**。公开论文和分享介绍了分档预设、快速块划分与模式决策、码率控制。本项目用 VVenC 预设和码率控制建立基线，并在同一片源上搜索预设和 QP。 [Ali266 论文](https://confcats-event-sessions.s3.amazonaws.com/iscas22/papers/2278.pdf) · [阿里云技术分享](https://developer.aliyun.com/article/1308116)
- **字节 BVC2**。火山引擎披露了移动端 CPU/GPU 协同解码。腾讯和高通也公开了评估将 ALF 卸载到 GPU 的资料。当前实现保持纯 CPU，通过可复现的 ALF/CCALF 开关实验衡量特定编码工具对解码的影响。 [火山引擎技术分享](https://developer.volcengine.com/articles/7057095195187216397) · [高通 ALF 报告](https://www.qualcomm.com/content/dam/qcomm-martech/dm-assets/documents/80-NB925-21_AA_Offloading_Optimization_VVC_Adreno_GPUs.pdf)

本项目源码使用 [MIT](LICENSE)。上游分别保留 [VVenC Clear BSD](https://github.com/fraunhoferhhi/vvenc/blob/v1.14.0/LICENSE.txt) 和 [VVdeC Clear BSD](https://github.com/fraunhoferhhi/vvdec/blob/v3.3.0/LICENSE.txt) 许可和声明，两者均未授予专利许可。
