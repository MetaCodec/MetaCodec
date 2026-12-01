const WIDTH = 640;
const HEIGHT = 360;
const FPS = 24;
const LIMIT = 36;
const codecs = [
  ["H.264", ["avc1.42001e", "avc1.4d001f"]],
  ["H.265", ["hvc1.1.6.L93.B0"]],
  ["VP9", ["vp09.00.31.08"]],
  ["AV1", ["av01.0.05M.08"]],
  ["H.266", []],
  ["AV2", []],
];

const $ = (id) => document.getElementById(id);
const form = $("run-form");
const button = form.querySelector("button");
let probing = 0;
let working = false;
let available = [];
let prefer = new Set(codecs.slice(0, 4).map(([name]) => name));

function timeout(promise, label, ms = 20000) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`${label}超时`)), ms);
  })]).finally(() => clearTimeout(timer));
}

function encoderConfig(codec) {
  return { codec, width: WIDTH, height: HEIGHT, framerate: FPS,
    bitrate: Number($("bitrate").value), hardwareAcceleration: $("accel").value,
    bitrateMode: "variable" };
}

async function probe() {
  const generation = ++probing;
  const hasAPI = ["VideoEncoder", "VideoDecoder", "VideoFrame"].every((name) => name in window);
  button.disabled = true;
  $("run-status").textContent = hasAPI ? "正在检测编码配置…" : "此浏览器未提供所需的 WebCodecs API。";
  const probed = await Promise.all(codecs.map(async ([name, variants]) => {
    if (hasAPI) {
      for (const codec of variants) {
        const config = encoderConfig(codec);
        try {
          const { supported } = await timeout(VideoEncoder.isConfigSupported(config), "检测配置", 5000);
          if (supported) return { name, config };
        } catch { /* Try the next profile. */ }
      }
    }
    return { name, reason: variants.length ? "未检测到可用配置" : "暂未接入" };
  }));
  if (generation !== probing) return;
  available = probed.filter((row) => row.config);
  $("formats").replaceChildren(...probed.map(({ name, config, reason }) => {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.disabled = !config;
    box.checked = !!config && prefer.has(name);
    box.value = name;
    box.addEventListener("change", () => {
      if (box.checked) prefer.add(name);
      else prefer.delete(name);
      syncButton();
    });
    const label = document.createElement("label");
    const detail = document.createElement("span");
    detail.textContent = config?.codec || reason;
    label.append(box, name, detail);
    return label;
  }));
  if (hasAPI) $("run-status").textContent = available.length
    ? `检测到 ${available.length} 种编码配置，可开始评测。` : "当前设置下没有可用的编码器。";
  syncButton();
}

function syncButton() {
  button.disabled = working || !available.some(({ name }) => prefer.has(name));
}

function canvasContext() {
  const canvas = document.createElement("canvas");
  canvas.width = WIDTH;
  canvas.height = HEIGHT;
  return canvas.getContext("2d", { alpha: false, willReadFrequently: true });
}

function drawPattern(ctx, index) {
  const gradient = ctx.createLinearGradient(0, 0, WIDTH, HEIGHT);
  gradient.addColorStop(0, "#102c31");
  gradient.addColorStop(.55, "#326075");
  gradient.addColorStop(1, "#c9854b");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);
  for (let n = 0; n < 520; n++) {
    const x = (n * 223 + index * (1 + n % 4)) % WIDTH;
    const y = (n * 131 + Math.floor(n / 7) * 71) % HEIGHT;
    ctx.fillStyle = n % 3 ? "#dee9c746" : "#0a101761";
    ctx.fillRect(x, y, 1 + n % 5, 2);
  }
  ctx.fillStyle = "#e8f6ba";
  ctx.beginPath();
  ctx.arc(94 + index * 10, 165 + 38 * Math.sin(index / 5), 45, 0, 2 * Math.PI);
  ctx.fill();
  ctx.fillStyle = "#161c20";
  ctx.fillRect(24, 235, 592, 96);
  ctx.fillStyle = "#f0f5ef";
  ctx.font = "bold 25px system-ui";
  ctx.fillText("MetaCodec", 42, 269);
  ctx.font = "13px monospace";
  ctx.fillText("Motion · Fine text · Texture · Gradient", 42, 292);
  ctx.font = "10px monospace";
  ctx.fillText(`FRAME ${String(index + 1).padStart(2, "0")} / ${LIMIT}    WEB VIDEO BENCHMARK`, 42, 312);
}

function videoEvent(video, event, action) {
  let cleanup;
  const result = new Promise((resolve, reject) => {
    const complete = () => resolve();
    const failure = () => reject(new Error("浏览器无法读取该视频。"));
    cleanup = () => {
      video.removeEventListener(event, complete);
      video.removeEventListener("error", failure);
    };
    video.addEventListener(event, complete, { once: true });
    video.addEventListener("error", failure, { once: true });
    action();
  });
  return timeout(result, "读取视频").finally(cleanup);
}

async function sources(file) {
  const ctx = canvasContext();
  const frames = [];
  if (!file) {
    for (let index = 0; index < LIMIT; index++) {
      drawPattern(ctx, index);
      frames.push(ctx.getImageData(0, 0, WIDTH, HEIGHT));
    }
    return frames;
  }
  const video = document.createElement("video");
  video.preload = "auto";
  video.muted = true;
  const url = URL.createObjectURL(file);
  try {
    await videoEvent(video, "loadeddata", () => { video.src = url; });
    if (!Number.isFinite(video.duration) || video.duration < 2 / FPS || !video.videoWidth) {
      throw new Error("请选择有可解码画面且至少 0.084 秒的视频。");
    }
    const scale = Math.min(WIDTH / video.videoWidth, HEIGHT / video.videoHeight);
    const width = Math.round(video.videoWidth * scale);
    const height = Math.round(video.videoHeight * scale);
    const count = Math.min(LIMIT, Math.floor(video.duration * FPS));
    for (let index = 0; index < count; index++) {
      if (index) await videoEvent(video, "seeked", () => { video.currentTime = index / FPS; });
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, WIDTH, HEIGHT);
      ctx.drawImage(video, (WIDTH - width) / 2, (HEIGHT - height) / 2, width, height);
      frames.push(ctx.getImageData(0, 0, WIDTH, HEIGHT));
    }
    return frames;
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}

function codecError(error) {
  return error?.message || String(error);
}

async function encode(frames, config) {
  const ctx = canvasContext();
  const input = [];
  const packets = [];
  let failure;
  let bytes = 0;
  const encoder = new VideoEncoder({
    output(chunk, meta) {
      packets.push({ chunk, config: meta?.decoderConfig });
      bytes += chunk.byteLength;
    },
    error(error) { failure = error; },
  });
  try {
    frames.forEach((image, index) => {
      ctx.putImageData(image, 0, 0);
      const timestamp = Math.round(index * 1e6 / FPS);
      const duration = Math.round((index + 1) * 1e6 / FPS) - timestamp;
      input.push(new VideoFrame(ctx.canvas, { timestamp, duration }));
    });
    const start = performance.now();
    encoder.configure(config);
    for (const [index, frame] of input.entries()) {
      encoder.encode(frame, { keyFrame: index === 0 });
      frame.close();
    }
    await timeout(encoder.flush(), "编码", 45000);
    if (failure) throw failure;
    if (!packets.length || !bytes) throw new Error("编码器没有生成码流。");
    return { packets, bytes, elapsed: performance.now() - start };
  } finally {
    for (const frame of input) frame.close();
    if (encoder.state !== "closed") encoder.close();
  }
}

async function quality(frames, packets, codec) {
  const ctx = canvasContext();
  const seen = new Set();
  let failure, preview;
  let sum = 0;
  const midpoint = Math.floor(frames.length / 2);
  const decoder = new VideoDecoder({
    output(frame) {
      try {
        const index = Math.round(frame.timestamp * FPS / 1e6);
        if (!frames[index] || seen.has(index)) throw new Error("重建帧时间戳无法对齐。");
        if (frame.displayWidth !== WIDTH || frame.displayHeight !== HEIGHT) {
          throw new Error("重建帧尺寸和输入不同。");
        }
        ctx.drawImage(frame, 0, 0);
        const reconstructed = ctx.getImageData(0, 0, WIDTH, HEIGHT);
        const source = frames[index].data;
        for (let byte = 0; byte < source.length; byte += 4) {
          sum += (source[byte] - reconstructed.data[byte]) ** 2
            + (source[byte + 1] - reconstructed.data[byte + 1]) ** 2
            + (source[byte + 2] - reconstructed.data[byte + 2]) ** 2;
        }
        seen.add(index);
        if (index === midpoint) preview = reconstructed;
      } catch (error) { failure = error; }
      finally { frame.close(); }
    },
    error(error) { failure = error; },
  });
  try {
    for (const packet of packets) {
      if (packet.config) decoder.configure(packet.config);
      else if (decoder.state === "unconfigured") decoder.configure({ codec });
      decoder.decode(packet.chunk);
    }
    await timeout(decoder.flush(), "解码", 45000);
    if (failure) throw failure;
    if (seen.size !== frames.length) throw new Error(`只解出 ${seen.size}/${frames.length} 帧。`);
    const psnr = 10 * Math.log10(255 ** 2 * frames.length * WIDTH * HEIGHT * 3 / sum);
    return { psnr, preview, reference: frames[midpoint], midpoint };
  } finally {
    if (decoder.state !== "closed") decoder.close();
  }
}

function addResult(name, frames, encoded, decoded, warning) {
  const row = $("browser-rows").insertRow();
  const link = document.createElement("button");
  link.type = "button";
  link.textContent = name;
  link.disabled = !decoded;
  if (warning) row.title = warning;
  row.insertCell().append(link);
  const values = [encoded.bytes * 8 * FPS / frames / 1000, decoded?.psnr,
    1000 * frames / encoded.elapsed, encoded.elapsed];
  for (const value of values) {
    row.insertCell().textContent = value === Infinity ? "∞" : Number.isFinite(value) ? value.toFixed(2) : "—";
  }
  link.addEventListener("click", () => selectPreview(name, decoded));
}

function selectPreview(name, decoded) {
  $("browser-preview").hidden = false;
  $("reference-frame").getContext("2d").putImageData(decoded.reference, 0, 0);
  $("decoded-frame").getContext("2d").putImageData(decoded.preview, 0, 0);
  $("decoded-caption").textContent = `${name} 重建画面 · 第 ${decoded.midpoint + 1} 帧`;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (working) return;
  const selected = available.filter(({ name }) => prefer.has(name));
  if (!selected.length) return;
  working = true;
  syncButton();
  for (const field of form.querySelectorAll("input, select")) field.disabled = true;
  for (const box of $("formats").querySelectorAll("input")) box.disabled = true;
  $("browser-rows").replaceChildren();
  $("results").hidden = $("browser-preview").hidden = true;
  const errors = [];
  try {
    $("run-status").textContent = "正在准备参考帧…";
    const frames = await sources($("video").files[0]);
    for (const { name, config } of selected) {
      $("run-status").textContent = `正在编码 ${name}…`;
      try {
        const encoded = await encode(frames, config);
        let decoded, warning;
        try {
          decoded = await quality(frames, encoded.packets, config.codec);
        } catch (error) {
          warning = `${name} 画质未测得：${codecError(error)}`;
          errors.push(warning);
        }
        addResult(name, frames.length, encoded, decoded, warning);
        $("results").hidden = false;
        if (decoded && $("browser-preview").hidden) selectPreview(name, decoded);
      } catch (error) {
        errors.push(`${name}：${codecError(error)}`);
      }
    }
    const summary = $("results").hidden ? "没有完成的编码测点。" : `已测试 ${frames.length} 帧。`;
    $("run-status").textContent = [summary, ...errors].join("\n");
  } catch (error) {
    $("run-status").textContent = codecError(error);
  } finally {
    working = false;
    for (const field of form.querySelectorAll("input, select")) field.disabled = false;
    for (const box of $("formats").querySelectorAll("input")) {
      box.disabled = !available.some(({ name }) => name === box.value);
    }
    syncButton();
  }
});

for (const id of ["bitrate", "accel"]) $(id).addEventListener("change", probe);
probe();
