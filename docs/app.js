const formats = {
  h264: { label: "H.264", backend: "x264", color: "#78baff" },
  h265: { label: "H.265", backend: "x265", color: "#ffc371" },
  h266: { label: "H.266", backend: "VVenC", color: "#d7ff72" },
  vp9: { label: "VP9", backend: "libvpx", color: "#b8a1ff" },
  av1: { label: "AV1", backend: "libaom", color: "#54e3d6" },
  av2: { label: "AV2", backend: "AVM", color: "#ff94bd" },
};
const metrics = {
  vmaf_neg: { label: "VMAF-NEG", unit: "", decimals: 1 },
  psnr_y_db: { label: "Y-PSNR", unit: "dB", decimals: 1 },
  encode_fps: { label: "编码速度", unit: "fps", decimals: 2, log: true },
  decode_fps: { label: "解码速度", unit: "fps", decimals: 1, log: true },
};

const $ = (id) => document.getElementById(id);
const keys = Object.keys(formats);
const state = { clip: 0, codec: "h266", value: 36, frame: 0, zoom: 1,
  metric: "vmaf_neg", visible: new Set(keys) };
let data;

function number(value, decimals) {
  if (value === "inf") return "∞";
  return Number.isFinite(value)
    ? new Intl.NumberFormat("zh-CN", { maximumFractionDigits: decimals }).format(value)
    : "–";
}

function makeButton(label, pressed, action) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.setAttribute("aria-pressed", String(pressed));
  button.addEventListener("click", (event) => action(event.currentTarget));
  return button;
}

function setPressed(group, value) {
  for (const button of group.querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.value === String(value)));
  }
}

function setupGroup(id, options, current, select) {
  $(id).replaceChildren(...options.map(([value, label]) => {
    const button = makeButton(label, value === current, () => {
      select(value);
      setPressed($(id), value);
    });
    button.dataset.value = value;
    return button;
  }));
}

function currentClip() {
  return data.clips[state.clip];
}

function settingLabel(row) {
  return `${row.setting.toUpperCase()} ${row.value}`;
}

function pick(codec, value, { chart = false } = {}) {
  const rows = currentClip().rows.filter((row) => row.codec === codec)
    .sort((a, b) => a.value - b.value);
  if (!rows.length) return;
  state.codec = codec;
  state.value = rows.some((row) => row.value === value) ? value : rows[Math.floor(rows.length / 2)].value;
  setPressed($("codecs"), state.codec);
  updatePreview();
  renderTable();
  drawChart(chart);
}

function changeClip(index) {
  state.clip = index;
  state.frame = 0;
  const clip = currentClip();
  $("scene-name").textContent = clip.title;
  $("scene-detail").textContent = clip.detail;
  setupGroup("frames", clip.frames.map((frame, index) => [index, `帧 ${frame + 1}`]),
    state.frame, (frame) => {
      state.frame = frame;
      updateImages();
    });
  pick(state.codec, state.value);
}

function updatePreview() {
  const rows = currentClip().rows.filter((row) => row.codec === state.codec)
    .sort((a, b) => a.value - b.value);
  const row = rows.find((entry) => entry.value === state.value);
  $("setting").replaceChildren(...rows.map((entry) => new Option(settingLabel(entry), entry.value)));
  $("setting").value = state.value;
  $("backend").textContent = formats[state.codec].backend;
  $("rate-value").textContent = number(row.kbps, 1);
  $("vmaf-value").textContent = number(row.vmaf_neg, 2);
  $("encode-value").textContent = number(row.encode_fps, 2);
  $("psnr-value").textContent = number(row.psnr_y_db, 2);
  updateImages();
}

function setImage(id, url, alt) {
  const img = $(id);
  if (img.getAttribute("src") !== url) img.src = url;
  img.alt = alt;
}

function updateImages() {
  const clip = currentClip();
  const prefix = `./assets/${clip.id}`;
  const format = formats[state.codec].label;
  $("status").hidden = true;
  setImage("original", `${prefix}/source/${state.frame}.webp`, `${clip.title}参考帧`);
  setImage("encoded", `${prefix}/${state.codec}-${state.value}/${state.frame}.webp`,
    `${clip.title}的 ${format} 编码重建帧`);
  $("encoded-label").textContent = format;
  $("frame-meta").textContent = `${clip.width} × ${clip.height} · ${clip.frameRate} 帧/秒`;
}

function updateSplit() {
  const split = Number($("split").value);
  $("viewer").style.setProperty("--split", `${split}%`);
  $("viewer").style.setProperty("--zoom", state.zoom);
  $("viewer").style.setProperty("--image-split", `${50 + (split - 50) / state.zoom}%`);
}

function init() {
  $("status").hidden = true;
  $("compare").hidden = $("charts").hidden = false;
  $("format-count").textContent = new Set(data.clips.flatMap((clip) => clip.rows.map((row) => row.codec))).size;
  setupGroup("scenes", data.clips.map((clip, index) => [index, clip.title]), state.clip, changeClip);
  setupGroup("codecs", keys.map((key) => [key, formats[key].label]), state.codec, pick);
  setupGroup("metrics-menu", Object.entries(metrics).map(([key, item]) => [key, item.label]),
    state.metric, (key) => { state.metric = key; drawChart(); });
  $("legend").replaceChildren(...keys.map((key) => {
    const format = formats[key];
    const button = makeButton(format.label, true, (target) => {
      if (state.visible.has(key)) state.visible.delete(key);
      else state.visible.add(key);
      target.setAttribute("aria-pressed", String(state.visible.has(key)));
      drawChart();
    });
    button.style.setProperty("--series", format.color);
    const dot = document.createElement("i");
    dot.setAttribute("aria-hidden", "true");
    button.prepend(dot);
    return button;
  }));

  $("setting").addEventListener("change", (event) => {
    const value = Number(event.target.value);
    pick(state.codec, value);
    $("setting").focus({ preventScroll: true });
  });
  $("split").addEventListener("input", updateSplit);
  $("zoom-options").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    state.zoom = Number(button.dataset.zoom);
    for (const option of $("zoom-options").querySelectorAll("button")) {
      option.setAttribute("aria-pressed", String(option === button));
    }
    updateSplit();
  });
  for (const id of ["original", "encoded"]) {
    $(id).addEventListener("error", () => {
      $("status").textContent = "部分取样帧未能载入，请切换片源或刷新页面。";
      $("status").hidden = false;
    });
  }
  changeClip(state.clip);
  updateSplit();
  new ResizeObserver(() => drawChart()).observe($("plot"));
}

function renderTable() {
  const rows = [...currentClip().rows].sort((a, b) => keys.indexOf(a.codec) - keys.indexOf(b.codec) || a.value - b.value);
  $("measurements").replaceChildren(...rows.map((row) => {
    const tr = document.createElement("tr");
    if (row.codec === state.codec && row.value === state.value) tr.className = "selected";
    const values = [formats[row.codec].label, settingLabel(row), number(row.kbps, 2),
      number(row.vmaf_neg, 2), number(row.psnr_y_db, 2), number(row.encode_fps, 2), number(row.decode_fps, 2)];
    for (const [index, value] of values.entries()) {
      const td = tr.insertCell();
      if (index === 1) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = value;
        button.setAttribute("aria-label", `查看 ${values[0]} ${value}`);
        button.addEventListener("click", () => {
          pick(row.codec, row.value);
          $("compare-title").focus({ preventScroll: true });
          $("compare-title").scrollIntoView();
        });
        td.append(button);
      } else td.textContent = value;
    }
    return tr;
  }));
}

function niceAxis(min, max, count, nonnegative = false) {
  if (min === max) max = min + Math.max(Math.abs(min) * .1, 1);
  const step = (max - min) / count;
  const base = 10 ** Math.floor(Math.log10(step));
  const interval = [1, 2, 2.5, 5, 10].find((factor) => factor * base >= step) * base;
  const first = nonnegative ? Math.max(0, Math.floor(min / interval) * interval) : Math.floor(min / interval) * interval;
  const last = Math.ceil(max / interval) * interval;
  return { min: first, max: last, ticks: Array.from({ length: Math.round((last - first) / interval) + 1 }, (_, i) => first + i * interval) };
}

function speedAxis(min, max) {
  const start = Math.floor(Math.log10(min));
  const stop = Math.max(start + 1, Math.ceil(Math.log10(max)));
  const ticks = Array.from({ length: stop - start + 1 }, (_, i) => 10 ** (start + i));
  return { min: ticks[0], max: ticks.at(-1), ticks };
}

function drawChart(refocus = false) {
  const host = $("plot");
  const canvas = $("chart");
  const controls = $("plot-buttons");
  const width = host.clientWidth;
  const height = host.clientHeight;
  if (!width || !height) return;
  $("tooltip").hidden = true;
  controls.replaceChildren();
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  const metric = metrics[state.metric];
  const all = currentClip().rows.filter((row) => state.visible.has(row.codec) && Number.isFinite(row[state.metric]));
  $("plot-empty").hidden = all.length > 0;
  if (!all.length) return;
  const margin = { top: 23, right: 18, bottom: 44, left: width < 440 ? 49 : 65 };
  const x = niceAxis(Math.min(...all.map((row) => row.kbps)), Math.max(...all.map((row) => row.kbps)), width < 480 ? 3 : 6, true);
  const low = Math.min(...all.map((row) => row[state.metric]));
  const high = Math.max(...all.map((row) => row[state.metric]));
  const y = metric.log ? speedAxis(low, high) : niceAxis(low, high, 5);
  const step = metric.log ? Math.log10 : (v) => v;
  const px = (value) => margin.left + (width - margin.right - margin.left) * (value - x.min) / (x.max - x.min);
  const py = (value) => height - margin.bottom - (height - margin.top - margin.bottom)
    * (step(value) - step(y.min)) / (step(y.max) - step(y.min));

  function line(a, b, c, d, color) {
    ctx.strokeStyle = color;
    ctx.beginPath();
    ctx.moveTo(a, b);
    ctx.lineTo(c, d);
    ctx.stroke();
  }

  ctx.font = "11px ui-monospace, monospace";
  ctx.fillStyle = "#aeb9b3";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (const tick of y.ticks) {
    const position = py(tick);
    line(margin.left, position, width - margin.right, position, "#303734");
    ctx.fillText(number(tick, 2), margin.left - 8, position);
  }
  ctx.textAlign = "center";
  for (const tick of x.ticks) {
    const position = px(tick);
    line(position, margin.top, position, height - margin.bottom, "#29302d");
    ctx.fillText(number(tick, 0), position, height - margin.bottom + 13);
  }
  ctx.fillText("码率 (kb/s)", (margin.left + width - margin.right) / 2, height - 9);
  ctx.textAlign = "left";
  ctx.fillText(`${metric.label}${metric.log ? " (fps，对数)" : metric.unit ? ` (${metric.unit})` : ""}`, margin.left, 8);

  let focusPoint = null;
  for (const key of keys) {
    const format = formats[key];
    const points = all.filter((row) => row.codec === key).sort((a, b) => a.kbps - b.kbps);
    ctx.strokeStyle = format.color;
    ctx.lineWidth = 1.65;
    ctx.beginPath();
    for (const [index, row] of points.entries()) {
      const position = [px(row.kbps), py(row[state.metric])];
      if (index === 0) ctx.moveTo(...position);
      else ctx.lineTo(...position);
    }
    ctx.stroke();
    ctx.lineWidth = 1;
    for (const row of points) {
      const xCoord = px(row.kbps);
      const yCoord = py(row[state.metric]);
      const selected = state.codec === key && state.value === row.value;
      ctx.beginPath();
      ctx.arc(xCoord, yCoord, selected ? 6 : 3.7, 0, Math.PI * 2);
      ctx.fillStyle = format.color;
      ctx.fill();
      if (selected) {
        ctx.strokeStyle = "#f2f5ef";
        ctx.stroke();
      }
      const button = makeButton("", selected, () => pick(key, row.value, { chart: true }));
      button.className = "plot-point";
      button.style.left = `${xCoord}px`;
      button.style.top = `${yCoord}px`;
      const display = `${format.label} · ${settingLabel(row)} · ${number(row.kbps, 1)} kb/s · ${number(row[state.metric], metric.decimals)} ${metric.unit}`.trim();
      button.setAttribute("aria-label", display);
      const show = () => {
        const tooltip = $("tooltip");
        tooltip.textContent = display;
        tooltip.style.top = `${Math.max(0, yCoord - 33)}px`;
        tooltip.hidden = false;
        tooltip.style.left = `${Math.max(0, Math.min(xCoord - 10, width - tooltip.offsetWidth))}px`;
      };
      const hide = () => { $("tooltip").hidden = true; };
      button.addEventListener("mouseenter", show);
      button.addEventListener("mouseleave", hide);
      button.addEventListener("focus", show);
      button.addEventListener("blur", hide);
      controls.append(button);
      if (selected) focusPoint = button;
    }
  }
  if (refocus && focusPoint) focusPoint.focus({ preventScroll: true });
}

try {
  const response = await fetch("./benchmark.json");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  data = await response.json();
  if (data.schema !== 1 || !data.clips.length) throw new Error("Unsupported benchmark data");
  init();
} catch (error) {
  $("status").textContent = "未能载入评测数据。请刷新页面或下载原始数据。";
  $("status").hidden = false;
  console.error(error);
}
