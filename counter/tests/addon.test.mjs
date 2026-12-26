import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const source = file => readFileSync(new URL("../addon/" + file, import.meta.url), "utf8");
const approved = source("approved.js");
const picker = source("picker.js");

test("only activeTab and scripting, no automatic entry points", () => {
  const manifest = JSON.parse(source("manifest.json"));
  assert.deepEqual(manifest.permissions, ["activeTab","scripting"]);
  assert.equal(manifest.manifest_version, 3);
  for (const key of ["host_permissions","content_scripts","background","optional_permissions"])
    assert.equal(key in manifest, false);
  assert.doesNotMatch([approved,picker,source("popup.js")].join("\n"),
    /\.click\(|dispatchEvent|\.submit\(|\bfetch\b|XMLHttpRequest|WebSocket|\.cookie\b|localStorage|sessionStorage|\.searchParams|\.outerHTML|\.innerHTML|\.getAttribute\(/);
});

test("exact origin only, regardless of malformed allowlist entries", () => {
  const ctx = vm.createContext({URL});
  vm.runInContext(approved, ctx);
  assert.equal(ctx.counterAllows("https://shop.test"), false);
  assert.equal(ctx.counterAllows("http://127.0.0.1:8877"), true);
  const invalid = ["http://127.0.0.1:8878", "http://shop.test", "https://*.test", "https://shop.test/",
    "https://shop.test/path","https://shop.test?item", "https://shop.test#fragment","https://user@shop.test"];
  ctx.counterApproved = ["https://shop.test",...invalid];
  assert.equal(ctx.counterAllows("https://shop.test"), true);
  for (const origin of [...invalid,"https://sub.shop.test","https://shop.test:9443","https://shop.test.invalid"])
    assert.equal(ctx.counterAllows(origin), false, origin);
});

test("login routes, visible challenge labels and forms stop before positioning", () => {
  for (const path of ["/login", "/auth/verify", "/order/checkout", "/account/profile"]) {
    const {ctx} = page();
    ctx.location.pathname = path;
    assert.equal(ctx.startCounter("jd"),false);
  }
  const {ctx, document, nodes} = page();
  nodes[0].innerText = "请先登录";
  document.elementsFromPoint = ()=>[nodes[0]];
  document.querySelectorAll = query => query.startsWith("h1") ? [nodes[0]] : [];
  assert.equal(ctx.startCounter("jd"),false);
  document.querySelectorAll = query => query.startsWith("input") ? [nodes[0]] : [];
  assert.equal(ctx.startCounter("jd"),false);
});

const normal = ["已选：示例 16GB 标准装","¥1499","提交前价 1499.00 元","有货"];

function page() {
  let now = Date.parse("2026-01-01T08:00:00Z"), host, pane;
  const timers = new Map();
  const events = () => ({
    listeners:{},
    addEventListener(type, fn, opts) {
      this.listeners[type] = e => { if (!opts?.signal.aborted) fn(e); };
    }
  });
  const style = {opacity:"1", visibility:"visible", filter:"none", clipPath:"none", maskImage:"none",
    transform:"none", textDecorationLine:"none", fontSize:"14px", textTransform:"none", color:"rgb(1, 2, 3)", content:"none"};
  const nodes = normal.map((innerText,i) => {
    const box = {left:16, right:216, top:i*40, bottom:i*40+20, width:200, height:20};
    return {innerText, isConnected:true, checkVisibility:()=>true, childNodes:[{}], firstChild:{nodeType:3},
      getClientRects:()=>[box], getBoundingClientRect:()=>box, scrollWidth:200, clientWidth:200,
      scrollHeight:20, clientHeight:20, getAnimations:()=>[], matches:()=>false, closest:()=>null};
  });
  const document = {
    ...events(), visibilityState:"visible", hasFocus:()=>true, querySelectorAll:()=>[],
    documentElement:{append(el) { host = el; document.activeElement = host; }},
    elementsFromPoint(x,y) { return [host,nodes[Math.floor(y/40)]]; },
    createElement(tag) {
      if (tag === "iframe") pane = {...events(),documentElement:{style:{}}};
      return {style:{}, attachShadow:()=>({append(){}}), contentDocument:pane, contentWindow:{focus(){}}, remove(){}};
    },
    createRange() { return {selectNodeContents(el) {this.el = el;}, getClientRects() {return this.el.getClientRects();}}; }
  };
  const ctx = vm.createContext({
    MutationObserver:class {
      constructor(callback) { document.mutate = callback; }
      observe() {}
      disconnect() {}
    },
    ...events(), document, URL, AbortController, crypto, innerWidth:800, innerHeight:600, Node:{TEXT_NODE:3},
    getComputedStyle:el=>({...style,...el.style}), location:{origin:"http://127.0.0.1:8877"},
    Date:class extends Date {constructor() {super(now);}},
    setTimeout(fn,ms) { timers.set(ms, fn); return ms; }, clearTimeout(ms) { timers.delete(ms); }
  });
  vm.runInContext("window = top = globalThis;" + approved + picker,ctx);
  function pick(indices = [0,1,2,3], trusted = true) {
    for (const i of indices) pane.listeners.click({isTrusted:trusted, detail:1, button:0, clientX:60, clientY:i*40+10});
  }
  function tick(ms=1200) { now += ms; timers.get(1200)?.(); return ctx.reviewCounter(); }
  return {ctx, nodes, pick, tick, document};
}

test("two independent reads preserve complete text, amount in fen and actual timestamps", () => {
  const {ctx,nodes,pick,tick} = page();
  nodes[1].innerText = "￥0.01";
  nodes[2].innerText = "合计 0.01元";
  assert.equal(ctx.startCounter("jd"), true);
  pick();
  assert.equal(ctx.reviewCounter(),null);
  const row = tick();
  assert.match(row.evidence,/^w-[a-z0-9-]{36}$/);
  const sample = {selection:normal[0], top_fen:1, button_fen:1, stock:"in_stock"};
  assert.deepEqual(JSON.parse(JSON.stringify(row)), {
    via:"visible",v:1,platform:"jd",evidence:row.evidence, observed_at:"2026-01-01T08:00:01.200Z",
    samples:[{...sample, at:"2026-01-01T08:00:00.000Z"}, {...sample, at:"2026-01-01T08:00:01.200Z"}]
  });
  ctx.cancelCounter();
  assert.equal(ctx.reviewCounter(),null);
});

test("reject personal or ambiguous text, amounts without currency and unavailable stock", () => {
  for (const [i, cells] of [
    [0, ["普通标题","已选：电话 10000000000","已选：收货地址","已选：foo@example.test",
      "已选：token-abc","已选：未确认","已选：A\u200bB","已选：" + "甲".repeat(78)]],
    [1, ["0元","1499","JPY 1499","¥1499起","¥1499-1599","定金 ¥1499","¥1499.001","¥1499 ¥1499"]],
    [3, ["已售罄","未知","补货中"]]
  ]) for (const cell of cells) {
    const {ctx,nodes,pick,tick} = page();
    nodes[i].innerText = cell;
    assert.equal(ctx.startCounter("jd"),true);
    pick();
    assert.equal(tick(),null,cell);
  }
});

test("unsafe, occluded, repeated, unstable or unfocused targets stop", () => {
  for (const mutate of [
    p=>p.nodes[0].innerText = "已选：其他 32GB",
    p=>p.nodes[2].innerText = "¥100",
    p=>p.nodes[3].isConnected = false,
    p=>p.nodes[0].checkVisibility = ()=>false,
    p=>p.nodes[0].style = {opacity:"0"},
    p=>p.nodes[0].getAnimations = ()=>[{playState:"running"}],
    p=>p.nodes[0].childNodes.push({}),
    p=>p.document.hasFocus = ()=>false,
    p=>p.document.visibilityState = "hidden",
    p=>p.document.elementsFromPoint = ()=>[{}],
    p=>p.document.querySelectorAll = ()=>[p.nodes[1]],
    p=>p.document.mutate(),
    p=>p.ctx.listeners.blur()
  ]) {
    const p = page();
    p.ctx.startCounter("jd");
    p.pick();
    mutate(p);
    assert.equal(p.tick(),null,String(mutate));
  }
  for (const [indices, trusted, ms] of [[[0,1,1,3],true,1200],[undefined,false,1200],[undefined,true,799],[undefined,true,30001]]) {
    const p = page();
    p.ctx.startCounter("jd");
    p.pick(indices,trusted);
    assert.equal(p.tick(ms),null);
  }
});

async function popup(url, data) {
  const calls = [], ui = new Map();
  function getElementById(id) {
    if (!ui.has(id)) ui.set(id, {
      append(){}, removeAttribute(name) { delete this[name]; }, setAttribute(name,value) { this[name] = value; },
      querySelector:()=>({textContent:"京东"}), classList:{toggle(){}}
    });
    return ui.get(id);
  }
  const parts = ["grant","prepare","collect","review"].map(id=>Object.assign(getElementById(id), {id}));
  const ctx = vm.createContext({
    URL,Blob,setTimeout,window:{close(){}},
    document:{getElementById,createElement:()=>({}),querySelectorAll:()=>parts},
    chrome:{
      tabs:{query:async()=>[{url,id:1}]},
      scripting:{executeScript:async request=>{
        calls.push(request);
        return [{result:{data,picking:false}}];
      }}
    }
  });
  vm.runInContext(approved + source("popup.js"),ctx);
  await new Promise(resolve=>setImmediate(resolve));
  return {calls, get:getElementById};
}

test("non-approved origin never injects, approved tab requires two explicit checks", async () => {
  const blocked = await popup("https://other.test/path");
  assert.equal(blocked.calls.length,0);
  const {get,calls} = await popup("http://127.0.0.1:8877/demo");
  assert.equal(calls.length,1);
  assert.equal(get("grant").hidden,false);
  get("market").value = "jd";
  get("market").onchange();
  assert.equal(get("next").disabled,true);
  get("permit").checked = true;
  get("permit").onchange();
  assert.equal(get("next").disabled,false);
  get("next").onclick();
  assert.equal(get("prepare").hidden,false);
  get("allow").onchange();
  assert.equal(get("begin").disabled,true);
  get("allow").checked = true;
  get("allow").onchange();
  assert.equal(get("begin").disabled,false);
  await get("begin").onclick();
  assert.deepEqual(Array.from(calls[1].files), ["approved.js","picker.js"]);
  assert.deepEqual(Array.from(calls[2].args), ["http://127.0.0.1:8877","jd"]);
});

test("the download is gated on manual review and consists of one NDJSON line", async () => {
  const {ctx,pick,tick} = page();
  ctx.startCounter("jd");
  pick();
  const witness = tick();
  const {get} = await popup("http://127.0.0.1:8877/", witness);
  assert.equal(get("review").hidden,false);
  assert.equal(get("save").href,undefined);
  get("confirm").checked = true;
  get("confirm").onchange();
  const {resolveObjectURL} = await import("node:buffer");
  const blob = resolveObjectURL(get("save").href);
  assert.equal(await blob.text(), JSON.stringify(witness)+"\n");
  get("confirm").checked = false;
  get("confirm").onchange();
  assert.equal(get("save").href,undefined);
});
