// 仅添加自有或明确获准的规范 HTTPS 来源。不得带路径、参数或通配符。
globalThis.counterApproved = [];

globalThis.counterAllows = origin => origin === "http://127.0.0.1:8877" ||
  (typeof origin === "string" && /^https:\/\/[a-z0-9.-]+(?::[0-9]+)?$/.test(origin) &&
   URL.canParse(origin) && new URL(origin).origin === origin &&
   Array.isArray(globalThis.counterApproved) && globalThis.counterApproved.includes(origin));
