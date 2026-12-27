"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const checkout = require("./core.js");
const source = readFileSync(__dirname+"/../../examples/watchlist.ndjson","utf8");
const t = Date.parse("2026-01-02T10:00:00+08:00");
const read = {shop:true,spec:true,selection:"已选：标准装 16GB",stock:"in_stock",top:"120",button:"120"};
const terms = {seller_key:"shopA",delivery:true,specVerified:true,final_sku:"S10",purchase:"single",terms:"none",permission:true,verified:true,publicOffer:true,listing:"detail",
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

const synthetic=source.replaceAll("CN-31","CN-310101").replaceAll("星河 X（虚构）","合成测试机").replaceAll("demo-","sample-");
const observed={...read,actual_region:"CN-310101",actual_sku:"S10",actual_item_id:"P11",actual_shop:"样例店1"};

test("正式模式每次独立核对实际 SKU、商品号与店名，不用清单补空",()=>{
  const b=checkout.start(synthetic), [p]=b.state.items;
  for(const time of [t,t+1000]) {
    assert.throws(()=>checkout.sample(b,p,read,time),/重新抄录/);
    for(const k of ["actual_sku","actual_item_id","actual_shop"])
      assert.throws(()=>checkout.sample(b,p,{...observed,[k]:"其他"},time),/不符/);
    checkout.sample(b,p,observed,time);
  }
  checkout.store(b,p,terms,t+2000);
  const receipt=checkout.receipt(b);
  assert.equal(receipt.schema,"checkout-v3");
  assert.deepEqual(receipt.entries[0].witness.samples.map(s=>[s.actual_sku,s.actual_item_id,s.actual_shop]),
    [["S10","P11","样例店1"],["S10","P11","样例店1"]]);
  assert.equal(checkout.preview(b,t+3000,true)[0].fen,12000);
  assert.equal(checkout.preview(b,t+3000,true)[1].status,"未记录");
  checkout.sample(b,p,observed,t+4000);
  checkout.store(b,p,{failure:"identity_missing"},t+5000);
  assert.equal(receipt.entries[1].witness.samples.length,1);
  const gap=checkout.preview(b,t+6000,true)[0];
  assert.equal(gap.failure,"identity_missing");
  assert.equal(gap.fen,undefined);
});

test("满减按商品金额判断门槛，运费不计入，检查抵扣与当日窗口",()=>{
  const b=checkout.start(synthetic),[p]=b.state.items;
  const when=Date.parse("2026-01-01T23:59:59.500+08:00");
  checkout.sample(b,p,observed,when);
  checkout.sample(b,p,observed,when+1000);
  for(const coupon of ["满2000减100","满 128.01 元减 10 元","满128减11","每满100减10",
                       "满200-10","满128-11","满200抵10"])
    assert.throws(()=>checkout.store(b,p,{...discount,coupon},when+2000),/满减/);
  checkout.store(b,p,{...discount,coupon:"满１２８元减１０元"},when+2000);
  assert.equal(checkout.preview(b,when+3000,true)[0].fen,undefined);
  assert.match(checkout.preview(b,when+3000,false)[0].status,/条件价/);
  for(const ms of [when+3000,when+4000]) checkout.sample(b,p,observed,ms);
  assert.throws(()=>checkout.store(b,p,{...discount,subsidy:"预售尾款"},when+5000),/预付款/);
  assert.equal(checkout.store(b,p,{...discount,coupon:"满128-10"},when+5000).review.approved,true);
});

test("正式记录拦截条件价、地区和规格矛盾，时钟倒退中断旧价",()=>{
  for(const [selection,problem] of [
    ["标准装 16GB 三人成团",/优惠/],["会员专享",/优惠/],["直播间专享",/优惠/],
    ["标准装 16MB",/容量/],["标准装 16GB×2",/套内/],["RTX5060 16GB",/型号/]
  ]) {
    const b=checkout.start(synthetic.replaceAll("合成测试机","RTX5070")
      .replaceAll("已选：标准装 16GB",selection)),[p]=b.state.items;
    for(const time of [t,t+1000]) checkout.sample(b,p,{...observed,selection},time);
    assert.throws(()=>checkout.store(b,p,terms,t+2000),problem);
  }
  const b=checkout.start(synthetic),[p]=b.state.items;
  for(const time of [t,t+1000]) {
    assert.throws(()=>checkout.sample(b,p,{...observed,actual_region:"CN-310102"},time),/区县/);
    checkout.sample(b,p,observed,time);
  }
  for(const patch of [{purchase:"conditional"},{delivery:false},{member:"付费会员"},{final_sku:"S11"},
      {listing:"listed",list:"200",list_sku:"S11"},{...discount,coupon:"仅SKU-B"}])
    assert.throws(()=>checkout.store(b,p,{...terms,...patch},t+2000));
  checkout.store(b,p,terms,t+2000);
  checkout.store(b,p,{failure:"sold_out"},t-500);
  assert.equal(checkout.receipt(b).clock_unsafe,true);
  assert.match(checkout.preview(b,t+5000,true)[0].status,/时钟/);
});

test("型号、料号、速率、套内倍数和购买资格分别校验",()=>{
  function attempt(selection,patch={}) {
    const base=JSON.parse(synthetic.split("\n")[0]);
    const item={...base,model:"WD_BLACK SN850X",capacity:"2TB",variant:"2TB 无散热片",selection,...patch};
    const b=checkout.start(JSON.stringify(item)),[p]=b.state.items;
    for(const ms of [t,t+1000]) checkout.sample(b,p,{...observed,selection},ms);
    return checkout.store(b,p,terms,t+2000);
  }
  for(const value of ["SN850X ２ＴＢ","SN850X2TB","WDS200T2X0E 2TB","SN850X 2TB 7300MB/s","SN850X 2TB 40Gbps"])
    assert.equal(attempt(value).review.approved,true,value);
  for(const value of ["数量：2件","两件装","2×2TB","SN770","带散热片","请选择规格",
    "领券价","用券价","PLUS价","定金","预售尾款","以旧换新价","每满1000减100","12期每期","满200-10","仅限北京"])
    assert.throws(()=>attempt("SN850X 2TB "+value),/保存待核|另行核对/,value);
  for (const channel of ["app-presale","installment","plus"])
    assert.throws(()=>attempt("SN850X 2TB",{channel}),/优惠/);
  const kit={model:"DDR5",capacity:"16GB×2",variant:"套装",pack:1};
  assert.equal(attempt("2×16GB",kit).review.approved,true);
  assert.throws(()=>attempt("已选：双条套装",kit),/套内/);
  assert.throws(()=>attempt("2×16GB",{...kit,pack:2}),/仅支持单件/);
  const gpu={model:"RTX 5070 Ti 16G",capacity:"16GB",variant:"TUF-RTX5070TI-O16G-GAMING"};
  assert.equal(attempt("5070 Ti 16GB OC",gpu).review.approved,true);
  assert.equal(attempt("5070 Ti 16GB OC 256bit",gpu).review.approved,true);
  assert.throws(()=>attempt("5060 Ti 16GB OC",gpu),/型号/);
  assert.throws(()=>attempt("RTX 5070 Ti 8GB",{...gpu,capacity:"8GB"}),/容量/);
});

test("新一轮首读倒退，晚保存也不能恢复旧价",()=>{
  const b=checkout.start(synthetic),[p]=b.state.items;
  for(const [ms,save] of [[15000,19000],[13000,23000]]) {
    for(const dt of [0,1700]) checkout.sample(b,p,observed,t+ms+dt);
    checkout.store(b,p,terms,t+save);
  }
  assert.equal(checkout.receipt(b).clock_unsafe,true);
  assert.equal(checkout.preview(b,t+30000,false)[0].fen,undefined);
});
