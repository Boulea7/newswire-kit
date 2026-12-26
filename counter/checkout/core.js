"use strict";

// Only the local form's allowlisted product fields enter the receipt.
function counterCheckout(catalog, review, check) {
  const failures = ["login","challenge","sold_out","unclear","personal","mismatch","incomplete"];
  const privateText = /https?:|@|手机号|联系人|收货|住址|密码|验证码|cookie|token|bearer|password|订单号|支付码|(?:^|\D)1[3-9]\d{9}(?!\d)/i;
  const requireSafe = values => {
    if (values.some(value => privateText.test(value))) throw Error("请去除个人信息和链接");
  };
  function start(text) {
    const state = check.batch(text);
    for (const row of state.items)
      requireSafe(["shop","brand","model","capacity","variant","selection"].map(k => row[k]));
    return {state, entries:[], pending:[], size:new TextEncoder().encode(JSON.stringify(state.items)).length};
  }

  function sample(batch, item, fields, ms) {
    if (!batch.state.items.includes(item)) throw Error("商品不在清单");
    if (!batch.pending.length) checkSpace(batch);
    if (!review.exact(fields.selection,item.selection))
      throw Error("已选原文与清单不符，请复查或保存规格不符");
    if (batch.pending.length && batch.pending[0].item !== item) throw Error("不能更换商品");
    const reading = check.read(item, fields, ms);
    if (!batch.pending.length) {
      batch.pending.push({reading,item});
      return;
    }
    if (batch.pending.length !== 1) throw Error("请先处理上一组");
    const w = check.append(batch.state,item,batch.pending[0].reading,reading);
    batch.pending.push({reading,item,w});
    return w;
  }

  // Reserve room for both product copies, review and samples before collecting.
  function checkSpace(batch) {
    if (batch.size > 16*1024*1024-32768 || batch.state.size > catalog.limit-16384)
      throw Error("请导出当前收据，重新载入清单另开一批");
  }

  function store(batch,item,form,ms) {
    if (!batch.pending.length) checkSpace(batch);
    if (!batch.state.items.includes(item) || batch.pending.some(p => p.item !== item))
      throw Error("商品不匹配");
    const now = new Date(ms).toISOString();
    let w = batch.pending[1]?.w;
    let entry;
    if (form.failure) {
      if (!failures.includes(form.failure)) throw Error("请选择原因");
      // A failure can occur before reading any amount. Never invent a duplicate reading.
      w ??= {v:2,via:"manual",platform:item.platform,product:{...item},
        evidence:(batch.state.practice?"practice-":"manual-")+crypto.randomUUID(),
        observed_at:now,samples:batch.pending.map(p=>p.reading)};
      entry={witness:w,review:review.decide(w,item,{reject:true},now),failure:form.failure,parts:null};
    } else {
      if (!w) throw Error("请独立记录两次");
      const ordinary = form.terms === "none";
      if (!ordinary && form.terms !== "conditional") throw Error("请核实本单优惠条件");
      const parts = {goods_fen:review.fen(form.goods),discount_fen:review.fen(form.discount,true)};
      const detail = ordinary ? {member:"none",coupon:"none",subsidy:"none"} :
        {member:form.member,coupon:form.coupon,subsidy:form.subsidy};
      requireSafe(Object.values(detail));
      if (!ordinary && Object.values(detail).every(s => s === "none")) throw Error("请注明优惠条件");
      if (ordinary && parts.discount_fen) throw Error("有优惠需注明条件");
      const r = review.decide(w,item,{...detail,permission:form.permission,verified:form.verified,
        publicOffer:form.publicOffer, campaign:ordinary?"no":"yes",start:form.start,end:form.end,
        origin:"captured",source:"checkout",listing:form.listing,list:form.list,
        shipping:form.shipping,total:form.total},now);
      if (parts.goods_fen <= parts.discount_fen ||
          parts.goods_fen - parts.discount_fen + r.shipping_fen !== r.confirmed_total_fen)
        throw Error("商品金额减优惠加运费与含运总额不符");
      entry = {witness:w,review:r,failure:null,parts};
    }
    batch.size += new TextEncoder().encode(JSON.stringify(entry)).length+1;
    batch.entries.push(entry);
    batch.pending=[];
    return entry;
  }
  function receipt(batch) {
    if (!batch.entries.length || batch.pending.length) throw Error("请先保存当前核价结果");
    return {schema:"checkout-v1",practice:batch.state.practice,watchlist:batch.state.items,
            entries:batch.entries};
  }
  return {start,sample,store,receipt};
}
if (typeof module!=="undefined") module.exports=counterCheckout(require("../catalog.js"),
  require("../review/core.js"),require("../check/core.js"));
