"use strict";

const Review = (() => {
  const markets = {jd:"京东", taobao:"淘宝", tmall:"天猫", pdd:"拼多多", douyin:"抖音"};
  const permissions = {visible:"page_authorized", ocr:"media_authorized", file:"export_authorized", manual:"manual"};
  const via = {visible:"可见页面", ocr:"图像识别", file:"文件导出", manual:"人工抄录"};
  const identity = ["platform","channel","region","item_id","sku_id"];
  const product = ["model","shop","selection","brand","variant","capacity"];
  const texts = ["member","subsidy","coupon"];
  const pendingKeys = ["evidence","watch","approved"];
  const decisionKeys = [...pendingKeys,"product","checked_at"];
  const approvedKeys = [...decisionKeys,"origin","permission","confirmed_total_fen",
    "confirmed_selection","confirmed_stock",...texts,"shipping_fen","personal","condition_source",
    "starts_at","ends_at","list_fen"];
  const day = 86400000000n;
  const exact = (a,b) => typeof a === "string" && typeof b === "string" && a.normalize() === b.normalize();
  const id = s => typeof s === "string" && /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$/.test(s);
  const label = s => typeof s === "string" && s === s.trim() && [...s].length <= 80 &&
    !!s && !/[@<>]|:\/\/|[\p{C}\p{Z}]/u.test(s.replaceAll(" ",""));
  const known = s => label(s) && !/^(unknown|\?|未知|未确认|n\/a|na|null)$/i.test(s);
  const price = n => Number.isInteger(n) && n > 0 && n <= 100000000;
  const shape = (r, keys) => r && typeof r === "object" && !Array.isArray(r) &&
    Object.keys(r).length === keys.length && keys.every(k => Object.hasOwn(r,k));
  function check(ok, message) {
    if (!ok) throw new Error(message);
  }

  function fen(s, allowZero = false) {
    check(typeof s === "string" && /^\d{1,7}(?:\.\d{1,2})?$/.test(s), "金额请用元，最多两位小数");
    const [whole, frac = ""] = s.split(".");
    const n = Number(whole + frac.padEnd(2,"0"));
    check(price(n) || (allowZero && n === 0), "金额超出范围，只有运费可为零");
    return n;
  }

  function yuan(n) {
    if (n === null) return "未确认";
    return "¥" + Math.floor(n/100).toLocaleString("en-US") + "." + String(n%100).padStart(2,"0");
  }

  // Keep all six fractional digits for interval and campaign boundaries.
  function instant(s) {
    const m = typeof s === "string" && /^(\d{4}-\d\d-\d\dT(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d)(?:\.(\d{1,6}))?(Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.exec(s);
    check(m && m[3] !== "-00:00" && !s.startsWith("0000"), "时间须含日期、秒和时区");
    const utc = new Date(m[1]+"Z");
    const ms = Date.parse(m[1]+m[3]);
    check(Number.isFinite(ms) && utc.toISOString().startsWith(m[1]) &&
      new Date(ms).getUTCFullYear() >= 1 && new Date(ms).getUTCFullYear() <= 9999, "日期无效");
    return BigInt(ms)*1000n + BigInt((m[2] || "").padEnd(6,"0"));
  }

  function validateWatch(w) {
    check(shape(w, [...identity,...product,"watch","edition","pack"]) &&
      [...identity,"watch"].every(k => id(w[k])) && Object.hasOwn(markets,w.platform) &&
      product.every(k => label(w[k])) && ["domestic","overseas","unsure"].includes(w.edition) &&
      Number.isInteger(w.pack) && w.pack >= 1 && w.pack <= 999, "商品字段不符合清单格式");
  }

  function validateWitness(w) {
    const file = w?.via === "file" || (w?.v === 2 && w?.via === "manual");
    check(shape(w, ["v","via","platform","evidence","observed_at","samples",...(file ? ["product"] : [])]) &&
      w.v === (file ? 2 : 1) && id(w.via) && Object.hasOwn(permissions,w.via) && id(w.platform) &&
      Object.hasOwn(markets,w.platform) && id(w.evidence) && w.evidence.length >= 8 &&
      w.evidence.length <= 72 && Array.isArray(w.samples) && w.samples.length === 2,
      "证据字段、编号、来源或读数数量无效");
    if (file) validateWatch(w.product);
    instant(w.observed_at);
    for (const s of w.samples) {
      check(shape(s, ["at","selection","stock","top_fen","button_fen"]) &&
        (s.selection === null || label(s.selection)) && ["in_stock","sold_out","unknown"].includes(s.stock) &&
        [s.top_fen,s.button_fen].every(n => n === null || price(n)), "读数字段无效");
      instant(s.at);
    }
  }

  function sameProduct(snapshot,item) {
    return item && shape(snapshot,Object.keys(item)) &&
      Object.keys(item).every(k => snapshot[k] === item[k]);
  }

  function reason(w, item) {
    const [a,b] = w.samples;
    const delta = instant(b.at)-instant(a.at);
    if (instant(b.at) !== instant(w.observed_at) || delta < 800000n || delta > 30000000n)
      return "观察时间不符或间隔超出 0.8–30 秒";
    if (!exact(a.selection,b.selection)) return "两次规格不同或缺失";
    if (w.samples.some(s => s.stock !== "in_stock")) return "库存未确认或已售罄";
    const amounts = [a.top_fen,a.button_fen,b.top_fen,b.button_fen];
    if (!amounts.every(price) || new Set(amounts).size !== 1) return "四处金额不一致或缺失";
    if (item) {
      if (w.v === 2 && !sameProduct(w.product,item)) return "导出时的商品与清单不符";
      if (w.platform !== item.platform || !exact(item.selection,b.selection)) return "商品平台或规格不符";
      if (item.pack !== 1) return "仅支持单件";
      if (!identity.every(k => known(item[k]) && item[k].toLowerCase() !== "none") ||
          !product.every(k => known(item[k]))) return "商品信息不完整";
    }
    return "";
  }

  function verify(w, item, r, now) {
    const problem = reason(w,item);
    check(!problem,problem);
    check(sameProduct(r.product,item),"商品清单已变更，请重审");
    check(shape(r,approvedKeys) && r.approved === true && r.watch === item.watch &&
      r.evidence === w.evidence && r.permission === permissions[w.via] &&
      r.confirmed_selection === item.selection && r.confirmed_stock === "in_stock" &&
      r.personal === false, "请核实授权、商品、库存及非个人条件");
    check(r.confirmed_total_fen === w.samples[1].button_fen, "独立录入总额与读数不符");
    check(Number.isInteger(r.shipping_fen) && r.shipping_fen >= 0 && r.shipping_fen <= r.confirmed_total_fen &&
      (r.list_fen === null || price(r.list_fen)), "请核实列表价和总额内运费");
    check(texts.every(k => known(r[k])) && ["terms","checkout","detail"].includes(r.condition_source),
      "完整填写会员、补贴、券和依据。无要求填 none");
    const observed = instant(w.observed_at), checked = instant(r.checked_at);
    check(observed <= checked && checked <= instant(now), "观察或核对时间在未来");
    check(r.origin === "backfill" || (r.origin === "captured" && checked-observed <= day), "超过 24 小时请选历史补录");
    if (r.starts_at !== null || r.ends_at !== null || r.coupon !== "none" || r.subsidy !== "none") {
      check(r.starts_at && r.ends_at, "有券、补贴或限时活动须填完整起止时间");
      const end = instant(r.ends_at);
      check(instant(r.starts_at) <= instant(w.samples[0].at) && observed < end, "观察时间不在活动期内");
      check(r.origin === "backfill" || checked < end, "已过期，仅可历史补录");
    }
    return r;
  }

  const training = item => item.model.includes("（虚构）");
  function checkMode(w, practice) {
    check(practice || !/^(practice-|w-example-)/.test(w.evidence),"练习证据只能用于虚构清单");
  }

  function decide(w, item, form, now) {
    check(item && item.platform === w.platform, "请选择同平台商品");
    checkMode(w,training(item));
    const row = {evidence:w.evidence, watch:item.watch, approved:false};
    if (form.reject) {
      if (now === undefined) return row;
      check(instant(now) >= instant(w.observed_at),"核对时间早于观察");
      return {...row,product:{...item},checked_at:now};
    }
    check(form.permission && form.verified && form.publicOffer, "请逐项完成人工确认和来源授权");
    check(["yes","no"].includes(form.campaign), "请确认活动期");
    check(["listed","detail"].includes(form.listing), "请确认列表价来源");
    return verify(w,item,{...row, product:{...item}, approved:true, checked_at:now, origin:form.origin,
      permission:permissions[w.via], confirmed_selection:item.selection, confirmed_stock:"in_stock",
      confirmed_total_fen:fen(form.total), shipping_fen:fen(form.shipping,true),
      list_fen:form.listing === "detail" ? null : fen(form.list),
      member:form.member, subsidy:form.subsidy, coupon:form.coupon, condition_source:form.source,
      starts_at:form.campaign === "yes" ? form.start : null,
      ends_at:form.campaign === "yes" ? form.end : null, personal:false},now);
  }

  function lines(input, title, visit) {
    input.split(/\r?\n/).forEach((line,i) => {
      if (!line.trim()) return;
      try {
        let row;
        try { row = JSON.parse(line); } catch { throw new Error("JSON 格式错误"); }
        // JSON.parse alone silently accepts duplicate keys and converts 1.0 to an integer.
        const stack = [];
        for (const [token] of line.matchAll(/"(?:[^"\\]|\\.)*"\s*:?|[{}]|-?[0-9][.0-9eE+-]*/g)) {
          if (token === "{") stack.push(new Set());
          else if (token === "}") stack.pop();
          else if (token.endsWith(":")) {
            const key = JSON.parse(token.slice(0,-1));
            check(!stack.at(-1).has(key),"同一对象内字段重复");
            stack.at(-1).add(key);
          } else if (!token.startsWith('"')) check(/^\d+$/.test(token),"只接受非负整数");
        }
        visit(row);
      } catch (e) {
        throw new Error(title + " 第 " + (i+1) + " 行 · " + e.message);
      }
    });
  }

  function canKeepLink(w, item, row, now) {
    if (!sameProduct(row.product,item)) return false;
    try {
      const checked = instant(row.checked_at);
      return instant(w.observed_at) <= checked && checked <= instant(now);
    } catch {
      return false;
    }
  }

  function load(watchlist,witnesses,reviews="",now=new Date().toISOString()) {
    const catalog = new Map(), identities = new Set(), queue = new Map();
    let practice;
    lines(watchlist,"商品清单",item => {
      validateWatch(item);
      practice ??= training(item);
      check(training(item) === practice,"请将虚构练习与自己的商品分为两个文件");
      const key = identity.map(k => item[k]).join("/");
      check(!catalog.has(item.watch) && !identities.has(key), "商品编号或身份重复");
      identities.add(key);
      catalog.set(item.watch,item);
    });
    lines(witnesses,"候选证据",w => {
      validateWitness(w);
      checkMode(w,practice);
      if (w.v === 2)
        check(sameProduct(w.product,catalog.get(w.product.watch)),"未找到导出时的同一商品，请恢复原清单");
      check(!queue.has(w.evidence),"证据编号重复");
      queue.set(w.evidence,{w});
    });
    check(queue.size && catalog.size,"清单和证据都不能为空");
    lines(reviews,"复核记录",r => {
      check(shape(r,pendingKeys) || shape(r,decisionKeys) || shape(r,approvedKeys),"复核字段无效");
      const entry = queue.get(r.evidence), item = catalog.get(r.watch);
      check(entry && item && entry.w.platform === item.platform && !entry.row, "关联缺失、平台不符或记录重复");
      if (typeof r.product?.model === "string")
        check(training(r.product) === practice,"旧审批与当前清单的练习模式不符");
      if (entry.w.v === 2)
        check(sameProduct(entry.w.product,item),"请勿更换导出时的商品");
      if (r.approved === false && shape(r,decisionKeys)) {
        check(canKeepLink(entry.w,item,r,now),"未通过记录与原商品或时间不符");
        entry.row = r;
      } else if (r.approved === false && shape(r,pendingKeys)) entry.row = r;
      else {
        check(r.approved === true && shape(r,approvedKeys),"审批字段错误");
        try { entry.row = verify(entry.w,item,r,now); }
        catch (e) {
          entry.note = "旧审批已撤下 · " + e.message;
          entry.row = decide(entry.w,item,{reject:true},canKeepLink(entry.w,item,r,now) ? r.checked_at : undefined);
        }
      }
    });
    const instants = new Map();
    for (const entry of queue.values()) {
      if (!entry.row?.approved) continue;
      const key = entry.row.watch + "/" + instant(entry.w.observed_at);
      const first = instants.get(key);
      if (!first) instants.set(key,entry);
      else for (const duplicate of [first,entry]) {
        duplicate.note = "旧审批已撤下 · 同一商品观察时刻重复";
        duplicate.row = decide(duplicate.w,catalog.get(duplicate.row.watch),{reject:true},duplicate.row.checked_at);
      }
    }
    return {practice,items:[...catalog.values()], entries:[...queue.values()]};
  }

  function demo(ms = Date.now()) {
    const items = [], witnesses = [];
    for (let i=0;i<3;i++) {
      const platform = ["jd","tmall","pdd"][i], selection = "已选：雾青 16GB 标准装";
      const samples = [0,1].map(j => ({at:new Date(ms-60000*(i+1)+1200*j).toISOString(),
        selection,stock:i === 2 ? "sold_out" : "in_stock",top_fen:149990,
        button_fen:i === 1 && j ? 150000 : 149990}));
      items.push({watch:"demo-"+i, platform,channel:"web",region:"CN-31",item_id:"P"+i,sku_id:"S"+i,
        variant:"雾青 标准装",pack:1,capacity:"16GB",model:"星河 X（虚构）",
        shop:["云杉样例店","溪岸样例店","松石样例店"][i],brand:"星河",edition:"domestic",selection});
      witnesses.push({v:i === 1 ? 2 : 1,...(i === 1 ? {product:{...items[i]}} : {}),via:["visible","file","ocr"][i],platform,evidence:"practice-"+i,
        observed_at:samples[1].at,samples});
    }
    return [encode(items),encode(witnesses)];
  }

  function encode(rows) { return rows.map(r => JSON.stringify(r)+"\n").join(""); }
  return {markets,via,fen,yuan,instant,reason,decide,load,demo,encode,exact};
})();
if (typeof module !== "undefined") module.exports = Review;
