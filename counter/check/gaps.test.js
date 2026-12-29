"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const check = require("./core.js");
const catalog = require("../catalog.js");
const review = require("../review/core.js");

const list = catalog.encode(["web","app"].map((channel,i) =>
  ({...catalog.demo()[0],watch:"watch-"+i,model:"A",channel})));
const time = "2026-01-02T03:04:05.678Z", now = Date.parse(time);

test("gaps preserve the selected channel and never count as price evidence", async () => {
  const s = check.batch(list), [web,app] = s.items;
  check.addGap(s,web,"price_hidden","item",now);
  check.addGap(s,app,"login_required","channel",now);
  const digest = require("node:crypto").createHash("sha256")
    .update(JSON.stringify(web,Object.keys(web).sort())).digest("hex");
  const lines = [
    {v:2,practice:false,watch:"watch-0",platform:"jd",channel:"web",observed_at:time,reason:"price_hidden",product_sha256:digest},
    {v:2,practice:false,watch:null,platform:"jd",channel:"app",observed_at:time,reason:"login_required",product_sha256:null}
  ];
  assert.deepEqual(await check.gapOutput(s),{name:"gaps.ndjson",text:lines.map(g => JSON.stringify(g)+"\n").join("")});
  assert.deepEqual(check.filter(s,"","",true),s.items);
  assert.throws(() => check.output(s));
  assert.equal(s.dirty,false);
  assert.equal(s.gapsDirty,true);
  const fields = {shop:true,spec:true,selection:web.selection,stock:"in_stock",top:"18",button:"18"};
  const w = check.append(s,web,check.read(web,fields,now),check.read(web,fields,now+1000));
  assert.equal(check.output(s).text,review.encode([w]));
  check.undoGap(s,s.gaps[0]);
  assert.equal((await check.gapOutput(s)).text,JSON.stringify(lines[1])+"\n");
  check.undoGap(s,s.gaps[0]);
  assert.equal(s.gapSize,0);
  assert.equal(s.gapsDirty,false);
  assert.equal(s.dirty,true);
  await assert.rejects(check.gapOutput(s));
});

test("channel scope must be explicit and never accepts SKU reasons", async () => {
  const s = check.batch(list), row = s.items[0];
  for (const reason of ["login_required","needs_verification","blocked","rate_limited","network_error"]) {
    assert.equal(check.addGap(s,row,reason).watch,row.watch);
    assert.equal(check.addGap(s,row,reason,"channel").watch,null);
  }
  for (const reason of ["out_of_stock","sku_mismatch","price_hidden","not_found"]) {
    assert.equal(check.addGap(s,row,reason).watch,row.watch);
    assert.throws(() => check.addGap(s,row,reason,"channel"));
  }
  for (const reason of ["",null,"other","constructor","__proto__",["blocked"]])
    assert.throws(() => check.addGap(s,row,reason));
  assert.throws(() => check.addGap(s,row,"blocked","all"));
  assert.throws(() => check.addGap(s,check.batch(list).items[0],"blocked"));
  assert.throws(() => check.undoGap(s,{...s.gaps[0]}));
  s.gapSize = catalog.limit;
  assert.throws(() => check.addGap(s,row,"blocked"),/8 MiB/);
  assert.equal(s.gaps.length,14);
  const demo = check.batch(catalog.encode(catalog.demo()));
  check.addGap(demo,demo.items[0],"blocked");
  assert.equal((await check.gapOutput(demo)).name,"practice-gaps.ndjson");
});

test("handlers reset scope and preserve unsaved gaps across practice and cancelled import", async () => {
  const elements = new Map();
  function element() {
    return {value:"",children:[],add(){},reset(){},focus(){},setAttribute(){},
      append(...nodes){this.children.push(...nodes);},replaceChildren(...nodes){this.children=nodes;}};
  }
  const get = id => {
    if (!elements.has(id)) elements.set(id,element());
    return elements.get(id);
  };
  let beforeUnload, prompt, downloaded;
  const window = {confirm(message){prompt=message;return false;},
    addEventListener(name,fn){if (name === "beforeunload") beforeUnload=fn;}};
  const document = {getElementById:get,createElement:tag =>
    tag === "a" ? {click(){downloaded=this.download;}} : element()};
  vm.runInNewContext(fs.readFileSync(__dirname+"/check.js","utf8"),{
    window,document,Option:class {},clearInterval(){},setTimeout(){},Blob,URL:{createObjectURL(){return "blob:test";}},
    Catalog:catalog,Review:review,manualCheck:()=>check,TextDecoder,
    Date:class extends Date {static now(){return now;}}
  });
  const bytes = new TextEncoder().encode(list);
  get("file").files = [{size:bytes.length,arrayBuffer:async () => bytes.buffer}];
  await get("file").onchange();
  assert.equal(get("gapScope").value,"item");
  assert.equal(get("gapSave").disabled,true);
  get("gapScope").value = "channel";
  get("gapScope").onchange();
  get("gapReason").value = "blocked";
  get("gapReason").onchange();
  get("gapSave").onclick();
  assert.equal(get("gapScope").value,"item");
  assert.equal(get("gapReason").value,"");
  assert.equal(get("download").disabled,true);
  get("demo").onclick();
  assert.equal(get("gapDownload").hidden,true);
  let warned=false;
  beforeUnload({preventDefault(){warned=true;}});
  assert.equal(warned,true);
  get("demo").onclick();
  await get("file").onchange();
  assert.match(prompt,/缺口/);
  assert.equal(get("gapDownload").hidden,false);
  await get("gapDownload").onclick();
  assert.equal(downloaded,"gaps.ndjson");
  beforeUnload({preventDefault(){assert.fail("already exported");}});
  get("gapHistory").open = true;
  get("gapHistory").ontoggle();
  get("gapList").children[0].children[1].onclick();
  assert.equal(get("gapHistory").hidden,true);
  assert.equal(get("gapDownload").hidden,true);
});
