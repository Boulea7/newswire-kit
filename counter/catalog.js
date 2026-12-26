"use strict";

const Catalog = (() => {
  const markets = {jd:"京东", taobao:"淘宝", tmall:"天猫", pdd:"拼多多", douyin:"抖音商城"};
  const identity = ["platform","channel","region","item_id","sku_id"];
  const texts = ["variant","capacity","model","shop","brand","selection"];
  const labels = {
    watch:"清单编号", platform:"平台", channel:"渠道", region:"地区代码", item_id:"商品编号",
    sku_id:"SKU 编号", variant:"完整选项", pack:"包装件数", capacity:"单件容量",
    model:"型号", shop:"店铺", brand:"品牌", edition:"版本", selection:"已选规格原文"
  };
  const keys = Object.keys(labels);
  const limit = 8 * 1024 * 1024;

  function validate(rows) {
    const watches = new Map(), products = new Map();
    rows.forEach((row,index) => {
      function fail(field,reason) {
        const message = "第 " + (index+1) + " 条 · " + (labels[field] || "") + reason;
        throw Object.assign(new Error(message),{index,field});
      }
      if (!row || typeof row !== "object" || Array.isArray(row) ||
          Object.keys(row).length !== keys.length || !keys.every(k => Object.hasOwn(row,k)))
        fail(null,"字段缺失或含多余字段");
      for (const k of ["watch",...identity]) {
        if (typeof row[k] !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$/.test(row[k]))
          fail(k,"须为 1–80 位英文或数字，可含下划线和连字符，首位须为字母或数字");
      }
      if (!Object.hasOwn(markets,row.platform)) fail("platform","不在支持范围内");
      if (!["domestic","overseas","unsure"].includes(row.edition)) fail("edition","无效");
      if (!Number.isInteger(row.pack) || row.pack < 1 || row.pack > 999) fail("pack","须为 1–999 的整数");
      for (const k of texts) {
        const value = row[k];
        if (typeof value !== "string" || !value || value !== value.trim() || [...value].length > 80 ||
            /[@<>]|:\/\/|(?! )[\p{C}\p{Z}]/u.test(value))
          fail(k,"限 1–80 个可打印字符，不含首尾空格、@、尖括号或 ://");
      }
      const key = identity.map(k => row[k]).join("/");
      if (watches.has(row.watch)) fail("watch","与第 " + watches.get(row.watch) + " 条重复");
      if (products.has(key)) fail("sku_id","在同平台、渠道、地区和商品下与第 " + products.get(key) + " 条重复");
      watches.set(row.watch,index+1);
      products.set(key,index+1);
    });
  }

  function parse(source) {
    const rows = [], numbers = [];
    source.replace(/^\uFEFF/,"").split(/\r\n?|\n/).forEach((line,i) => {
      if (!line.trim()) return;
      const prefix = "文件第 " + (i+1) + " 行 · ";
      let row;
      try { row = JSON.parse(line); }
      catch { throw new Error(prefix + "需要完整的 JSON 对象"); }
      // Flat schema: count keys before JSON.parse's duplicate folding can hide
      // an extra field. The only unquoted value must be a decimal integer.
      const structure = line.replace(/"(?:[^"\\]|\\.)*"/g,"");
      if (structure.split(":").length-1 !== keys.length)
        throw new Error(prefix + "字段重复、缺失或含多余字段");
      if (/\d[.eE]/.test(structure)) throw new Error(prefix + "件数须为整数，不能用小数或科学计数法");
      rows.push(row);
      numbers.push(i+1);
    });
    if (!rows.length) throw new Error("文件中没有商品记录");
    try { validate(rows); }
    catch (e) { throw new Error("文件第 " + numbers[e.index] + " 行 · " + e.message); }
    return rows;
  }

  function encode(rows) {
    if (!rows.length) throw new Error("请先添加商品");
    validate(rows);
    const source = rows.map(row => JSON.stringify(row)+"\n").join("");
    if (new TextEncoder().encode(source).length > limit) throw new Error("清单超过 8 MiB，请分批处理");
    return source;
  }

  function blank() {
    const row = Object.fromEntries(keys.map(k => [k,""]));
    return {...row,edition:"unsure",pack:1};
  }

  function copy(row) {
    return {...row,watch:"",sku_id:"",variant:"",capacity:"",selection:"",pack:""};
  }

  function demo() {
    return ["jd","tmall","pdd"].map((platform,i) => ({
      watch:"demo-"+i,platform,channel:"web",region:"CN-31",item_id:"P"+i,sku_id:"S"+i,
      variant:"雾青 标准装",pack:1,capacity:"16GB",model:"星河 X（虚构）",
      shop:["云杉样例店","溪岸样例店","松石样例店"][i],brand:"星河",edition:"domestic",
      selection:"已选：雾青 16GB 标准装"
    }));
  }

  return {markets,keys,limit,validate,parse,encode,blank,copy,demo};
})();

if (typeof module !== "undefined") module.exports = Catalog;
else if (document.getElementById("editor")) startEditor();

function startEditor() {
  const $ = id => document.getElementById(id);
  const editor = $("editor"), queue = $("queue"), file = $("file");
  const field = key => editor.elements.namedItem(key);
  const empty = () => ({rows:[Catalog.blank()],index:0,dirty:false,pristine:true});
  let state = empty(), original = null, reading = false;

  function clearError() {
    $("error").textContent = "";
    for (const input of editor.querySelectorAll("[aria-invalid]")) {
      input.removeAttribute("aria-invalid");
      input.removeAttribute("aria-describedby");
    }
    field("watch").setAttribute("aria-describedby","rule");
    $("editor").before($("fieldError"));
    $("fieldError").textContent = "";
  }

  function describe(button,row,i) {
    const detail = document.createElement("small");
    detail.textContent = [Catalog.markets[row.platform],row.sku_id,row.region,row.watch].filter(Boolean).join(" · ") || "待填写";
    button.replaceChildren((i+1) + "　" + (row.model || "新商品"),detail);
  }

  function updateStatus(message) {
    $("count").textContent = (original ? "虚构练习 · " : "") + "共 " + state.rows.length + " 条";
    $("status").textContent = message || (state.dirty ? "有修改未导出" : "仅保留在当前页面");
    $("demo").textContent = original ? "返回我的清单" : "试用虚构样本";
    $("import").disabled = !!original || reading;
    $("demo").disabled = reading;
    $("remove").disabled = state.pristine;
    $("copy").disabled = state.pristine;
  }

  function render(message) {
    clearError();
    const {rows,index} = state;
    const buttons = rows.map((row,i) => {
      const button = document.createElement("button");
      describe(button,row,i);
      if (i === index) button.setAttribute("aria-current","true");
      button.onclick = () => {
        state.index = i;
        render();
        $("heading").focus();
      };
      return button;
    });
    queue.replaceChildren(...buttons);
    const active = buttons[index];
    queue.scrollTop = active.offsetTop - buttons[0].offsetTop;
    $("heading").textContent = "商品资料 · 第 " + (index+1) + " 条";
    for (const k of Catalog.keys) field(k).value = rows[index][k];
    updateStatus(message);
  }

  editor.onsubmit = event => event.preventDefault();
  editor.oninput = event => {
    const {name,value} = event.target;
    clearError();
    const row = state.rows[state.index];
    row[name] = name === "pack" && /^[1-9]\d{0,2}$/.test(value) ? Number(value) : value;
    state.dirty = true;
    state.pristine = false;
    describe(queue.children[state.index],row,state.index);
    updateStatus();
  };

  function append(row) {
    state.index = state.rows.push(row)-1;
    state.dirty = true;
    state.pristine = false;
    render();
    field("watch").focus();
  }

  $("add").onclick = () => {
    if (state.pristine) field("watch").focus();
    else append(Catalog.blank());
  };
  $("copy").onclick = () => append(Catalog.copy(state.rows[state.index]));
  $("remove").onclick = () => {
    const prompt = (state.dirty ? "清单有未导出的修改。" : "") +
      "确定删除第 " + (state.index+1) + " 条？此操作无法撤销。";
    if (!window.confirm(prompt)) return;
    state.rows.splice(state.index,1);
    state.index = Math.min(state.index,state.rows.length-1);
    state.dirty = true;
    if (!state.rows.length) state = empty();
    render();
    $("heading").focus();
  };
  $("demo").onclick = () => {
    if (original) {
      if (state.dirty && !window.confirm("放弃未导出的练习修改，返回原清单？")) return;
      state = original;
      original = null;
    } else {
      original = state;
      state = {rows:Catalog.demo(),index:0,dirty:false,pristine:false};
    }
    render(original ? "样本与原清单分开，可配合离线核价练习" : "");
  };

  $("import").onclick = () => file.click();
  file.onchange = async () => {
    const source = file.files[0];
    file.value = "";
    if (!source || reading || original) return;
    reading = true;
    clearError();
    updateStatus("正在读取本地清单…");
    try {
      if (source.size > Catalog.limit) throw new Error("文件超过 8 MiB");
      let text;
      try { text = new TextDecoder("utf-8",{fatal:true}).decode(await source.arrayBuffer()); }
      catch { throw new Error("无法读取文件，请确认文件可访问且使用 UTF-8"); }
      const incoming = Catalog.parse(text);
      const current = state.pristine ? [] : state.rows;
      const rows = current.concat(incoming);
      Catalog.encode(rows);
      state = {rows,index:current.length,dirty:!!current.length,pristine:false};
      render();
    } catch (e) {
      $("error").textContent = "未导入，原清单保留。" + e.message;
    } finally {
      reading = false;
      updateStatus();
    }
  };

  $("download").onclick = () => {
    clearError();
    try {
      const source = Catalog.encode(state.rows);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([source],{type:"application/x-ndjson;charset=utf-8"}));
      link.download = "watchlist.ndjson";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href),30000);
      state.dirty = false;
      updateStatus("已请求下载，请确认文件已保存");
    } catch (e) {
      if (e.field) {
        state.index = e.index;
        render();
        const input = field(e.field);
        input.setAttribute("aria-invalid","true");
        input.after($("fieldError"));
        $("fieldError").textContent = e.message;
        input.setAttribute("aria-describedby","fieldError");
        input.focus();
        return;
      }
      $("error").textContent = e.message;
      $("error").scrollIntoView({block:"nearest"});
    }
  };
  window.addEventListener("beforeunload",event => {
    if (state.dirty || original?.dirty) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
  render();
}
