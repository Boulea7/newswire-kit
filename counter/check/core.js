"use strict";

function manualCheck(catalog, review) {
  const training = row => row.model.includes("（虚构）");
  function batch(text) {
    const items = catalog.parse(text);
    const practice = training(items[0]);
    if (items.some(row => training(row) !== practice))
      throw new Error("请将虚构练习与自己的商品分为两个文件");
    return {items,practice,records:[],latest:new Map(),dirty:false,size:0,
      gaps:[],gapsDirty:false,gapSize:0};
  }

  function filter(state, platform, model, pending) {
    return state.items.filter(row =>
      (!platform || platform === row.platform) && (!model || model === row.model) &&
      (!pending || !state.latest.has(row.watch)));
  }

  function read(product, fields, ms) {
    if (!fields.shop || !fields.spec) throw new Error("请逐项核对店铺和完整规格后勾选");
    if (!["in_stock","sold_out","unknown"].includes(fields.stock))
      throw new Error("请选择库存。看不到库存可选「未确认」");
    const selection = fields.selection || null;
    if (selection !== null) catalog.validate([{...product,selection}]);
    const money = value => value === "" ? null : review.fen(value);
    return {at:new Date(ms).toISOString(),selection,stock:fields.stock,
      top_fen:money(fields.top),button_fen:money(fields.button)};
  }

  function append(state, product, first, second) {
    if (!state.items.includes(product) || training(product) !== state.practice)
      throw new Error("商品不属于当前清单");
    const elapsed = Date.parse(second.at)-Date.parse(first.at);
    if (elapsed < 800) throw new Error("两次点击至少间隔 0.8 秒，请重新查看后再记录");
    if (!(elapsed <= 30000)) throw new Error("已超过 30 秒，请重新填写两次");
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    const prefix = state.practice ? "practice-" : "manual-";
    const evidence = prefix + Array.from(bytes,b => b.toString(16).padStart(2,"0")).join("");
    const w = {v:2,via:"manual",product:{...product},platform:product.platform,evidence,
      observed_at:second.at,samples:[first,second]};
    const size = state.size + new TextEncoder().encode(review.encode([w])).length;
    if (size > catalog.limit) throw new Error("本批将超过 8 MiB。请导出已保存记录后另开一批");
    state.size = size;
    state.records.push(w);
    state.latest.set(product.watch,w);
    state.dirty = true;
    return w;
  }

  function output(state) {
    if (!state.records.length) throw new Error("尚无完整记录");
    return {name:(state.practice ? "practice-" : "")+"witnesses.ndjson",
      text:review.encode(state.records)};
  }
  const common = {login_required:"需要登录",needs_verification:"需要验证",blocked:"访问受限",
    rate_limited:"请求过于频繁",network_error:"网络异常"};
  const reasons = {...common,out_of_stock:"无货",sku_mismatch:"规格不符",
    price_hidden:"价格不可见",not_found:"找不到商品"};

  function addGap(state, product, reason, scope = "item", ms = Date.now()) {
    if (!state.items.includes(product)) throw new Error("商品不属于当前清单");
    if (scope !== "item" && scope !== "channel") throw new Error("请选择记录范围");
    if (typeof reason !== "string" || !Object.hasOwn(scope === "channel" ? common : reasons,reason))
      throw new Error("请选择适用于当前范围的原因");
    const gap = {v:2,practice:state.practice,watch:scope === "item" ? product.watch : null,platform:product.platform,
      channel:product.channel,observed_at:new Date(ms).toISOString(),reason,
      product_sha256:scope === "item" ? "0".repeat(64) : null};
    // Reserve the digest length before export. All encoded fields are ASCII.
    const size = state.gapSize + review.encode([gap]).length;
    if (size > catalog.limit) throw new Error("缺口文件将超过 8 MiB，请先导出后另开一批");
    state.gaps.push(gap);
    state.gapSize = size;
    state.gapsDirty = true;
    return gap;
  }

  function undoGap(state, gap) {
    const index = state.gaps.indexOf(gap);
    if (index < 0) throw new Error("缺口不属于当前批次");
    state.gaps.splice(index,1);
    state.gapSize -= review.encode([gap]).length;
    state.gapsDirty = state.gaps.length > 0;
  }

  async function gapOutput(state) {
    if (!state.gaps.length) throw new Error("尚无缺口记录");
    const rows = state.gaps.slice(), products = new Map(state.items.map(item => [item.watch,item]));
    const digests = new Map();
    const encoder = new TextEncoder();
    const out = [];
    for (const event of rows) {
      if (event.watch !== null && !digests.has(event.watch)) {
        const product = products.get(event.watch);
        const payload = JSON.stringify(product,Object.keys(product).sort());
        if (!globalThis.crypto?.subtle) throw new Error("须在本机安全上下文打开核价页");
        const bytes = await crypto.subtle.digest("SHA-256",encoder.encode(payload));
        digests.set(event.watch,Array.from(new Uint8Array(bytes),x=>x.toString(16).padStart(2,"0")).join(""));
      }
      out.push({...event,product_sha256:event.watch === null ? null : digests.get(event.watch)});
    }
    if (rows.length !== state.gaps.length || rows.some((r,i)=>state.gaps[i] !== r))
      throw new Error("导出过程中缺口已变动，请重新导出");
    return {name:(state.practice ? "practice-" : "")+"gaps.ndjson",text:review.encode(out)};
  }

  return {batch,filter,read,append,output,common,reasons,addGap,undoGap,gapOutput};
}

if (typeof module !== "undefined")
  module.exports = manualCheck(require("../catalog.js"),require("../review/core.js"));
