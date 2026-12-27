"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const checkout = counterCheckout(Catalog,Review,manualCheck(Catalog,Review));
  const editions = {domestic:"国内版",overseas:"海外版",unsure:"版本待确认"};
  let batch,item,dirty=false;
  let offset;
  function readClock() {
    const ms=Date.now();
    if (batch && !batch.state.practice && Math.abs(ms-performance.now()-offset)>2000)
      batch.clockUnsafe=true;
    return ms;
  }
  function run(fn) {
    $("warning").textContent="";
    try { fn(); } catch(e) { $("warning").textContent=e.message; }
  }
  const localTime = ms=>new Date(ms+8*3600000).toISOString().slice(0,19).replace("T"," ");
  function preview() {
    const today=$("today").checked, now=readClock();
    $("asof").textContent="北京时间 "+localTime(now)+" · "+(today?"今日零时起":"近 24 小时");
    const reasons=new Map(Array.from($("reason").options,o=>[o.value,o.text]));
    const rows=document.createDocumentFragment();
    for (const {item:p,status,fen,at,failure} of checkout.preview(batch,now,today)) {
      const li=document.createElement("li"), label=document.createElement("p");
      const heading=document.createElement("b");
      heading.textContent=[Review.markets[p.platform],p.shop].join(" · ");
      const detail=document.createElement("details"), more=document.createElement("summary");
      more.textContent=[p.watch,p.channel,p.region,"商品与选项"].join(" / ");
      const identity=document.createElement("p");
      identity.textContent=[p.brand,p.selection,"商品 "+p.item_id].join(" / ");
      detail.append(more,identity);
      label.textContent=[p.model,p.variant,editions[p.edition],p.capacity+" × "+p.pack,"SKU "+p.sku_id].join(" / ");
      const result=document.createElement("strong");
      result.textContent=[status,reasons.get(failure),fen && Review.yuan(fen)].filter(Boolean).join(" · ");
      li.dataset.tone=status==="普通价候选"?"quote":status==="未记录"?"empty":"check";
      li.append(heading,label,result);
      if (at) {
        const time=document.createElement("time");
        time.dateTime=new Date(at).toISOString();
        time.textContent=localTime(at);
        li.append(time);
      }
      li.append(detail);
      rows.append(li);
    }
    $("rows").replaceChildren(rows);
  }
  $("today").onchange=$("refresh").onclick=preview;
  function reset() {
    item=batch.state.items[$("item").selectedIndex];
    $("product").textContent=item.model+" · "+item.shop;
    $("identity").textContent=[item.channel,item.region,"商品 "+item.item_id,"SKU "+item.sku_id,
      editions[item.edition],item.variant,item.capacity+" × "+item.pack].join(" / ");
    $("choice").textContent=item.selection;
    $("summary").textContent="";
    $("read").reset(); $("terms").reset();
    $("read").hidden=$("item").disabled=false;
    $("terms").hidden=$("list").hidden=$("conditional").hidden=true;
    $("reason").value="";
    $("step").textContent="第 1 次读数";
    $("download").disabled=!batch.entries.length;
    const passed=batch.entries.filter(e=>e.review.approved).length;
    $("count").textContent="复核 "+passed+" 组　待核 "+(batch.entries.length-passed)+" 组";
  }
  function load(text) {
    const next=checkout.start(text);
    $("item").replaceChildren(...next.state.items.map(p=>new Option(
      Review.markets[p.platform]+" · "+p.model+" · "+p.watch,p.watch)));
    batch=next;
    offset=Date.now()-performance.now();
    $("verification").hidden=$("listSku").hidden=batch.state.practice;
    $("mode").textContent=(batch.state.practice?"虚构练习":"本机记录")+"　/　关闭前请导出";
    $("demo").disabled=$("open").disabled=true;
    $("desk").hidden=false;
    $("help").hidden=!batch.state.practice;
    $("actual").hidden=batch.state.practice;
    $("preview").hidden=false;
    preview();
    reset();
  }
  $("demo").onclick=()=>run(()=>load(Catalog.encode(["jd","taobao","pdd","douyin"].map(
    (platform,i)=>({...Catalog.demo()[0],watch:"demo-"+i,platform})))));
  $("open").onclick=()=>$("file").click();
  $("file").onchange=async()=>{
    const file=$("file").files[0];
    $("file").value="";
    if (!file || batch) return;
    try {
      if (file.size>Catalog.limit) throw Error("清单超过 8 MiB");
      const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
      if (!batch) load(text);
    } catch(e) { $("help").textContent=e.message; }
  };
  $("item").onchange=()=>run(reset);
  for (const id of ["read","terms"]) $(id).onsubmit=e=>e.preventDefault();
  const fields=id=>Object.fromEntries(new FormData($(id)));
  $("capture").onclick=()=>run(()=>{
    const w=checkout.sample(batch,item,fields("read"),readClock());
    $("item").disabled=$("download").disabled=dirty=true;
    $("read").reset();
    if (!w) {
      $("step").textContent="第 2 次读数 · 请重新查看";
      $("read").elements[batch.state.practice?"selection":"actual_sku"].focus();
      return;
    }
    $("read").hidden=true;
    const reason=Review.reason(w,item);
    $("summary").textContent="两次记录间隔 "+(Date.parse(w.samples[1].at)-Date.parse(w.samples[0].at))/1000+" 秒";
    if (reason) throw Error(reason+"，请保存待核");
    $("terms").hidden=false;
    $("terms").elements.goods.focus();
  });
  $("terms").elements.terms.onchange=e=>$("conditional").hidden=e.target.value!=="conditional";
  $("terms").elements.listing.onchange=e=>$("list").hidden=e.target.value!=="listed";
  const stamp=s=>s ? s+(s.length===16?":00":"")+"+08:00" : "";
  function save(form) {
    checkout.store(batch,item,form,readClock());
    dirty=true;
    preview();
    $("notice").textContent=item.watch+" 已保存 · 尚未导出";
    reset();
  }
  $("approve").onclick=()=>run(()=>{
    const f=fields("terms");
    save({...f,start:stamp(f.start),end:stamp(f.end)});
  });
  $("reject").onclick=()=>run(()=>{
    if (!$("reason").value) throw Error("请选择待核原因");
    save({failure:$("reason").value});
  });
  $("download").onclick=()=>run(()=>{
    readClock();
    preview();
    const data=checkout.receipt(batch);
    const blob=new Blob([JSON.stringify(data)],{type:"application/json"});
    const a=document.createElement("a");
    a.href=URL.createObjectURL(blob);
    a.download=(data.practice?"practice-":"")+"checkout.json";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    dirty=false;
    $("notice").textContent="请确认收据已下载 · 本批可继续追加";
  });
  window.addEventListener("beforeunload",e=>{
    if (dirty) {e.preventDefault();e.returnValue=true;}
  });
})();
