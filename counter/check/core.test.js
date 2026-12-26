"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const check = require("./core.js");
const catalog = require("../catalog.js");
const review = require("../review/core.js");

const rows = catalog.demo().map((row,i) => ({...row,model:i ? "A" : "B",watch:"watch-"+i}));
const list = catalog.encode(rows);
const fields = {shop:true,spec:true,selection:rows[0].selection,stock:"in_stock",top:"18.19",button:"18.19"};
const start = Date.parse("2026-01-01T00:00:00.123Z");
function record(state,ms,patch = {},row = state.items[0]) {
  return check.append(state,row,check.read(row,fields,start),
    check.read(row,{...fields,...patch},start+ms));
}

test("time boundaries and full v2 manual snapshot", () => {
  const state = check.batch(list);
  for (const ms of [-1,0,799,30001]) assert.throws(() => record(state,ms));
  assert.equal(state.records.length,0);
  const w = record(state,800);
  assert.deepEqual(w,{v:2,via:"manual",platform:"jd",evidence:w.evidence,
    observed_at:"2026-01-01T00:00:00.923Z",product:rows[0],
    samples:["123","923"].map(t => ({at:"2026-01-01T00:00:00."+t+"Z",
      selection:fields.selection,stock:"in_stock",top_fen:1819,button_fen:1819}))});
  assert.notEqual(w.product,state.items[0]);
  assert.match(w.evidence,/^manual-[a-f0-9]{32}$/);
  assert.equal(review.reason(w,rows[0]),"");
  const second = record(state,30000);
  assert.notEqual(w.evidence,second.evidence);
  assert.equal(state.latest.get(w.product.watch),second);
  assert.deepEqual(check.output(state),{name:"witnesses.ndjson",text:review.encode([w,second])});
});

test("filters intersect and pending excludes recorded items", () => {
  const s = check.batch(list);
  assert.deepEqual(check.filter(s,"","A",true),rows.slice(1));
  assert.deepEqual(check.filter(s,"pdd","A",true),[rows[2]]);
  assert.deepEqual(check.filter(s,"jd","A",false),[]);
  record(s,1500,{stock:"sold_out"});
  assert.deepEqual(check.filter(s,"jd","",true),[]);
  assert.deepEqual(check.filter(s,"jd","",false),[rows[0]]);
});

test("missing, conflicting and sold out observations are retained for review", () => {
  const s = check.batch(list);
  for (const patch of [{stock:"sold_out"},{stock:"unknown"},{top:""},{button:"18.20"},
    {selection:"其他"},{selection:"",top:"",button:""}]) {
    const w = record(s,1500,patch);
    assert.ok(review.reason(w,w.product));
  }
  const last = s.records.at(-1).samples[1];
  assert.equal(last.top_fen,null);
  assert.equal(last.button_fen,null);
  assert.equal(last.selection,null);
  assert.equal(s.records.length,6);
});

test("invalid inputs, mixed lists and different batch references fail closed", () => {
  const s = check.batch(list);
  for (const patch of [{shop:false},{spec:false},{stock:""},{stock:"yes"},{top:"0"},
    {button:"1.234"},{selection:"https://example.com"}]) assert.throws(() => record(s,2000,patch));
  const demo = check.batch(catalog.encode(catalog.demo()));
  assert.throws(() => check.batch(catalog.encode([rows[0],catalog.demo()[1]])),/虚构/);
  assert.throws(() => record(s,1500,{},demo.items[0]));
  assert.throws(() => check.output(s));
  record(demo,2000);
  assert.equal(check.output(demo).name,"practice-witnesses.ndjson");
  s.size = catalog.limit;
  assert.throws(() => record(s,1500),/8 MiB/);
  assert.equal(s.records.length,0);
});

test("offline page restrictions", () => {
  const html = fs.readFileSync(__dirname+"/index.html","utf8");
  assert.match(html,/connect-src 'none'/);
  assert.match(html,/form-action 'none'/);
  assert.doesNotMatch(html,/https?:|<iframe/i);
  for (const file of ["core.js","check.js"]) {
    assert.doesNotMatch(fs.readFileSync(__dirname+"/"+file,"utf8"),
      /fetch\(|XMLHttpRequest|WebSocket|localStorage|sessionStorage|document\.cookie/);
  }
});

test("manual exports enter review with their original store and SKU", () => {
  const s = check.batch(list);
  record(s,1200);
  record(s,1500,{button:""},s.items[1]);
  const {text} = check.output(s);
  assert.deepEqual(review.load(list,text).entries.map(entry => entry.w),s.records);
  const changed = catalog.encode(rows.map(r => ({...r,shop:"其他店"})));
  assert.throws(() => review.load(changed,text),/同一商品/);
});

test("clicks use the real handler clock, clear every input and isolate practice", async () => {
  const elements = new Map();
  const element = () => ({
    value:"",checked:false,add(){},append(){},setAttribute(){},replaceChildren(){},focus(){},
    reset(){for (const key of Object.keys(fields)) Object.assign(get(key),{value:"",checked:false});}
  });
  const get = id => {
    if (!elements.has(id)) elements.set(id,element());
    return elements.get(id);
  };
  let now = start;
  const window = {confirm:()=>true,addEventListener(){}};
  const document = {getElementById:get,createElement:element};
  require("node:vm").runInNewContext(fs.readFileSync(__dirname+"/check.js","utf8"),{
    window,document,Option:class {},setInterval(){},clearInterval(){},
    Catalog:catalog,Review:review,manualCheck:()=>check,TextDecoder,
    Date:class extends Date {static now(){return now;}}
  });
  const bytes = new TextEncoder().encode(list);
  get("file").files = [{size:bytes.length,arrayBuffer:async () => bytes.buffer}];
  await get("file").onchange();
  function fill() {
    for (const [key,value] of Object.entries(fields))
      get(key)[typeof value === "boolean" ? "checked" : "value"] = value;
    get("readings").oninput();
  }
  fill();
  get("save").onclick();
  for (const key of ["stock","selection","top","button"]) assert.equal(get(key).value,"");
  get("save").onclick();
  assert.match(get("problem").textContent,/请选择库存/);
  fill();
  now += 799;
  get("save").onclick();
  assert.match(get("problem").textContent,/0.8/);
  now++;
  get("save").onclick();
  assert.match(get("reason").textContent,/待独立复核/);
  get("demo").onclick();
  assert.equal(get("download").disabled,true);
  get("demo").onclick();
  assert.equal(get("download").disabled,false);
  assert.match(get("count").textContent,/已记录 1 组/);
});
