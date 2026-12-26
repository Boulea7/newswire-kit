"use strict";

function manualCheck(catalog, review) {
  const training = row => row.model.includes("（虚构）");
  function batch(text) {
    const items = catalog.parse(text);
    const practice = training(items[0]);
    if (items.some(row => training(row) !== practice))
      throw new Error("请将虚构练习与自己的商品分为两个文件");
    return {items,practice,records:[],latest:new Map(),dirty:false,size:0};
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
  return {batch,filter,read,append,output};
}

if (typeof module !== "undefined")
  module.exports = manualCheck(require("../catalog.js"),require("../review/core.js"));
