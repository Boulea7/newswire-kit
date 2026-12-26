"use strict";

const $ = id => document.getElementById(id);
const {keys, check} = Regions;
const labels = ["所选规格", "库存状态", "顶部价格", "按钮价格"];
const inputs = ["x", "y", "w", "h"].map($);
const frame = $("frame");
const buttons = [], previews = [];
let media = [], urls = [], ext = [], marks = [], boxes = {}, historyStack = [];
let generation = 0, active = 0, showing = 0, pending = null, source = null;
const movie = () => ext.length === 1;
const nameOf = i => "0" + (i + 1) + " · " + labels[i];

for (const platform of Regions.platforms) $("platform").add(new Option(platform, platform));
labels.forEach((label, i) => {
  const button = document.createElement("button");
  button.textContent = nameOf(i);
  const preview = document.createElement("canvas");
  preview.hidden = true;
  button.append(preview);
  button.onclick = () => { active = i; refresh(); };
  $("list").append(button);
  buttons.push(button);
  previews.push(preview);
});

function validate() {
  $("saveJob").disabled = $("saveRegions").disabled = true;
  $("validation").textContent = "";
  if (!source) return;
  try {
    Regions.regions(boxes, frame.width, frame.height);
    $("saveRegions").disabled = false;
    const job = Regions.job($("platform").value, ext, [$("time1").value.trim(), $("time2").value.trim()],
      marks, media[0].duration);
    $("saveJob").disabled = false;
    $("validation").textContent = "可导出。请先核对两次画面的四个分区。";
    return job;
  } catch (error) {
    $("validation").textContent = error.message;
  }
}

function paint(draft) {
  if (!source) return;
  const ctx = frame.getContext("2d");
  ctx.clearRect(0, 0, frame.width, frame.height);
  ctx.drawImage(source, 0, 0, frame.width, frame.height);
  const unit = frame.width / Math.max(1, frame.getBoundingClientRect().width);
  keys.forEach((key, i) => {
    const box = i === active && draft ? draft : boxes[key];
    if (!box) return;
    const [x, y, w, h] = box;
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 4 * unit;
    ctx.strokeRect(x, y, w, h);
    ctx.strokeStyle = i === active ? "#a54312" : "#00685f";
    ctx.lineWidth = 2 * unit;
    ctx.strokeRect(x, y, w, h);
    const left = Math.min(x, frame.width - 18 * unit);
    const top = y >= 18 * unit ? y - 18 * unit : y;
    ctx.fillStyle = ctx.strokeStyle;
    ctx.fillRect(left, top, 18 * unit, 18 * unit);
    ctx.fillStyle = "#fff";
    ctx.font = "bold " + (13 * unit) + "px sans-serif";
    ctx.fillText(String(i + 1), left + 5 * unit, top + 14 * unit);
  });
}

function refresh() {
  pending = null;
  $("feedback").textContent = "";
  $("empty").hidden = !!source;
  frame.hidden = !source;
  $("first").disabled = !source || (movie() && marks[0] == null);
  $("second").disabled = !source || (movie() && marks[1] == null);
  $("first").setAttribute("aria-pressed", showing === 0);
  $("second").setAttribute("aria-pressed", showing === 1);
  $("coords").disabled = $("details").disabled = !source;
  $("order").hidden = movie() || !source || !$("samples").hidden;
  $("timeline").hidden = !movie();
  $("time2row").hidden = movie();
  $("timeLabel").textContent = movie() ? "视频起始时间" : "第一次时间";
  $("marks").textContent = marks.map(v => v == null ? "未选" : v + " ms").join(" → ");
  $("active").textContent = nameOf(active);
  $("size").textContent = source ? frame.width + " × " + frame.height : "";
  $("undo").disabled = !historyStack.length;
  $("reset").disabled = !Object.keys(boxes).length;
  $("count").textContent = Object.keys(boxes).length + " / 4";
  inputs.forEach((el, i) => { el.value = boxes[keys[active]]?.[i] ?? ""; });
  buttons.forEach((button, i) => {
    button.disabled = !source;
    button.setAttribute("aria-pressed", active === i);
    const canvas = previews[i], box = boxes[keys[i]];
    canvas.hidden = !box;
    if (!box) {
      canvas.width = canvas.height = 0;
      return;
    }
    const region = Regions.normalize(box, frame.width, frame.height);
    const crop = Regions.crop(region, frame.width, frame.height);
    const scale = Math.min(1, 640 / crop[2], 180 / crop[3]);
    canvas.width = Math.max(1, Math.round(crop[2] * scale));
    canvas.height = Math.max(1, Math.round(crop[3] * scale));
    canvas.getContext("2d").drawImage(source, ...crop, 0, 0, canvas.width, canvas.height);
  });
  paint();
  validate();
}

function remember() {
  historyStack.push({boxes, active});
  if (historyStack.length > 100) historyStack.shift();
}

function commit(box) {
  const next = {...boxes, [keys[active]]:box};
  try {
    Regions.regions(next, frame.width, frame.height, true);
    remember();
    boxes = next;
    const missing = keys.findIndex(k => !boxes[k]);
    if (missing >= 0) active = missing;
    refresh();
  } catch (error) {
    paint();
    $("feedback").textContent = error.message;
  }
}

function position(e) {
  return Regions.point(e.clientX, e.clientY, frame.getBoundingClientRect(), frame.width, frame.height);
}
frame.onpointerdown = e => {
  if (!e.isPrimary || e.button !== 0 || pending) return;
  frame.setPointerCapture(e.pointerId);
  pending = {id:e.pointerId, start:position(e)};
};
frame.onpointermove = e => {
  if (pending?.id === e.pointerId) paint(Regions.drag(pending.start, position(e)));
};
frame.onpointerup = e => {
  if (pending?.id !== e.pointerId) return;
  const box = Regions.drag(pending.start, position(e));
  pending = null;
  commit(box);
};
frame.onpointercancel = frame.onlostpointercapture = e => {
  if (pending?.id === e.pointerId) { pending = null; paint(); }
};
window.onresize = () => { pending = null; paint(); };
$("apply").onclick = () => commit(inputs.map(el => el.valueAsNumber));
$("coords").onkeydown = e => {
  if (e.key === "Enter" && inputs.includes(e.target)) $("apply").click();
};
$("undo").onclick = () => {
  ({boxes, active} = historyStack.pop());
  refresh();
};
$("reset").onclick = () => { remember(); boxes = {}; active = 0; refresh(); };
$("details").oninput = validate;

function clear() {
  generation++;
  if (media[0] instanceof HTMLVideoElement) {
    const video = media[0];
    video.onloadeddata = video.onseeked = video.onerror = null;
    video.removeAttribute("src");
    video.load();
  }
  urls.forEach(url => URL.revokeObjectURL(url));
  source = null;
  frame.width = frame.height = 0;
  media = []; urls = []; ext = []; marks = [null, null]; boxes = {}; historyStack = [];
  active = showing = 0;
  $("samples").hidden = true;
  $("mode").textContent = "仅本机处理";
  $("files").value = $("platform").value = $("time1").value = $("time2").value = "";
  $("notice").textContent = $("names").textContent = "";
  $("clear").disabled = true;
  refresh();
}

function display(item, width, height) {
  Regions.dimensions(width, height);
  frame.width = width;
  frame.height = height;
  source = item;
  $("clear").disabled = false;
  $("notice").textContent = "";
  updateNames();
  refresh();
}

$("swap").onclick = () => {
  media.reverse();
  ext.reverse();
  showing = 0;
  source = media[0];
  $("time1").value = $("time2").value = "";
  updateNames();
  refresh();
};

function updateNames() {
  const names = movie() ? "clip." + ext[0] : "a." + ext[0] + "、b." + ext[1];
  $("names").textContent = "请按读数顺序将素材副本另存为 " + names + "，与 jobs.ndjson 放在同一目录。";
}

function seek(value) {
  if (!Number.isInteger(value) || value < 0 || value > +$("seek").max) {
    $("feedback").textContent = "请输入视频范围内的整数毫秒。";
    return;
  }
  $("ms").value = $("seek").value = value;
  showing = marks.indexOf(value);
  if (!media[0].seeking && media[0].currentTime === value / 1000) {
    refresh();
    return;
  }
  $("mark1").disabled = $("mark2").disabled = true;
  media[0].currentTime = value / 1000;
}

[$("first"), $("second")].forEach((button, i) => {
  button.onclick = () => {
    if (movie()) return seek(marks[i]);
    showing = i;
    source = media[i];
    refresh();
  };
  $("mark" + (i + 1)).onclick = () => {
    if (media[0].seeking || $("ms").valueAsNumber !== +$("seek").value) return;
    marks[i] = +$("seek").value;
    showing = i;
    refresh();
  };
});
$("seek").oninput = e => seek(e.target.valueAsNumber);
$("ms").onchange = e => seek(e.target.valueAsNumber);

function localURL(file) {
  const url = URL.createObjectURL(file);
  urls.push(url);
  return url;
}

function fail(id, message) {
  if (generation !== id) return;
  clear();
  $("notice").textContent = message;
}

function openVideo(file, id) {
  check(/\.(mp4|mov)$/i.test(file.name) && file.size > 0 && file.size <= 8 * 1024 ** 3, "请选择一个不超过 8 GiB 的 MP4 / MOV，或一次选两张图片。");
  const video = document.createElement("video");
  media = [video];
  video.muted = video.playsInline = true;
  video.preload = "auto";
  video.onerror = () => fail(id, "视频无法解码，请改用本机支持的 MP4 / MOV。");
  video.onloadeddata = () => {
    if (generation !== id) return;
    try {
      check(Number.isFinite(video.duration) && video.duration > 0.8, "视频过短或时长不可用。");
      ext = [file.name.toLowerCase().endsWith(".mov") ? "mov" : "mp4"];
      $("ms").max = $("seek").max = Math.min(3600000, Math.ceil(video.duration * 1000) - 1);
      $("ms").value = $("seek").value = 0;
      $("mark1").disabled = $("mark2").disabled = false;
      showing = -1;
      display(video, video.videoWidth, video.videoHeight);
    } catch (error) { fail(id, error.message); }
  };
  video.onseeked = () => {
    if (generation !== id || video.seeking) return;
    $("mark1").disabled = $("mark2").disabled = false;
    refresh();
  };
  video.src = localURL(file);
}

async function openImages(files, id) {
  check(files.length === 2 && files.every(f => f.size > 0 && f.size <= 32 * 1024 ** 2),
    "请一次选择两张图片，每张最多 32 MiB。");
  const bytes = await Promise.all(files.map(async f => new Uint8Array(await f.arrayBuffer())));
  if (generation !== id) return;
  const extensions = bytes.map(Regions.imageType);
  check(bytes[0].length !== bytes[1].length || bytes[0].some((n, i) => bytes[1][i] !== n),
    "两张图片内容完全相同，请提供两次独立读数。");
  const images = files.map(f => {
    const image = new Image();
    image.src = localURL(f);
    return image;
  });
  await Promise.all(images.map(image => image.decode()));
  if (generation !== id) return;
  const [a, b] = images;
  check(a.naturalWidth === b.naturalWidth && a.naturalHeight === b.naturalHeight, "两张图片的尺寸必须一致。");
  media = images;
  ext = extensions;
  display(a, a.naturalWidth, a.naturalHeight);
}

$("pick").onclick = () => $("files").click();
$("files").onchange = async e => {
  const files = Array.from(e.target.files);
  if (!files.length) return;
  clear();
  const id = generation;
  $("notice").textContent = "正在读取本地素材…";
  $("clear").disabled = false;
  try {
    if (files.length === 1) openVideo(files[0], id);
    else await openImages(files, id);
  } catch (error) {
    fail(id, error instanceof DOMException ? "图片解码失败，请检查文件。" : error.message);
  }
};
$("clear").onclick = clear;
window.onpagehide = clear;

function example(i) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 800;
  const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#f8f5ed";
  ctx.fillRect(0, 0, 800, 800);
  ctx.fillStyle = "#00685f";
  ctx.fillRect(0, 0, 800, 90);
  ctx.font = "600 30px system-ui, sans-serif";
  ctx.fillStyle = "#fff";
  ctx.fillText("森林系列   /   虚构样张 0" + (i + 1), 80, 57);
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const values = {selection:"黑色标准装", stock:"有货", top:"1499.01元", button:"1499.01元"};
  keys.forEach((key, index) => {
    const [x, y, w, h] = boxes[key];
    ctx.font = "600 26px system-ui, sans-serif";
    ctx.fillStyle = "#00685f";
    ctx.fillText(labels[index], 400, y - 28);
    if (key === "button") ctx.fillRect(x - 10, y - 10, w + 20, h + 20);
    // Keep the four single-line crops high contrast, with labels outside.
    ctx.fillStyle = "#fff";
    ctx.fillRect(x, y, w, h);
    ctx.font = '500 56px "Heiti SC", "PingFang SC", sans-serif';
    ctx.fillStyle = "#000";
    ctx.fillText(values[key], 400, y + h / 2);
  });
  return canvas;
}

$("demo").onclick = () => {
  clear();
  boxes = {top:[79,149,642,102], selection:[79,319,642,102],
    stock:[79,490,642,100], button:[79,659,642,102]};
  media = [example(0), example(1)];
  ext = ["png", "png"];
  $("mode").textContent = "虚构示范";
  $("platform").value = "jd";
  $("time1").value = "2026-12-01T10:00:00+08:00";
  $("time2").value = "2026-12-01T10:00:01+08:00";
  $("samples").hidden = false;
  display(media[0], 800, 800);
  $("names").textContent = "仅供演练。可将两张虚构样张与配置下载到同一目录。";
};

function download(blob, name) {
  const link = document.createElement("a");
  const url = URL.createObjectURL(blob);
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
$("png1").onclick = () => media[0].toBlob(blob => download(blob, "a.png"));
$("png2").onclick = () => media[1].toBlob(blob => download(blob, "b.png"));
$("saveRegions").onclick = () => {
  const json = JSON.stringify(Regions.regions(boxes, frame.width, frame.height), null, 2);
  download(new Blob([json + "\n"], {type:"application/json"}), "regions.json");
};
$("saveJob").onclick = () => {
  const job = validate();
  if (job) download(new Blob([JSON.stringify(job) + "\n"], {type:"application/x-ndjson"}), "jobs.ndjson");
};
clear();
