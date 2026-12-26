const $ = id => document.getElementById(id);
let tabId, origin, url;

function show(id, note = "") {
  document.querySelectorAll("section").forEach((part, i) => {
    part.hidden = part.id !== id;
    document.querySelectorAll("nav b")[i].classList.toggle("on", !part.hidden);
  });
  $("notice").textContent = note;
}

function blocked() {
  show(null, "此页未获准或无法读取。只支持本机演示页和明确配置的 HTTPS 来源。");
}

async function run(args) {
  const [tab] = await chrome.tabs.query({active:true, currentWindow:true});
  if (!tab?.url || !/^https?:\/\//.test(tab.url)) throw Error();
  const site = new URL(tab.url).origin;
  if (!counterAllows(site) || (origin && (site !== origin || tab.id !== tabId))) throw Error();
  origin = site;
  tabId = tab.id;
  const [output] = await chrome.scripting.executeScript({target:{tabId}, ...args});
  return output.result;
}

function render(witness) {
  $("identity").textContent = $("market").querySelector(`option[value="${witness.platform}"]`).textContent
    + " · " + witness.evidence;
  for (const sample of witness.samples) {
    const row = document.createElement("p");
    row.textContent = [sample.at, sample.selection,
      `上方 ${sample.top_fen} 分 · 提交前 ${sample.button_fen} 分 · 有货`].join("\n");
    $("samples").append(row);
  }
  $("confirm").onchange = () => {
    const save = $("save");
    if (url) URL.revokeObjectURL(url);
    save.removeAttribute("href");
    save.setAttribute("aria-disabled", String(!$("confirm").checked));
    if ($("confirm").checked) {
      url = URL.createObjectURL(new Blob([JSON.stringify(witness) + "\n"], {type:"application/x-ndjson"}));
      save.href = url;
      save.download = witness.evidence + ".ndjson";
    }
  };
  show("review");
}

async function clear() {
  try {
    await run({func:() => globalThis.cancelCounter?.()});
    window.close();
  } catch { blocked(); }
}

$("permit").onchange = $("market").onchange = () => {
  $("next").disabled = !$("permit").checked || !$("market").value;
};
$("next").onclick = () => show("prepare");
$("allow").onchange = () => { $("begin").disabled = !$("allow").checked; };
$("begin").onclick = async () => {
  $("begin").disabled = true;
  try {
    await run({files:["approved.js", "picker.js"]});
    const started = await run({func:(site, platform) =>
      location.origin === site && globalThis.startCounter(platform), args:[origin, $("market").value]});
    if (!started) return show(null, "已停止。请检查页面是否含登录、验证、支付、弹窗或其他不安全内容。");
    window.close();
  } catch { blocked(); }
};
$("stop").onclick = $("discard").onclick = clear;
$("save").onclick = () => {
  if ($("confirm").checked) setTimeout(clear, 100);
};

run({func:() => ({data:globalThis.reviewCounter?.(), picking:globalThis.counterPicking?.()})})
  .then(({data,picking}) => {
    $("source").textContent = origin;
    if (data) render(data);
    else show(picking ? "collect" : "grant");
  }).catch(blocked);
