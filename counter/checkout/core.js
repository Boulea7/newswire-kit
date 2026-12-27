"use strict";

// Only the local form's allowlisted product fields enter the receipt.
function counterCheckout(catalog, review, check) {
  const failures = ["login","challenge","sold_out","unclear","personal","mismatch","incomplete","identity_missing","clock_anomaly"];
  const privateText = /https?:|@|手机号|联系人|收货|住址|密码|验证码|cookie|token|bearer|password|订单号|支付码|(?:^|\D)1[3-9]\d{9}(?!\d)/i;
  const requireSafe = values => {
    if (values.some(value => privateText.test(value))) throw Error("请去除个人信息和链接");
  };
  function start(text) {
    const state = check.batch(text);
    for (const row of state.items)
      requireSafe(["shop","brand","model","capacity","variant","selection"].map(k => row[k]));
    return {state, clockUnsafe:false, entries:[], pending:[], size:new TextEncoder().encode(JSON.stringify(state.items)).length};
  }

  function identity(item, fields, practice) {
    const {actual_sku,actual_item_id,actual_shop} = fields;
    const actual = {actual_sku,actual_item_id,actual_shop};
    if (practice && !Object.values(actual).some(Boolean)) return {};
    const unknown = /^(unknown|unsure|none|n\/a|na|null|[?？-]|未知|未确认|待确认|未选择|请选择|不详|不确定)$/i;
    if (Object.values(actual).some(v => !v || unknown.test(v)))
      throw Error("请从确认页重新抄录 SKU 号、商品号和店铺。不可见请保存待核");
    if (actual_sku!==item.sku_id || actual_item_id!==item.item_id || actual_shop!==item.shop)
      throw Error("确认页 SKU 号、商品号或店铺与清单不符，请保存待核");
    if (practice) return {};
    if (!/^CN-[1-9][0-9]{5}$/.test(item.region) || item.region.endsWith("00") ||
        fields.actual_region!==item.region)
      throw Error("配送区县不符或不完整，请核对 CN- 加六位区县代码。不确定请保存待核");
    return {...actual,actual_region:fields.actual_region};
  }

  function sample(batch, item, fields, ms) {
    if (!batch.state.items.includes(item)) throw Error("商品不在清单");
    if (!batch.pending.length) checkSpace(batch);
    if (!review.exact(fields.selection,item.selection))
      throw Error("已选原文与清单不符，请复查或保存规格不符");
    if (batch.pending.length && batch.pending[0].item !== item) throw Error("不能更换商品");
    const actual = identity(item,fields,batch.state.practice);
    const last=batch.entries.at(-1);
    if (!batch.state.practice && last && Date.parse(last.review.checked_at)>ms) batch.clockUnsafe=true;
    const reading = {...check.read(item, fields, ms),...actual};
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

  function verifyCoupon(detail,parts) {
    const conditions = Object.values(detail).map(v=>v.normalize("NFKC").replace(/\s/g,""));
    const rules = conditions.filter(v=>v.includes("满"));
    if (!rules.length) return;
    const match = /^满[¥￥]?([0-9]+(?:\.[0-9]{1,2})?)元?[-减][¥￥]?([0-9]+(?:\.[0-9]{1,2})?)元?$/.exec(rules[0]);
    if (!match || rules.length!==1) throw Error("仅支持单项满减，例如满100减10。复杂规则请保存待核");
    if (review.fen(match[1],true)>parts.goods_fen) throw Error("优惠前商品金额未达到满减门槛");
    if (review.fen(match[2])!==parts.discount_fen) throw Error("满减抵扣与优惠合计不符，请保存待核");
  }

  // Extract complete capacity tokens after separating model numbers and part numbers.
  // A bandwidth (MB/s) is not a capacity. A multiplier belongs to the sales unit.
  function specConflict(item) {
    const norm=s=>s.normalize("NFKC").toUpperCase();
    const labels=[item.model,item.variant,item.selection].map(norm);
    const text=labels.join("|").replace(/\s/g,"");
    if (/请选择|待选择|未选择|未选定|选择规格|规格不明|待确认|尚未选择/.test(text)) return true;
    const qty=/(?:数量|购买件数|共)[:：]?([0-9]+|[一二两三四五六七八九十]+)|([0-9]+|[一二两三四五六七八九十]+)(?:件|套|份)(?:装|包)?/g;
    for (const m of text.matchAll(qty)) if (!["1","一"].includes(m[1]||m[2])) return true;
    const cold=/无散热片|不带散热片|无散热马甲|裸盘/g;
    if (cold.test(text) && /带散热片|含散热片|自带散热|带散热马甲/.test(text.replace(cold,""))) return true;
    const models=new Set(), gpu=/(?:RTX|GTX|RX)\s*\d{4}/.test(labels[0]);
    function separate(label) {
      const collect=value=>{
        models.add(value.replace(/\s/g,"").replace(/^(RTX|GTX|RX|I[3579]-?)/,""));
        return " ";
      };
      const clean=label.replace(/(?<![A-Z0-9])(?:SN\s*[0-9]{3,4}[A-Z]?|(?:RTX|GTX|RX)\s*[0-9]{4}(?:\s*(?:TI|XTX?|D))?(?:\s*(?:SUPER|V2))?|(?:I[3579]-?)?[0-9]{5}(?:KF|KS|K|F))/g,collect);
      return gpu?clean.replace(/(?<![A-Z0-9])(?:[2-5]0[5-9]0|[679][0-9][0-9]0)(?:\s*(?:TI|XTX?|D))?(?:\s*(?:SUPER|V2))?(?![0-9]|\s*(?:MHZ|MT|MB|GB|RPM))/g,collect):clean;
    }
    function sizes(label) {
      const sizes=new Set();
      for (const [,before,n,unit,after] of label.matchAll(/(?<![A-Z0-9.])(?:([0-9]+)\s*[×X*]\s*)?([0-9]+(?:\.[0-9]+)?)\s*([MGT])B?(?![A-WYZ]|\s*[\/／]\s*(?:S|秒)|\s*每秒)(?:\s*[×X*]\s*([0-9]+))?/g))
        sizes.add([n,unit,before||after||"1",before&&after?after:"1"].join(":"));
      return sizes;
    }
    const values=labels.map(s=>sizes(separate(s))), expected=sizes(norm(item.capacity));
    if (models.size>1 || expected.size>1) return true;
    if ([...expected].some(size=>size.split(":")[2]!=="1" && !values[2].has(size))) return true;
    return values.some(v=>[...v].some(size=>!expected.has(size)));
  }

  // Mirror checkout._issue. These checks can detect conflicts, never infer eligibility.
  function verifyOffer(item,form,ordinary) {
    const compact=s=>s.normalize("NFKC").toUpperCase().replace(/\s/g,"");
    const labels=[item.model,item.variant,item.selection,item.channel].map(compact);
    const text=labels.join("/");
    const details=[form.member,form.coupon,form.subsidy].map(v=>compact(v||""));
    const restricted=/(?:^|[-_])(?:PLUS|MEMBER|COUPON|GROUP|SUBSIDY)(?:$|[-_])/.test(compact(item.channel));
    const markers=/会员|拼单|拼团|成团|人团|人拼|拼购|拼价|团长|拼着买|开团|参团|团购|团价|直播|新客|新人|首单|专享|补贴|券后|粉丝|百亿|支付立减|满减|限时|专属|VIP/;
    if (ordinary && (restricted || markers.test(text) || [form.member,form.coupon,form.subsidy,form.start,form.end]
        .some(v=>v && v!=="none")))
      throw Error("发现优惠或拼团条件，请复核条件或保存待核");
    if (!ordinary && details.some(v=>v.includes("SKU")))
      throw Error("优惠指定了 SKU，适用范围需另查，请保存待核");
    const payment=/定金|订金|预售|尾款|首付|月供|月付|每期|分期|[0-9]+期|元\/月|以旧换新|换购|抵扣价|PRE[-_]?(?:SALE|ORDER)|DEPOSIT|INSTAL{1,2}MENT|MONTHLY/;
    if ([...labels,...details].some(v=>payment.test(v)) || (ordinary && /券|满¥?[0-9]|[0-9.]+折|立减|PLUS(?:价|专享|会员)|限购|仅限|秒杀/.test(text)))
      throw Error("该价含优惠、预付款或换购条件，请另行核对");
    if (specConflict(item)) throw Error("型号、款式、容量或套内数量冲突，请保存待核");
    if (form.final_sku!==item.sku_id || (form.listing==="listed" && form.list_sku!==item.sku_id))
      throw Error("明细或列表价 SKU 与所选不符，请换款后重新核价");
    if (!/^[A-Za-z][A-Za-z0-9_-]{0,31}$/.test(form.seller_key||"") ||
        /^(unknown|none|na|null|unsure)$/i.test(form.seller_key) || !form.delivery || !form.specVerified)
      throw Error("请核实销售主体、税票、配送、料号和包装数量，不清楚请保存待核");
    requireSafe([form.seller_key]);
    if (!["single","conditional"].includes(form.purchase) || (ordinary && form.purchase!=="single"))
      throw Error("请确认是否单买。拼团、直播或会员专享须注明条件");
    const claimed=/自营|SELF[-_]?OPERATED/i.test(item.shop+"/"+item.channel) ||
      /^(self|direct)$/i.test(item.channel);
    if (claimed && !form.selfVerified) throw Error("自营须核对平台标记及销售主体，否则保存待核");
    return {final_sku:form.final_sku,list_sku:form.listing==="listed"?form.list_sku:null,
      seller_key:form.seller_key.toLowerCase(),purchase:form.purchase,delivery:true,spec_verified:true,
      self_verified:!!form.selfVerified};
  }

  function store(batch,item,form,ms) {
    if (!batch.pending.length) checkSpace(batch);
    if (!batch.state.items.includes(item) || batch.pending.some(p => p.item !== item))
      throw Error("商品不匹配");
    const now = new Date(ms).toISOString();
    let w = batch.pending[1]?.w;
    let entry;
    const last=batch.entries.at(-1);
    if (!batch.state.practice && ((last && Date.parse(last.review.checked_at)>ms) ||
        batch.pending.some(p=>Date.parse(p.reading.at)>ms))) batch.clockUnsafe=true;
    if (!batch.state.practice && form.failure==="clock_anomaly") batch.clockUnsafe=true;
    if (batch.clockUnsafe && !form.failure) form={failure:"clock_anomaly"};
    if (form.failure) {
      if (!failures.includes(form.failure)) throw Error("请选择原因");
      // A failure can occur before reading any amount. Never invent a duplicate reading.
      if (batch.clockUnsafe) w=undefined;
      w ??= {v:2,via:"manual",platform:item.platform,product:{...item},
        evidence:(batch.state.practice?"practice-":"manual-")+crypto.randomUUID(),
        observed_at:now,samples:batch.pending.map(p=>p.reading).filter(s=>Date.parse(s.at)<=ms)};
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
      verifyCoupon(detail,parts);
      entry = {witness:w,review:r,failure:null,parts};
    }
    if (!batch.state.practice)
      entry.verification=form.failure?null:verifyOffer(item,form,form.terms==="none");
    batch.size += new TextEncoder().encode(JSON.stringify(entry)).length+1;
    batch.entries.push(entry);
    batch.pending=[];
    return entry;
  }
  function receipt(batch) {
    if (!batch.entries.length || batch.pending.length) throw Error("请先保存当前核价结果");
    return {schema:batch.state.practice?"checkout-v1":"checkout-v3",
            ...(batch.state.practice?{}:{clock_unsafe:batch.clockUnsafe}),practice:batch.state.practice,watchlist:batch.state.items,
            entries:batch.entries};
  }
  // One line per target. Never carry a price across a newer gap.
  function preview(batch,ms,today) {
    const day=86400000, offset=8*3600000;
    const start=today ? Math.floor((ms+offset)/day)*day-offset : ms-day;
    const latest=new Map(), seen=new Map(), repeated=new Set();
    const keysOf=p=>["item/"+p.item_id,"shop/"+p.shop].map(k=>[p.platform,p.region,p.sku_id,k].join("/"));
    for (const e of batch.entries) {
      for (const id of keysOf(e.witness.product)) {
        if (seen.has(id) && seen.get(id)!==e.review.watch) repeated.add(id);
        seen.set(id,e.review.watch);
      }
    }
    for (const e of batch.entries) {
      const at=Date.parse(e.witness.observed_at), key=e.review.watch;
      const prev=latest.get(key);
      if (!prev || at>prev.at) latest.set(key,{at,e});
      else if (at===prev.at) prev.conflict=true;
    }
    return batch.state.items.map(item=>{
      const row=latest.get(item.watch);
      if (!row) return {item,status:"未记录"};
      const {at,e,conflict}=row;
      const {review:r,witness:w}=e;
      const base={item,at};
      if (batch.clockUnsafe) return {...base,status:"时钟异常，整批待核"};
      if (keysOf(item).some(id=>repeated.has(id))) return {...base,status:"同一商品规格跨渠道重复，待核"};
      if (conflict) return {...base,status:"同一时刻有多条记录"};
      if (at>ms || Date.parse(r.checked_at)>ms || at<start || Date.parse(w.samples[0]?.at)<start)
        return {...base,status:"不在时间范围内"};
      if (e.failure) return {...base,status:"待核",failure:e.failure};
      if (item.edition!=="domestic") return {...base,status:"非国内版或版本待确认"};
      if (r.ends_at && Date.parse(r.ends_at)<=ms) return {...base,status:"活动过期"};
      if (r.ends_at) return {...base,status:"条件价 · 仅复核金额，资格待查",fen:r.confirmed_total_fen};
      return {...base,status:"普通价候选",fen:r.confirmed_total_fen};
    });
  }
  return {start,sample,store,receipt,preview};
}
if (typeof module!=="undefined") module.exports=counterCheckout(require("../catalog.js"),
  require("../review/core.js"),require("../check/core.js"));
