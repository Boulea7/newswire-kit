"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const R = require("./core.js");
const now = "2026-05-04T12:00:00Z";
const inputs = R.demo(Date.parse(now));
const {entries,items} = R.load(...inputs);
const {w} = entries[0], item = items[0];
const form = {permission:true,verified:true,publicOffer:true,total:"1499.90",shipping:"0",listing:"detail",
  member:"none",coupon:"none",subsidy:"none",campaign:"no",source:"detail",origin:"captured"};

test("exact decimal input and yuan display", () => {
  assert.equal(R.fen("0.29"),29);
  assert.equal(R.fen("1499.9"),149990);
  assert.equal(R.yuan(149990),"¥1,499.90");
  assert.equal(R.fen("0",true),0);
  for (const n of ["", "0","-1","1e3","0.0001","1499元","1000000.01",1.23]) assert.throws(() => R.fen(n));
});

test("time offsets and microsecond intervals", () => {
  assert.equal(R.instant("2026-05-04T20:00:00+08:00"),R.instant(now));
  for (const t of ["2025-02-29T12:00:00Z","2026-05-04T12:00:00-00:00","2026-05-04T12:00:00"]) {
    assert.throws(() => R.instant(t));
  }
  const copy = structuredClone(w);
  copy.samples[0].at = "2026-05-04T11:59:00.000001Z";
  for (const [t,ok] of [["00.800000",false],["00.800001",true],["30.000001",true],["30.000002",false]]) {
    copy.observed_at = copy.samples[1].at = "2026-05-04T11:59:"+t+"Z";
    assert.equal(!R.reason(copy,item),ok);
  }
});

test("approval requires independent confirmation, complete conditions and matching SKU", () => {
  for (const key of Object.keys(form)) assert.throws(() => R.decide(w,item,{...form,[key]:""},now),key);
  for (const change of [{shipping:"1500"},{total:"1499.91"},{coupon:"满减"},{listing:"listed"},{member:"未知"}])
    assert.throws(() => R.decide(w,item,{...form,...change},now));
  for (const change of [{selection:"不同规格"},{pack:2},{platform:"tmall"}])
    assert.throws(() => R.decide(w,{...item,...change},form,now));
  for (const i of [1,2]) assert.throws(() => R.decide(entries[i].w,items[i],form,now));
  const row = R.decide(w,item,form,now);
  assert.equal(row.confirmed_total_fen,149990);
  assert.equal(row.permission,"page_authorized");
  assert.equal(row.list_fen,null);
  assert.equal(row.personal,false);
});

test("expired campaigns and delayed checks require backfill", () => {
  const promo = {...form,campaign:"yes",coupon:"满减",start:w.samples[0].at,end:now};
  assert.throws(() => R.decide(w,item,promo,now));
  assert.equal(R.decide(w,item,{...promo,origin:"backfill"},now).starts_at,w.samples[0].at);
  assert.throws(() => R.decide(w,item,{...promo,origin:"backfill",start:w.observed_at},now));
  assert.throws(() => R.decide(w,item,form,"2026-05-05T12:00:00Z"));
});

test("rejections retain the product and decision time and resume independently", () => {
  const rows = entries.map(({w},i) => R.decide(w,items[i],i ? {reject:true} : form,now));
  assert.deepEqual(rows[1],{evidence:"practice-1",watch:"demo-1",approved:false,
    product:items[1],checked_at:now});
  const resumed = R.load(...inputs,R.encode(rows),now);
  assert.deepEqual(resumed.entries.map(e => e.row),rows);
  rows[0].permission = "manual";
  const downgraded = R.load(...inputs,R.encode(rows),now).entries[0];
  assert.ok(downgraded.note);
  assert.equal(downgraded.row.approved,false);
  assert.throws(() => R.load(...inputs,R.encode([rows[0],rows[0]]),now));
});

test("malformed, extra, duplicate or unsafe fields rejected", () => {
  const [a,b] = inputs;
  for (const invalid of [b+b,b.replace('"v":1','"v":1.0'),b.replace('"v":1','"v":1,"v":1'),
    b.replace('"v":1','"v":1,"url":null'),b.replace("雾青","<b>"),b.replace("雾青","https://example.invalid")])
    assert.throws(() => R.load(a,invalid));
  assert.throws(() => R.load(a+a,b));
});

test("repository examples demote the intentionally conflicting records", () => {
  const files = ["watchlist","witnesses","reviews"].map(name =>
    fs.readFileSync(path.join(__dirname,"../../examples",name+".ndjson"),"utf8"));
  const result = R.load(...files,now);
  assert.deepEqual(result.entries.filter(e => e.note).map(e => e.w.evidence),["w-example-5","w-example-7"]);
});

test("a file cannot be reassigned, even with identical price and selection", () => {
  const file = {...w,v:2,via:"file",product:{...item}};
  const other = {...item,watch:"changed",shop:"样例B",item_id:"P9",sku_id:"S9"};
  const texts = [R.encode([item,other]),R.encode([file])];
  assert.equal(R.load(...texts).entries.length,1);
  assert.throws(() => R.decide(file,other,form,now),/导出时/);
  assert.throws(() => R.load(R.encode([{...item,channel:"app"}]),texts[1]),/原清单/);
  const old = R.decide(w,item,form,now);
  const resumed = R.load(R.encode([{...item,item_id:"P9"}]),R.encode([w]),R.encode([old]),now);
  assert.equal(resumed.entries[0].row.approved,false);
});


test("v2 manual observations require a matching product snapshot", () => {
  const manual = {...w,v:2,via:"manual",product:{...item}};
  const catalog = R.encode([item]);
  const evidence = R.encode([manual]);
  assert.equal(R.load(catalog,evidence).entries.length,1);
  assert.equal(R.decide(manual,item,form,now).permission,"manual");
  for (const key of ["shop","sku_id","item_id","region","watch"]) {
    assert.throws(() => R.load(R.encode([{...item,[key]:"other"}]),evidence));
  }
  const {product, ...bare} = manual;
  assert.throws(() => R.load(catalog,R.encode([bare])));
});


test("withdrawn approvals preserve only verified original links, never the import time", () => {
  const old = {...R.decide(w,item,form,now),permission:"manual"};
  const pending = {evidence:w.evidence,watch:item.watch,approved:false};
  const resume = patch => R.load(...inputs,R.encode([{...old,...patch}]),now).entries[0].row;
  for (const checked_at of [w.observed_at,"2026-05-04T19:59:59.999999+08:00",now]) {
    assert.deepEqual(resume({checked_at}),{...pending,product:item,checked_at});
  }
  for (const checked_at of [null,"bad",w.samples[0].at,"2026-05-04T12:00:00.000001Z"])
    assert.deepEqual(resume({checked_at}),pending);
  assert.deepEqual(resume({product:{...item,region:"CN-11"}}),pending);
});

test("duplicate manual observation times retain both original decisions through another import", () => {
  const witnesses = ["practice-a","practice-b"].map(evidence =>
    ({...w,evidence,v:2,via:"manual",product:item}));
  const times = [w.observed_at,"2026-05-04T11:59:59Z"];
  const rows = witnesses.map((v,i) => R.decide(v,item,form,times[i]));
  const resume = records => R.load(inputs[0],R.encode(witnesses),R.encode(records),now).entries.map(e => e.row);
  const rejected = resume(rows);
  assert.deepEqual(rejected,witnesses.map((v,i) => R.decide(v,item,{reject:true},times[i])));
  assert.deepEqual(resume(rejected),rejected);
});

test("imported practice lists, reserved evidence IDs and old approvals cannot cross modes", () => {
  const normal = {...item,model:"Z"};
  const other = {...normal,watch:"a",item_id:"P9"};
  const manual = {...w,evidence:"manual-123"};
  const list = R.encode([normal]);
  assert.equal(R.load(...inputs).practice,true);
  assert.equal(R.load(list,R.encode([manual])).practice,false);
  for (const mixed of [[item,other],[other,item]])
    assert.throws(() => R.load(R.encode(mixed),inputs[1]),/虚构练习/);
  for (const evidence of ["practice-0","w-example-1"]) {
    const sample = {...w,evidence};
    assert.throws(() => R.load(list,R.encode([sample])),/练习证据/);
    assert.throws(() => R.decide(sample,normal,form,now),/练习证据/);
    assert.equal(R.load(inputs[0],R.encode([sample])).practice,true);
  }
  for (const decision of [form,{reject:true}]) {
    const prior = R.decide(manual,item,decision,now);
    assert.throws(() => R.load(list,R.encode([manual]),R.encode([prior]),now),/练习模式/);
  }
});
