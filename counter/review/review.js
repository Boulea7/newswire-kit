"use strict";

const $ = id => document.getElementById(id);
const form = $("decision"), fields = form.elements;
const stock = {in_stock:"有货",sold_out:"售罄",unknown:"库存未知"};
const edition = {domestic:"国行",overseas:"海外版",unsure:"版本未定"};
let state, index, dirty, unsaved, demoFiles;

function node(tag,text) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

function download(name, data) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([data],{type:"application/x-ndjson"}));
  link.download = name + ".ndjson";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href),30000);
}

function start(files, builtIn) {
  state = Review.load(...files);
  demoFiles = builtIn ? files : null;
  $("mode").textContent = state.practice ? "练习模式 · 全部虚构" : "本地批次 · 仅内存";
  $("practice").hidden = !builtIn;
  $("download").textContent = state.practice ? "导出 practice-reviews.ndjson" : "导出 reviews.ndjson";
  $("start").hidden = true;
  $("work").hidden = false;
  unsaved = state.entries.some(e => e.note);
  show(0);
}

$("prior").onchange = () => {
  $("trustLabel").hidden = !$("prior").files.length;
  $("trust").checked = false;
};
for (const id of ["catalog","batch"]) $(id).onchange = () => { $("trust").checked = false; };
$("import").onsubmit = async event => {
  event.preventDefault();
  if ($("prior").files.length && !$("trust").checked) {
    $("loadError").textContent = "续审前请确认旧审批来源。";
    return;
  }
  const controls = Array.from($("import").elements);
  try {
    controls.forEach(c => c.disabled = true);
    const files = ["catalog","batch","prior"].map(id => $(id).files[0]);
    if (files.some(f => f && f.size > 8*1024*1024)) throw new Error("单个文件请控制在 8 MiB 内");
    const inputs = await Promise.all(files.map(async file => {
      if (!file) return "";
      try { return new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()); }
      catch { throw new Error("无法读取本地文件，请确认文件可用且为 UTF-8"); }
    }));
    start(inputs,false);
  } catch (e) {
    $("loadError").textContent = e.message;
  } finally {
    controls.forEach(c => c.disabled = false);
  }
};
$("demo").onclick = () => start(Review.demo(),true);
$("saveWatch").onclick = () => download("watchlist",demoFiles[0]);
$("saveBatch").onclick = () => download("witnesses",demoFiles[1]);
$("restart").onclick = () => {
  if ((dirty || unsaved) && !confirm("丢弃尚未导出的本批修改？")) return;
  state = demoFiles = null;
  $("import").reset();
  $("trustLabel").hidden = true;
  $("loadError").textContent = "";
  $("work").hidden = true;
  $("start").hidden = false;
  $("mode").textContent = "仅在本机处理";
  $("catalog").focus();
};
$("download").onclick = () => {
  if (dirty) return;
  const rows = state.entries.flatMap(e => e.row ? [e.row] : []);
  if (rows.length) download(state.practice ? "practice-reviews" : "reviews", Review.encode(rows));
  unsaved = false;
};

function move(i) {
  if (dirty && !confirm("放弃本条未保存的修改？")) {
    $("jump").selectedIndex = index;
    return;
  }
  show(i);
}
$("jump").onchange = () => move($("jump").selectedIndex);
$("prev").onclick = () => move(index-1);
$("next").onclick = () => move(index+1);
$("cancel").onclick = () => show(index);

function renderQueue() {
  let passed = 0, refused = 0, downgraded = 0;
  $("jump").replaceChildren();
  $("queue").replaceChildren();
  const buttons = document.createDocumentFragment();
  state.entries.forEach(({w,row,note},i) => {
    if (row?.approved) passed++;
    else if (row) refused++;
    if (note) downgraded++;
    const status = note ? "需重审" : row ? (row.approved ? "已通过" : "未通过") : "待核对";
    const title = (i+1) + "　" + Review.markets[w.platform] + " · " + status;
    $("jump").add(new Option(title + "　" + w.evidence,String(i)));
    const button = node("button",title);
    button.append(node("small",w.evidence));
    button.onclick = () => move(i);
    button.setAttribute("aria-current",String(i === index));
    buttons.append(button);
  });
  $("queue").append(buttons);
  $("jump").selectedIndex = index;
  $("progress").textContent = "共 " + state.entries.length + " 条　待核 " + (state.entries.length-passed-refused) +
    "　通过 " + passed + "　未通过 " + refused + (downgraded ? "（含旧审批撤下 " + downgraded + "）" : "");
  $("download").disabled = dirty || passed+refused === 0;
}

function reading(sample,i) {
  const box = node("div","");
  box.className = "reading";
  box.append(node("strong",["第一次","第二次"][i] + " · " + stock[sample.stock]),
    node("small",sample.at),node("p",sample.selection || "规格缺失"));
  for (const [label,key] of [["顶部","top_fen"],["按钮","button_fen"]]) {
    const line = node("p",label+"　");
    line.append(node("b",Review.yuan(sample[key])));
    box.append(line);
  }
  return box;
}

function show(i) {
  index = i;
  dirty = false;
  const {w,row,note} = state.entries[index];
  form.reset();
  renderQueue();
  $("prev").disabled = i === 0;
  $("next").disabled = i+1 === state.entries.length;
  $("heading").textContent = (i+1) + " / " + state.entries.length + "　" +
    Review.markets[w.platform] + " · " + Review.via[w.via];
  $("ref").textContent = w.evidence + "　观察于 " + w.observed_at;
  $("samples").replaceChildren(...w.samples.map(reading));
  $("old").hidden = !note;
  $("old").textContent = note || "";
  $("permission").textContent = "我有权使用这份" + Review.via[w.via] + "证据进行核价。";
  $("watch").replaceChildren(new Option("请选择同平台商品",""));
  const ordered = state.items.filter(item => item.platform === w.platform &&
    (w.v !== 2 || item.watch === w.product.watch));
  const match = item => Review.exact(item.selection,w.samples[1].selection);
  ordered.sort((a,b) => Number(match(b))-Number(match(a)));
  for (const item of ordered) {
    $("watch").add(new Option([item.shop,item.model,item.sku_id,item.region,item.selection,item.watch,
      match(item) ? "规格相同" : "规格待核"].join(" · "),item.watch));
  }
  $("watch").value = row?.watch || "";
  $("saved").hidden = !row;
  $("saved").textContent = row?.approved ?
    ["已通过",row.checked_at,row.origin,Review.yuan(row.confirmed_total_fen),"运费 "+Review.yuan(row.shipping_fen),
      row.list_fen === null ? "直达详情" : "列表 "+Review.yuan(row.list_fen),
      "会员 "+row.member,"补贴 "+row.subsidy,"券 "+row.coupon,row.condition_source,
      row.starts_at && (row.starts_at+" 至 "+row.ends_at),"重审需重新填写"].filter(Boolean).join(" · ") :
    "已保存为未通过，可重新复核。";
  update();
  $("heading").focus({preventScroll:true});
  if ($("heading").getBoundingClientRect().top < 0) $("heading").scrollIntoView();
}

function selected() { return state.items.find(item => item.watch === $("watch").value); }
function update() {
  const {w} = state.entries[index], item = selected();
  $("item").textContent = item ? [item.shop,item.brand,item.model,edition[item.edition],item.variant,item.capacity,
    item.pack+" 件",item.channel,item.region,"商品 "+item.item_id,"SKU "+item.sku_id,item.selection].join(" · ") : "";
  const reason = Review.reason(w,item) || ($("watch").length === 1 ? "清单无同平台商品，无法关联" : "");
  $("problem").classList.toggle("bad",!!reason);
  $("problem").textContent = reason || (item ? "读数与规格一致，请独立核实以下条件。" : "请选择商品后核对。");
  $("terms").disabled = $("approve").disabled = !!reason || !item;
  $("reject").disabled = !item;
  $("cancel").disabled = !dirty;
  $("times").hidden = fields.campaign.value !== "yes";
  fields.list.disabled = fields.listing.value !== "listed";
  $("error").textContent = "";
}
form.oninput = event => {
  if (event.target === $("watch")) {
    const watch = $("watch").value;
    form.reset();
    $("watch").value = watch;
  } else if (event.target.type !== "checkbox") {
    fields.verified.checked = fields.publicOffer.checked = false;
  }
  dirty = true;
  $("download").disabled = true;
  update();
};
form.onsubmit = event => event.preventDefault();

function save(reject) {
  const entry = state.entries[index], item = selected();
  const data = Object.fromEntries(new FormData(form));
  try {
    const row = Review.decide(entry.w,item,{...data,reject},new Date().toISOString());
    if (row.approved && state.entries.some(e => e !== entry && e.row?.approved &&
      e.row.watch === row.watch && Review.instant(e.w.observed_at) === Review.instant(entry.w.observed_at)))
      throw new Error("该商品同一时刻已有通过记录，请核实冲突");
    if (entry.row?.approved && !confirm("替换本条已通过的复核记录？")) return;
    entry.row = row;
    entry.note = "";
    unsaved = true;
    show(index);
    $("saved").scrollIntoView({block:"nearest"});
  } catch (e) { $("error").textContent = e.message; }
}
$("approve").onclick = () => save(false);
$("reject").onclick = () => save(true);
