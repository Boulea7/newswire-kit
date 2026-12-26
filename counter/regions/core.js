"use strict";

const Regions = (() => {
  const keys = ["selection", "stock", "top", "button"];
  const platforms = ["jd", "tmall", "taobao", "pdd", "douyin"];

  function check(ok, message) {
    if (!ok) throw new Error(message);
  }

  function imageType(data) {
    if ([255, 216, 255].every((n, i) => data[i] === n)) return "jpg";
    check([137, 80, 78, 71, 13, 10, 26, 10].every((n, i) => data[i] === n),
      "只支持 PNG 和 JPEG 图片。");
    const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
    // The animation control chunk must precede the first image data chunk.
    for (let offset = 8; offset + 12 <= data.length; offset += 12 + view.getUint32(offset)) {
      const type = String.fromCharCode(...data.subarray(offset + 4, offset + 8));
      check(type !== "acTL", "请使用静态截图，不能使用动态 PNG。");
      if (type === "IDAT") return "png";
    }
    throw new Error("PNG 数据不完整。");
  }

  function dimensions(w, h) {
    check(w > 0 && h > 0 && w <= 8192 && h <= 8192 && w * h <= 20000000,
      "画面尺寸不支持。每边最多 8192 像素，总计最多 2000 万像素。");
  }

  function point(clientX, clientY, rect, w, h) {
    const axis = (v, offset, span, size) =>
      Math.max(0, Math.min(size, Math.round((v - offset) / span * size)));
    return [axis(clientX, rect.left, rect.width, w), axis(clientY, rect.top, rect.height, h)];
  }

  function drag([a, b], [x, y]) {
    return [Math.min(a, x), Math.min(b, y), Math.abs(x - a), Math.abs(y - b)];
  }

  // Fixed binary fractions keep shared edges identical after addition in Swift.
  function normalize([x, y, w, h], width, height) {
    const ratio = (v, size) => Math.round(v / size * 2 ** 32) / 2 ** 32;
    const left = ratio(x, width), top = ratio(y, height);
    return [left, top, ratio(x + w, width) - left, ratio(y + h, height) - top];
  }

  function crop([x, y, w, h], width, height) {
    const left = Math.ceil(x * width), top = Math.ceil(y * height);
    return [left, top, Math.floor((x + w) * width) - left, Math.floor((y + h) * height) - top];
  }

  function regions(boxes, width, height, partial = false) {
    dimensions(width, height);
    const result = {};
    for (const key of keys) {
      const box = boxes[key];
      if (!box && partial) continue;
      check(box && box.length === 4 && box.every(Number.isInteger), "请完成四个区域的标定。");
      const [x, y, w, h] = box;
      check(x >= 0 && y >= 0 && x + w <= width && y + h <= height && w > 0 && h > 0,
        "请在画面内框选有宽度和高度的区域。");
      const region = normalize(box, width, height);
      const [, , cw, ch] = crop(region, width, height);
      check(cw >= 12 && ch >= 12, "向内取整后，宽高至少各 12 像素。请略微扩大选框。");
      for (const [a, b, c, d] of Object.values(result)) {
        const [l, t, rw, rh] = region;
        check(l + rw <= a || t + rh <= b || a + c <= l || b + d <= t, "选框与其他区域重叠，请重新框选。");
      }
      result[key] = region;
    }
    return result;
  }

  function instant(value) {
    const match = /^(\d{4}-\d\d-\d\d)T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.(\d{1,6}))?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.exec(value);
    const ms = Date.parse(value);
    check(match && !value.startsWith("0000") && Number.isFinite(ms) &&
      new Date(match[1]).toISOString().startsWith(match[1]) &&
      ms >= -62135596800000 && ms < 253402300800000, "请按示例填写真实日期、时间和时区。");
    return BigInt(ms) * 1000n + BigInt((match[3] || "").padEnd(6, "0").slice(3));
  }

  function job(platform, extensions, times, marks, duration) {
    check(platforms.includes(platform), "请选择对应平台。");
    const gap = "第二次读数须晚于第一次 0.8 至 30 秒。";
    const first = instant(times[0]);
    if (extensions.length === 2) {
      check(extensions.every(x => ["png", "jpg"].includes(x)), "需要两张 PNG 或 JPEG。");
      const delta = instant(times[1]) - first;
      check(delta >= 800000n && delta <= 30000000n, gap);
      return {platform, images: ["a." + extensions[0], "b." + extensions[1]], times: times.slice(0, 2)};
    }
    check(extensions.length === 1 && ["mov", "mp4"].includes(extensions[0]), "需要一个 MOV 或 MP4。");
    check(marks.length === 2 && marks.every(x => Number.isInteger(x) && x >= 0 && x <= 3600000 && x < duration * 1000),
      "请选择视频内的两个时间点，最多至第 3600000 毫秒。");
    check(marks[1] - marks[0] >= 800 && marks[1] - marks[0] <= 30000, gap);
    return {platform, video: "clip." + extensions[0], start: times[0], pts_ms: marks};
  }

  return {keys, platforms, imageType, dimensions, point, drag, normalize, crop, regions, job, check};
})();

if (typeof module !== "undefined") module.exports = Regions;
