// Runs only in the extension's isolated world, in the top frame.
(() => {
  if (globalThis.startCounter) return;
  const labels = ["已选规格", "上方价", "提交前价", "库存状态"];
  let pending = null, session = null, expiry, removeNotice;

  function requireSafe(condition) {
    if (!condition) throw Error("停止定位");
  }

  function money(text) {
    const match = /^(?:(?:上方价|提交前价|含运费总价|总价|合计|立即购买)[:：]? *)?(?:(?:人民币|CNY|[¥￥]) *([0-9]+(?:\.[0-9]{1,2})?)(?: *元)?|([0-9]+(?:\.[0-9]{1,2})?) *元)$/.exec(text);
    requireSafe(match);
    const [whole, part = ""] = (match[1] ?? match[2]).split(".");
    const fen = Number(whole + part.padEnd(2, "0"));
    requireSafe(Number.isSafeInteger(fen) && fen > 0);
    return fen;
  }

  function parse(index, text) {
    requireSafe(text && text.length <= 160 && [...text].length <= 80 && !/[\p{C}\p{Zl}\p{Zp}]/u.test(text));
    if (index === 3) {
      requireSafe(/^(?:库存(?:状态)?[:：]? *)?(?:有货|现货|库存充足)$/.test(text));
      return "in_stock";
    }
    if (index !== 0) return money(text);
    const selected = /^已选(?:择|规格|中)?(?: *[:：] *| +)(.+)$/u.exec(text);
    requireSafe(selected && /^[\p{Script=Han}a-zA-Z0-9 +×.（）()、,，_\-/]+$/u.test(selected[1]));
    const value = selected[1].normalize("NFKC");
    requireSafe(!/未知|未选|待选|请选择|未确认|售罄|无货|缺货|预售|登录|验证|姓名|用户|昵称|收件|寄件|住址|账户|银行卡|二维码|验证码|身份证|收款|先生|女士|电话|手机号码?|地址|收货|联系人|账号|密码|口令|订单|身份|支付|快递|配送|邮箱|卡号|令牌|密钥|凭证|微信|省|市|街道|小区|单元|号楼|https?|www|email|phone|address|token|secret|passw|cookie|auth|bearer|session|api.?key|unknown|null|^n\/a$|[a-z0-9_-]{18}|[a-z]+\.[a-z]{2,}/i.test(value));
    requireSafe(/[a-zA-Z0-9\p{Script=Han}]/u.test(value) && !/\d{7}/.test(value.replace(/[^\d]/g, "")));
    return text;
  }

  function visible(el) {
    return el.checkVisibility({opacityProperty:true, visibilityProperty:true, contentVisibilityAuto:true}) &&
      [...el.getClientRects()].some(r => r.width && r.height && r.right > 0 && r.bottom > 0 &&
        r.top < innerHeight && r.left < innerWidth);
  }

  function safePage(host, focused) {
    requireSafe(window === top && counterAllows(location.origin) && document.visibilityState === "visible" &&
      !document.fullscreenElement && !document.pointerLockElement);
    requireSafe(!/(?:^|[./_-])(?:login|signin|passport|auth|captcha|challenge|verification|verify|checkout|payment|pay|cashier|cart|order|orders|account|profile|address)(?:[./_-]|$)/i.test(location.pathname));
    if (focused) requireSafe(document.hasFocus() && document.activeElement === host);
    const risk = 'input:not([type="search"]):not([type="button"]):not([type="submit"]),textarea,[contenteditable="true"],dialog,[role="dialog"],[role="alertdialog"],iframe,object,embed';
    for (const el of document.querySelectorAll(risk)) requireSafe(!visible(el));
    // Only inspect short, visible safety headings and action labels. Never read the document body.
    for (const el of document.querySelectorAll('h1,h2,h3,[role="heading"],[role="alert"],button,[role="button"],:is(h1,h2,h3,button,[role="alert"],[role="heading"],[role="button"]) *')) {
      if (el.childElementCount || !visible(el) || el.isContentEditable ||
          el.matches("input,textarea,select,option")) continue;
      const rect = el.getBoundingClientRect();
      if (rect.left < 0 || rect.top < 0 || rect.right > innerWidth || rect.bottom > innerHeight ||
          hit(host, rect.left + rect.width/2, rect.top + rect.height/2) !== el) continue;
      requireSafe(!/登录|注册|验证码|验证身份|安全验证|人机|滑块|扫码|密码|结算|提交订单|确认订单|立即支付|收银台|售罄|已售完|缺货|请验证|身份认证|确认收货|短信校验|人脸识别|访问受限|sign *in|log *in|captcha|verify|checkout/i.test(el.innerText));
    }
  }

  function hit(host, x, y) {
    return document.elementsFromPoint(x, y).find(el => el !== host);
  }

  function inspect(host, point, index) {
    const {x, y, el} = point;
    requireSafe(el?.isConnected && hit(host, x, y) === el && visible(el) &&
      !el.isContentEditable && !el.closest("input,select,textarea,form,h1,h2,h3,h4,h5,h6,[role=heading],del,s,strike,svg,canvas") &&
      el.childNodes.length === 1 && el.firstChild.nodeType === Node.TEXT_NODE);
    for (let parent = el; parent; parent = parent.parentElement) {
      const style = getComputedStyle(parent);
      requireSafe(style.opacity === "1" && style.filter === "none" && style.clipPath === "none" &&
        style.maskImage === "none" && style.transform === "none" && style.visibility === "visible" &&
        !style.textDecorationLine.includes("line-through") &&
        !parent.getAnimations().some(a => a.playState === "running" || a.pending));
    }
    const style = getComputedStyle(el);
    requireSafe(parseFloat(style.fontSize) >= 10 && style.textTransform === "none" &&
      /^rgb\(/.test(style.webkitTextFillColor || style.color) && el.scrollWidth <= el.clientWidth + 1 &&
      el.scrollHeight <= el.clientHeight + 1);
    for (const pseudo of ["::before","::after"]) {
      requireSafe(["none","normal",'""'].includes(getComputedStyle(el,pseudo).content));
    }
    const range = document.createRange();
    range.selectNodeContents(el);
    const boxes = [...range.getClientRects()];
    requireSafe(boxes.length && boxes.some(r => x >= r.left && x <= r.right && y >= r.top && y <= r.bottom));
    for (const r of boxes) {
      requireSafe(r.width >= 1 && r.height >= 8 && r.left >= 0 && r.top >= 0 &&
        r.right <= innerWidth && r.bottom <= innerHeight);
      for (let px = r.left + .5; px < r.right; px += 4) {
        for (const py of [r.top + 1, r.top + r.height/2, r.bottom - 1]) requireSafe(hit(host, px, py) === el);
      }
    }
    return parse(index, el.innerText.trim());
  }

  function begin(platform) {
    safePage(null, false);
    requireSafe(["jd","pdd","taobao","tmall","douyin"].includes(platform));
    const host = document.createElement("div");
    host.style.cssText = "all:initial!important;position:fixed!important;inset:0!important;display:block!important;z-index:2147483647!important;pointer-events:auto!important";
    const root = host.attachShadow({mode:"closed"});
    // A blank browsing context isolates pointer and keyboard events from the underlying document.
    const frame = document.createElement("iframe");
    frame.style.cssText = "position:absolute;inset:0;width:100%;height:100%;border:0;background:transparent";
    const card = document.createElement("div");
    card.style.cssText = "position:absolute;right:12px;top:12px;pointer-events:none;background:#007961;color:white;border-radius:12px;padding:12px 16px;font:600 14px/1.7 system-ui;white-space:pre-line;box-shadow:0 3px 20px #1A292730";
    root.append(frame,card);
    document.documentElement.append(host);
    const events = new AbortController();
    const points = [];
    let timeout, timer, observer, done = false;
    function finish(message) {
      if (done) return;
      done = true;
      events.abort();
      observer?.disconnect();
      clearTimeout(timeout);
      clearTimeout(timer);
      session = null;
      if (!message) return host.remove();
      card.textContent = message;
      if (!pending) card.style.background = "#97430d";
      removeNotice = () => { host.remove(); removeNotice = null; };
      const remove = removeNotice;
      setTimeout(() => { if (removeNotice === remove) remove(); }, 1800);
    }
    session = () => finish();
    const stop = () => finish("已停止 · 未保存\n请检查焦点、页面和文字后重试");
    observer = new MutationObserver(stop);
    const listen = (target, type, fn) => target.addEventListener(type, fn, {signal:events.signal});
    const prompt = () => { card.textContent = `柜台   ${points.length + 1} / 4   点击「${labels[points.length]}」文字\n仅在隔离层定位   ·   Esc 退出`; };
    prompt();
    timeout = setTimeout(stop, 90000);
    const pane = frame.contentDocument;
    pane.documentElement.style.cursor = "crosshair";
    listen(pane, "mousemove", e => {
      const r = card.getBoundingClientRect();
      if (e.clientX > r.left - 8 && e.clientY >= r.top - 8 && e.clientY <= r.bottom + 8) {
        card.style.top = r.top < 30 ? "auto" : "12px";
        card.style.bottom = r.top < 30 ? "12px" : "auto";
      }
    });
    listen(pane,"keydown",e => {
      e.preventDefault();
      if (e.key === "Escape") finish();
      else stop();
    });
    frame.contentWindow.focus();
    listen(window,"blur",() => { if (points.length) stop(); });
    listen(window,"resize",stop);
    listen(window,"scroll",stop);
    listen(document,"visibilitychange",stop);
    listen(window,"pagehide",() => finish());
    listen(pane,"contextmenu",e => { e.preventDefault(); stop(); });
    listen(pane,"wheel",e => { e.preventDefault(); stop(); });

    function read() {
      safePage(host, true);
      const values = points.map((point,i) => inspect(host, point, i));
      requireSafe(values.every((value,i) => value === points[i].value) && values[1] === values[2]);
      const [selection, top_fen, button_fen, stock] = values;
      return {at:new Date().toISOString(), selection, top_fen, button_fen, stock};
    }

    listen(pane,"click",e => {
      try {
        requireSafe(e.isTrusted && e.button === 0 && e.detail === 1 && points.length < 4);
        safePage(host,true);
        const {clientX:x,clientY:y} = e;
        const el = hit(host,x,y);
        requireSafe(!points.some(p => p.el === el));
        const point = {x,y,el};
        point.value = inspect(host,point,points.length);
        observer.observe(el, {characterData:true, childList:true, subtree:true});
        points.push(point);
        if (points.length < 4) return prompt();
        card.textContent = "正在复读   ·   请保持页面静止";
        const first = read();
        timer = setTimeout(() => {
          try {
            const second = read();
            const ms = Date.parse(second.at) - Date.parse(first.at);
            requireSafe(ms >= 800 && ms <= 30000);
            pending = {v:1, via:"visible", platform, evidence:"w-" + crypto.randomUUID(),
              observed_at:second.at, samples:[first,second]};
            finish("复读完成   ·   请重新打开扩展复核");
            expiry = setTimeout(() => { pending = null; }, 120000);
          } catch { stop(); }
        }, 1200);
      } catch { stop(); }
    });
    return true;
  }

  globalThis.startCounter = platform => {
    if (session || pending) return false;
    removeNotice?.();
    try { return begin(platform); }
    catch { session?.(); return false; }
  };
  globalThis.counterPicking = () => Boolean(session);
  globalThis.reviewCounter = () => pending;
  globalThis.cancelCounter = () => {
    session?.();
    removeNotice?.();
    clearTimeout(expiry);
    pending = null;
  };
  window.addEventListener("pagehide", globalThis.cancelCounter);
})();
