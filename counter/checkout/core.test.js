"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const checkout = require("./core.js");
const source = readFileSync(__dirname+"/../../examples/watchlist.ndjson","utf8");
const t = Date.parse("2026-01-02T10:00:00+08:00");
const read = {shop:true,spec:true,selection:"已选：标准装 16GB",stock:"in_stock",top:"120",button:"120"};
const terms = {terms:"none",permission:true,verified:true,publicOffer:true,listing:"detail",
  goods:"120",shipping:"0",discount:"0",total:"120"};
const discount = {...terms,terms:"conditional",goods:"128",shipping:"2",discount:"10",
  member:"none",coupon:"满100减10",subsidy:"none",start:"2026-01-01T00:00:00+08:00",end:"2026-01-03T00:00:00+08:00"};

test("四种离线核价情形：京东普通、淘宝有券、拼多多售罄、抖音金额变化",()=>{
  const b=checkout.start(source);
  const [jd,tb,pdd,dy]=b.state.items;
  assert.deepEqual([jd,tb,pdd,dy].map(p=>p.platform),["jd","taobao","pdd","douyin"]);
  for(const item of [jd,tb,pdd,dy]) {
    const first=item===pdd?{...read,stock:"sold_out",button:""}:read;
    checkout.sample(b,item,first,t);
    checkout.sample(b,item,item===dy?{...read,button:"110"}:first,t+1000);
    if(item===pdd || item===dy) {
      assert.throws(()=>checkout.store(b,item,terms,t+2000),/售罄|金额不一致/);
      checkout.store(b,item,{failure:item===pdd?"sold_out":"mismatch"},t+2000);
    } else checkout.store(b,item,item===jd?terms:discount,t+2000);
  }
  const out=checkout.receipt(b);
  assert.equal(out.practice,true);
  assert.deepEqual(out.entries.map(e=>e.review.approved),[true,true,false,false]);
  assert.deepEqual(out.entries[1].parts,{goods_fen:12800,discount_fen:1000});
});
test("防止错绑、无意复制、隐私文本与明细错账",()=>{
  const b=checkout.start(source), [p,q]=b.state.items;
  assert.throws(()=>checkout.sample(b,p,{...read,selection:"其他 SKU"},t),/清单/);
  checkout.sample(b,p,read,t);
  assert.throws(()=>checkout.sample(b,q,read,t+1000),/更换/);
  assert.throws(()=>checkout.sample(b,p,read,t+799),/间隔/);
  checkout.sample(b,p,read,t+1000);
  assert.throws(()=>checkout.receipt(b),/保存/);
  assert.throws(()=>checkout.store(b,p,{...discount,coupon:"电话13800138000"},t+2000),/个人/);
  assert.throws(()=>checkout.store(b,p,{...terms,shipping:"5"},t+2000),/含运/);
  assert.throws(()=>checkout.store(b,p,{...terms,publicOffer:false},t+2000),/确认/);
  assert.throws(()=>checkout.store(b,p,{...terms,discount:"5"},t+2000),/优惠/);
  assert.throws(()=>checkout.store(b,p,{...discount,start:""},t+2000),/起止/);
  checkout.store(b,p,{failure:"personal"},t+2000);
  assert.equal(checkout.receipt(b).entries[0].review.approved,false);
});
test("无法登录或需要验证不伪造两次读数",()=>{
  const b=checkout.start(source),[p]=b.state.items;
  checkout.store(b,p,{failure:"login"},t);
  checkout.sample(b,p,read,t+1000);
  checkout.store(b,p,{failure:"challenge"},t+2000);
  assert.deepEqual(checkout.receipt(b).entries.map(e=>e.witness.samples.length),[0,1]);
});
