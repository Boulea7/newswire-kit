"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const check = manualCheck(Catalog,Review);
  const desk = $("desk"), form = $("readings"), queue = $("queue");
  const edition = {domestic:"国内版",overseas:"海外版",unsure:"版本待确认"};
  const stock = {in_stock:"有货",sold_out:"售罄",unknown:"库存未确认"};
  let state, personal, item, first, timer, draft = false;

  const unsaved = batch => batch?.dirty || batch?.gapsDirty;

  function status(message = "") {
    $("mode").textContent = state?.practice ? "虚构练习　/　单独导出" : "本机记录　/　关闭前请导出";
    $("demo").textContent = state?.practice ? "退出练习" : "用虚构样本练习";
    $("import").disabled = !!state?.practice;
    $("download").disabled = !state?.records.length;
    $("download").textContent = state?.practice ? "导出练习记录" : "导出 witnesses.ndjson";
    $("count").textContent = state ?
      (state.practice ? "练习 · " : "") + "待查 " + (state.items.length-state.latest.size) +
      " / " + state.items.length + "　已记录 " + state.records.length + " 组" : "";
    $("notice").textContent = [message,unsaved(state) ? "有记录未导出" : ""].filter(Boolean).join(" · ");
  }

  function clear() {
    clearInterval(timer);
    first = null;
    draft = false;
    form.reset();
    $("verify").disabled = false;
    $("timer").textContent = $("problem").textContent = "";
    $("step").textContent = "第 1 次读数";
    $("save").textContent = "记录第 1 次";
    $("save").disabled = false;
  }

  function visible() {
    return check.filter(state,$("platform").value,$("model").value,$("pending").checked);
  }

  function renderQueue() {
    const rows = visible();
    const buttons = rows.map(row => {
      const button = document.createElement("button"), detail = document.createElement("small");
      const w = state.latest.get(row.watch);
      const label = !w ? "待查" : Review.reason(w,row) ? "待核" : "待复核";
      detail.textContent = [row.shop,row.sku_id,row.region,label].join(" · ");
      button.append(Catalog.markets[row.platform]+" · "+row.model,detail);
      if (row === item) button.setAttribute("aria-current","true");
      button.onclick = () => {
        if (row !== item && leaveDraft()) select(row);
        $("heading").focus();
      };
      return button;
    });
    queue.replaceChildren(...buttons);
    if (!buttons.length) queue.textContent = "没有匹配的条目";
    const active = buttons[rows.indexOf(item)];
    if (active) queue.scrollTop = active.offsetTop;
  }

  function gapReasons() {
    const channel = $("gapScope").value === "channel";
    $("gapReason").replaceChildren(new Option("请选择",""));
    for (const [value,label] of Object.entries(channel ? check.common : check.reasons))
      $("gapReason").add(new Option(label,value));
    $("gapReason").value = "";
    $("gapSave").disabled = true;
    $("gapSave").textContent = channel ? "保存本平台同渠道缺口" : "保存商品缺口";
    $("gapNotice").textContent = "";
  }

  function resetGap() {
    $("gapScope").value = "item";
    gapReasons();
  }

  function renderGaps() {
    const gaps = state?.gaps || [];
    $("gapDownload").hidden = $("gapHistory").hidden = !gaps.length;
    $("gapCount").textContent = "本批缺口 · "+gaps.length+" 条 · 查看与撤销"+
      (state?.gapsDirty ? " · 未导出" : "");
    $("gapDownload").textContent = state?.practice ? "导出练习缺口" : "导出 gaps.ndjson";
    $("gapList").replaceChildren();
    if (!$("gapHistory").open) return;
    for (const gap of gaps.slice().reverse()) {
      const row = document.createElement("div"), label = document.createElement("span");
      row.className = "bar";
      label.textContent = [Catalog.markets[gap.platform],gap.channel,gap.watch ?? "全部商品",
        check.reasons[gap.reason],new Date(gap.observed_at).toLocaleString()].join(" · ");
      const undo = document.createElement("button");
      undo.textContent = "撤销";
      undo.setAttribute("aria-label","撤销 "+label.textContent);
      undo.onclick = () => {
        check.undoGap(state,gap);
        $("gapNotice").textContent = "";
        renderGaps();
        status("已撤销缺口，旧下载文件不变");
      };
      row.append(label,undo);
      $("gapList").append(row);
    }
  }

  $("gapHistory").ontoggle = renderGaps;
  $("gapScope").onchange = gapReasons;
  $("gapReason").onchange = () => {
    $("gapNotice").textContent = "";
    $("gapSave").disabled = !$("gapReason").value;
  };
  $("gapSave").onclick = () => {
    try {
      const gap = check.addGap(state,item,$("gapReason").value,$("gapScope").value,Date.now());
      const discard = !!first;
      if (discard) clear();
      resetGap();
      renderGaps();
      status();
      $("gapNotice").textContent = "已保存 · "+[Catalog.markets[gap.platform],gap.channel,
        gap.watch ?? "全部商品",check.reasons[gap.reason]].join(" · ")+
        (discard ? "。已中断之前的读数，请重新核对两次。" : "");
    } catch (error) { $("gapNotice").textContent = error.message; }
  };

  function select(row, again = false) {
    clear();
    item = row;
    renderQueue();
    $("item").hidden = !row;
    $("empty").hidden = !!row;
    $("gapPanel").open = false;
    if (!row) return;
    $("gapScope").replaceChildren(new Option("仅当前商品 · "+row.watch,"item"),
      new Option(Catalog.markets[row.platform]+" · "+row.channel+" 全部商品","channel"));
    resetGap();
    $("source").textContent = [state.practice ? "虚构练习" : "清单 "+row.watch,
      Catalog.markets[row.platform],row.channel,row.region,row.shop].join(" · ");
    $("heading").textContent = row.brand+"　"+row.model;
    $("variant").textContent = [edition[row.edition],row.variant,row.capacity+" × "+row.pack].join(" · ");
    $("number").value = row.item_id;
    $("sku").value = row.sku_id;
    $("expected").textContent = "清单原文　"+row.selection;
    const w = !again && state.latest.get(row.watch);
    form.hidden = !!w;
    $("result").hidden = !w;
    if (!w) return;
    const reason = Review.reason(w,row);
    $("reason").textContent = reason ? "待核 · "+reason : "两次读数一致 · 待独立复核";
    $("summary").textContent = w.samples.map((s,i) =>
      "第 "+(i+1)+" 次　"+(s.selection || "规格未确认")+" · "+stock[s.stock]+
      " · 顶部 "+Review.yuan(s.top_fen)+" · 按钮 "+Review.yuan(s.button_fen)).join("\n");
    $("next").disabled = !visible().some(r => !state.latest.has(r.watch));
  }

  function open(batch) {
    state = batch;
    $("gapHistory").open = false;
    renderGaps();
    clear();
    $("error").textContent = "";
    desk.hidden = !state;
    $("welcome").hidden = !!state;
    status();
    if (!state) return;
    $("pending").previous = $("pending").checked = false;
    for (const key of ["platform","model"]) {
      const values = new Set(state.items.map(row => row[key]));
      $(key).previous = "";
      $(key).replaceChildren(new Option("全部",""));
      for (const value of values) $(key).add(new Option(key === "platform" ? Catalog.markets[value] : value,value));
    }
    select(state.items[0]);
  }

  const leaveDraft = () => !draft || window.confirm("放弃当前未完成的读数？");
  for (const key of ["platform","model","pending"]) {
    const input = $(key), prop = key === "pending" ? "checked" : "value";
    input.onchange = () => {
      if (!leaveDraft()) { input[prop] = input.previous; return; }
      input.previous = input[prop];
      select(visible()[0]);
    };
  }
  $("number").onclick = $("sku").onclick = event => event.target.select();
  $("demo").onclick = () => {
    if (!leaveDraft()) return;
    if (state?.practice) {
      if (unsaved(state) && !window.confirm("退出后将丢弃未导出的练习读数和缺口，继续吗？")) return;
      open(personal);
    } else {
      personal = state;
      open(check.batch(Catalog.encode(Catalog.demo())));
    }
  };

  $("import").onclick = () => $("file").click();
  $("file").onchange = async () => {
    const file = $("file").files[0];
    $("file").value = "";
    if (!file || state?.practice) return;
    $("import").disabled = $("demo").disabled = true;
    try {
      if (file.size > Catalog.limit) throw new Error("清单超过 8 MiB");
      let text;
      try { text = new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()); }
      catch { throw new Error("无法读取，请检查文件和 UTF-8 编码"); }
      const incoming = check.batch(text);
      if (!leaveDraft()) return;
      if (incoming.practice) personal = state;
      else {
        if ((state?.records.length || state?.gaps.length) && !window.confirm("替换清单会移除本批读数和缺口，请先确认已导出。继续替换吗？")) return;
        personal = null;
      }
      open(incoming);
    } catch (error) {
      $("error").textContent = "未导入，原记录保留。"+error.message;
    } finally {
      $("import").disabled = !!state?.practice;
      $("demo").disabled = false;
    }
  };

  form.onsubmit = event => event.preventDefault();
  form.oninput = () => { draft = true; $("problem").textContent = ""; };
  $("clearReadings").onclick = () => { if (leaveDraft()) select(item,true); };
  $("again").onclick = () => select(item,true);
  $("next").onclick = () => {
    const rows = visible(), start = rows.indexOf(item)+1;
    select(rows.slice(start).concat(rows.slice(0,start)).find(r => !state.latest.has(r.watch)));
    $("heading").focus();
  };

  function countdown() {
    const remaining = 30000 - (Date.now()-Date.parse(first.at));
    $("timer").textContent = remaining < 0 ? "已超时，请重新填写" : "还剩 "+Math.ceil(remaining/1000)+" 秒";
    if (remaining < 0) {
      clearInterval(timer);
      $("save").disabled = true;
    }
  }

  $("save").onclick = () => {
    const now = Date.now();
    try {
      const reading = check.read(item,{shop:$("shop").checked,spec:$("spec").checked,
        selection:$("selection").value,stock:$("stock").value,top:$("top").value,button:$("button").value},now);
      $("problem").textContent = "";
      if (!first) {
        first = reading;
        draft = true;
        $("verify").disabled = true;
        for (const key of ["selection","stock","top","button"]) $(key).value = "";
        $("step").textContent = "第 2 次读数 · 请重新查看页面";
        $("save").textContent = "记录第 2 次并保存";
        countdown();
        timer = setInterval(countdown,200);
        $("selection").focus();
        return;
      }
      check.append(state,item,first,reading);
      status();
      select(item);
      $("result").focus();
    } catch (error) { $("problem").textContent = error.message; }
  };

  function download({name,text}) {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text],{type:"application/x-ndjson;charset=utf-8"}));
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href),30000);
  }
  $("gapDownload").onclick = async () => {
    const source = state;
    $("gapDownload").disabled = true;
    try {
      const reply = await check.gapOutput(source);
      if (source !== state) return;
      download(reply);
      state.gapsDirty = false;
      renderGaps();
      status("已请求下载缺口，请确认文件已保存");
    } catch (error) {
      if (source === state) status(error.message);
    } finally { $("gapDownload").disabled = false; }
  };
  $("download").onclick = () => {
    download(check.output(state));
    state.dirty = false;
    status("已请求下载，请确认文件已保存");
  };
  window.addEventListener("beforeunload",event => {
    if (draft || unsaved(state) || unsaved(personal)) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
})();
