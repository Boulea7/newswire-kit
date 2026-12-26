"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const R = require("./core.js");

test("缩放、页面偏移、反向拖动、越界截断", () => {
  for (const scale of [0.125, 0.5, 1, 2]) {
    const rect = {left:13.5, top:-80, width:800 * scale, height:1200 * scale};
    const point = R.point(rect.left + 120 * scale, rect.top + 345 * scale, rect, 800, 1200);
    assert.deepEqual(point, [120, 345]);
    assert.deepEqual(R.drag(point, [4, 7]), [4, 7, 116, 338]);
    assert.deepEqual(R.point(-200, 4000, rect, 800, 1200), [0, 1200]);
  }
});

test("共边不重叠，向内取整，边界不漂移", () => {
  const boxes = {selection:[0,0,30,50], stock:[30,0,71,50], top:[0,50,60,51], button:[60,50,41,51]};
  const regions = R.regions(boxes, 101, 101);
  assert.deepEqual(Object.keys(regions), R.keys);
  assert.equal(regions.stock[0] + regions.stock[2], 1);
  assert.equal(regions.top[1] + regions.top[3], 1);
  assert.equal(regions.selection[2], regions.stock[0]);
  for (const [key, region] of Object.entries(regions)) {
    const [x,y,w,h] = R.crop(region,101,101);
    const [a,b,c,d] = boxes[key];
    assert.ok(x >= a && y >= b && x + w <= a + c && y + h <= b + d);
  }
  assert.throws(() => R.regions({...boxes, stock:[29,0,70,50]}, 101,101));
  assert.throws(() => R.regions({...boxes, top:[0,50,60,52]}, 101,101));
  assert.throws(() => R.regions({}, 101,101));
  assert.throws(() => R.regions({top:[0,0,11,50]}, 128,128,true));
  assert.throws(() => R.regions({top:[0,0,12,50]}, 101,101,true));
  assert.doesNotThrow(() => R.regions({top:[0,0,12,50]},128,128,true));
  assert.throws(() => R.dimensions(5000,5000));
  assert.throws(() => R.dimensions(8193,10));
});

const start = "2026-12-01T10:00:00+08:00";
test("图片工作单校验时区、日历与微秒边界", () => {
  const photo = (end, platform = "jd") => R.job(platform, ["png","jpg"], [start,end]);
  for (const market of R.platforms) {
    const end = "2026-12-01T02:00:00.800000Z";
    assert.deepEqual(photo(end, market), {platform:market, images:["a.png","b.jpg"], times:[start,end]});
  }
  assert.doesNotThrow(() => photo("2026-12-01T02:00:30Z"));
  for (const end of ["2026-12-01T02:00:00.799999Z","2026-12-01T02:00:30.000001Z",
    "2026-12-01T10:00:01","2026-12-01T10:00:01+24:00","2026-11-31T10:00:01+08:00",start]) {
    assert.throws(() => photo(end));
  }
  assert.throws(() => photo("2026-12-01T02:00:01Z","other"));
});

test("视频工作单只接受在时长内的两次整数毫秒", () => {
  const video = (marks, duration = 3601) => R.job("jd", ["mov"], [start], marks, duration);
  assert.deepEqual(video([0,800]), {platform:"jd",video:"clip.mov",start,pts_ms:[0,800]});
  assert.doesNotThrow(() => video([3570000,3600000]));
  for (const marks of [[0,799],[0,30001],[null,800],[0.5,900],[3570001,3600001],[900,0],[-1,800]]) {
    assert.throws(() => video(marks));
  }
  assert.throws(() => video([0,1000], 1));
});

test("在解码前区分静态 PNG、动画标记与不支持的图片", () => {
  const signature = [137,80,78,71,13,10,26,10];
  const chunk = type => [0,0,0,0,...Buffer.from(type),0,0,0,0];
  const png = (...types) => Uint8Array.from([...signature, ...types.flatMap(chunk)]);
  assert.equal(R.imageType(png("IHDR","IDAT")), "png");
  assert.equal(R.imageType(Uint8Array.of(255,216,255)), "jpg");
  assert.throws(() => R.imageType(png("IHDR","acTL","IDAT")), /动态/);
  assert.throws(() => R.imageType(png("IHDR")));
  assert.throws(() => R.imageType(Buffer.from("GIF89a")));
});
