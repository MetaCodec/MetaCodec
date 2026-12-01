const codecs = {
  h264: ["H.264", "#78baff"], h265: ["H.265", "#ffc371"], h266: ["H.266", "#d7ff72"],
  vp9: ["VP9", "#b8a1ff"], av1: ["AV1", "#54e3d6"], av2: ["AV2", "#ff94bd"],
};
const metrics = { psnr_y_db: "Y-PSNR (dB)", vmaf_neg: "VMAF-NEG",
  encode_fps: "编码速度 (fps)", decode_fps: "解码速度 (fps)" };
const fields = Object.keys(metrics);
const $ = (id) => document.getElementById(id);
const format = (value) => value === "inf" ? "∞" : Number.isFinite(value) ? Number(value.toFixed(2)).toString() : "—";
const isCodec = (id) => Object.hasOwn(codecs, id);
const runButton = $("run-form").querySelector("button");
let report;
let inProgress = false;
let polling;

function showReport(value) {
  if (value?.schema !== 1 || !Array.isArray(value.clips) || !value.clips.length ||
      value.clips.some((clip) => typeof clip.name !== "string" || !Array.isArray(clip.measurements) ||
        !clip.measurements.length || clip.measurements.some((row) =>
          !row || !isCodec(row.codec) || !Number.isFinite(row.value) ||
          !Number.isFinite(row.kbps) || row.kbps <= 0))) {
    throw new Error("请选择 codec_bench.py run 生成的报告。");
  }
  report = value;
  $("clip").replaceChildren(...report.clips.map((clip, i) => new Option(clip.name, i)));
  const vmaf = report.clips.some(({ measurements }) => measurements.some((row) => Number.isFinite(row.vmaf_neg)));
  $("metric").replaceChildren(...fields.filter((key) => key !== "vmaf_neg" || vmaf)
    .map((key) => new Option(metrics[key], key)));
  $("results").hidden = false;
  render();
}

function render() {
  if (!report) return;
  const clip = report.clips[Number($("clip").value)];
  const rows = clip.measurements;
  $("report-meta").textContent =
    `${clip.width} × ${clip.height} · ${clip.depth} 位 · ${clip.frames} 帧 · 编码请求 ${report.encode_threads} 线程`;
  $("report-rows").replaceChildren(...rows.map((row) => {
    const tr = document.createElement("tr");
    const numbers = [row.kbps, ...fields.map((key) => row[key])].map(format);
    for (const item of [codecs[row.codec][0], `${String(row.setting).toUpperCase()} ${row.value}`, ...numbers]) {
      tr.insertCell().textContent = item;
    }
    return tr;
  }));
  $("chart-legend").replaceChildren(...[...new Set(rows.map((row) => row.codec))].map((codec) => {
    const legend = document.createElement("span");
    const dot = document.createElement("i");
    dot.style.setProperty("--series", codecs[codec][1]);
    legend.append(dot, codecs[codec][0]);
    return legend;
  }));
  draw();
}

function draw() {
  if (!report || $("results").hidden) return;
  const canvas = $("report-chart");
  const { width, height } = canvas.getBoundingClientRect();
  if (width < 100) return;
  const dpi = window.devicePixelRatio || 1;
  canvas.width = width * dpi;
  canvas.height = height * dpi;
  const ctx = canvas.getContext("2d");
  ctx.scale(dpi, dpi);
  const metric = $("metric").value;
  const rows = report.clips[Number($("clip").value)].measurements
    .filter((row) => Number.isFinite(row[metric]));
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#aeb9b3";
  if (!rows.length) {
    ctx.fillText("此片源没有有限的指标测点。", 12, 28);
    return;
  }
  let maxX = 0;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const row of rows) {
    maxX = Math.max(maxX, row.kbps);
    minY = Math.min(minY, row[metric]);
    maxY = Math.max(maxY, row[metric]);
  }
  const span = Math.max(maxY - minY, .01);
  minY -= span * .08;
  maxY += span * .08;
  const left = 49, bottom = height - 32, top = 24, right = width - 14;
  const x = (value) => left + value / maxX * (right - left);
  const y = (value) => bottom - (value - minY) / (maxY - minY) * (bottom - top);
  for (let index = 0; index <= 4; index += 1) {
    const frac = index / 4;
    const yp = bottom - frac * (bottom - top);
    ctx.strokeStyle = "#303734";
    ctx.beginPath();
    ctx.moveTo(left, yp);
    ctx.lineTo(right, yp);
    ctx.stroke();
    ctx.textAlign = "right";
    ctx.fillText(format(minY + frac * (maxY - minY)), left - 5, yp + 4);
    ctx.textAlign = "center";
    const xp = index === 4 ? right - 8 : x(maxX * frac);
    ctx.fillText(format(maxX * frac), xp, bottom + 15);
  }
  ctx.textAlign = "left";
  ctx.fillText(metrics[metric], left, 14);
  ctx.textAlign = "center";
  ctx.fillText("码率 (kb/s)", (left + right) / 2, height - 2);
  for (const key of Object.keys(codecs)) {
    const points = rows.filter((row) => row.codec === key).sort((a, b) => a.kbps - b.kbps);
    ctx.strokeStyle = ctx.fillStyle = codecs[key][1];
    ctx.beginPath();
    points.forEach((row, i) => {
      const coordinates = [x(row.kbps), y(row[metric])];
      if (i === 0) ctx.moveTo(...coordinates);
      else ctx.lineTo(...coordinates);
    });
    ctx.stroke();
    for (const row of points) {
      ctx.beginPath();
      ctx.arc(x(row.kbps), y(row[metric]), 3.5, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}

async function readJob() {
  const response = await fetch("./api/job", { cache: "no-store" });
  if (!response.ok) throw new Error("本地服务没有响应。");
  const job = await response.json();
  inProgress = ["running", "receiving"].includes(job.state);
  runButton.disabled = inProgress;
  const progress = $("progress");
  progress.hidden = !inProgress;
  if (job.phase === "measuring") {
    progress.max = job.total;
    progress.value = job.current - 1;
    $("run-status").textContent = `正在测量 ${codecs[job.codec][0]} · 档位 ${job.point}（${job.current}/${job.total}）`;
  } else {
    progress.removeAttribute("value");
    const messages = { receiving: "正在读取片源…", running: "正在准备测试帧…", done: "评测完成。", failed: job.error };
    $("run-status").textContent = messages[job.state] || "";
  }
  if (job.state === "done") showReport(job.report);
  if (inProgress) polling = setTimeout(() => readJob().catch(runError), 900);
}

function runError(error) {
  $("run-status").textContent = error.message;
  $("progress").hidden = true;
  inProgress = false;
  runButton.disabled = false;
}

for (const [key, [name]] of Object.entries(codecs)) {
  const label = document.createElement("label");
  label.className = "one-line";
  const input = document.createElement("input");
  input.type = "checkbox";
  input.name = "codec";
  input.value = key;
  input.checked = ["h265", "h266", "av1"].includes(key);
  label.append(input, name);
  $("codec-options").append(label);
}

$("run-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (inProgress) return;
  const selected = [...$("codec-options").querySelectorAll(":checked")].map((node) => node.value);
  if (!selected.length) return runError(new Error("至少选择一种编码格式。"));
  const file = $("video").files[0];
  const kind = file.name.toLowerCase().split(".").pop();
  if (!["mp4", "y4m"].includes(kind)) return runError(new Error("请选择 MP4 或 Y4M 片源。"));
  const params = new URLSearchParams({ type: kind, threads: $("threads").value,
    frames: $("frames-limit").value, vmaf: $("vmaf").checked ? "1" : "0" });
  for (const id of selected) params.append("codec", id);
  clearTimeout(polling);
  inProgress = true;
  runButton.disabled = true;
  $("run-status").textContent = "正在读取片源…";
  $("progress").removeAttribute("value");
  $("progress").hidden = false;
  try {
    const response = await fetch(`./api/run?${params}`, {
      method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
    });
    if (!response.ok) throw new Error((await response.json()).error);
    await readJob();
  } catch (error) {
    runError(error);
  }
});

$("import-report").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    showReport(JSON.parse(await file.text()));
    $("report-status").textContent = "报告已读取。";
  } catch (error) {
    $("report-status").textContent = error.message;
  }
});
$("clip").addEventListener("change", render);
$("metric").addEventListener("change", draw);
new ResizeObserver(draw).observe($("report-chart"));
$("download").addEventListener("click", () => {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }));
  link.download = "metacodec-benchmark.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
});

if (location.protocol === "http:" && ["127.0.0.1", "localhost"].includes(location.hostname)) {
  readJob().then(() => {
    $("setup").hidden = true;
    $("runner").hidden = false;
  }).catch(() => { /* The public UI is also usable with a static server. */ });
}
