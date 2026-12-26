import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {runInNewContext} from "node:vm";
import catalog from "../catalog.js";
import review from "../review/core.js";

const read = path => readFileSync(new URL(path,import.meta.url),"utf8");
const example = read("../../examples/watchlist.ndjson");
const sample = catalog.demo()[0];
const check = patch => catalog.validate([{...sample,...patch}]);

test("example and built-in practice lists round trip into review", () => {
  const items = catalog.parse("\uFEFF"+example.replaceAll("\n","\r\n"));
  assert.equal(items.length,7);
  assert.equal(catalog.encode(items),example);
  const [list,batch] = review.demo();
  assert.deepEqual(catalog.demo(),catalog.parse(list));
  assert.deepEqual(review.load(catalog.encode(catalog.demo()),batch,"").items,catalog.demo());
});

test("exact fields, text length in code points, identifiers and enums", () => {
  for (const k of catalog.keys) {
    const row = {...sample};
    delete row[k];
    assert.throws(() => catalog.validate([row]));
    for (const bad of ["",null,{},[],true,0]) assert.throws(() => check({[k]:bad}));
  }
  assert.throws(() => check({other:"x"}));
  for (const edition of ["domestic","overseas","unsure"]) check({edition});
  for (const platform of ["jd","tmall","taobao","douyin","pdd"]) check({platform});
  for (const platform of ["unknown","constructor","toString"]) assert.throws(() => check({platform}));
  assert.throws(() => check({edition:"unknown"}));
  check({model:"🍐".repeat(80),channel:"store_2026",watch:"a"+"-".repeat(79),sku_id:"0001"});
  for (const model of ["🍐".repeat(81)," X","X ","x@y","<x","x>","a://b","x\t","a\u00a0b","a\u200bb","\ud800"])
    assert.throws(() => check({model}));
  for (const watch of ["-1","_1","1 ","1\n","中文","x".repeat(81)]) assert.throws(() => check({watch}));
  for (const pack of [1,999]) check({pack});
  for (const pack of [-1,1000,1.1,"1"]) assert.throws(() => check({pack}));
});

test("strict NDJSON rejects ambiguous and malformed files without echoing values", () => {
  const line = JSON.stringify({...sample,selection:'已选：a:b "c" \\ d'});
  assert.equal(catalog.parse(line).length,1);
  for (const invalid of ["", "[]", "null", "{}",line.replace('"pack":1','"pack":1.0'),
    line.replace('"pack":1','"pack":1e0'),line.replace("{",'{"watch":"bad",'),line+"\n"+line])
    assert.throws(() => catalog.parse(invalid));
  assert.throws(() => catalog.parse(line+"\n\nprivate"), e => e.message.includes("第 3 行") && !e.message.includes("private"));
});

test("both uniqueness constraints and copy behavior", () => {
  const another = {...sample,watch:"another"};
  assert.throws(() => catalog.validate([sample,another]),/SKU/);
  assert.throws(() => catalog.validate([sample,{...sample,sku_id:"0002"}]),/清单编号/);
  for (const [k,v] of Object.entries({channel:"app",platform:"tmall",region:"CN-32",item_id:"P1",sku_id:"0002"}))
    catalog.validate([sample,{...another,[k]:v}]);
  const copy = catalog.copy(sample);
  for (const k of ["watch","sku_id","variant","capacity","selection","pack"]) assert.equal(copy[k],"");
  assert.equal(copy.item_id,sample.item_id);
  assert.equal(sample.sku_id,"S0");
});

function editor() {
  const elements = new Map();
  const create = () => ({
    children:[],offsetTop:0,focus(){this.focused = true;},before(){},after(){},setAttribute(){},removeAttribute(){},querySelectorAll(){return [];},
    replaceChildren(...items){this.children = items;}
  });
  const get = key => {
    if (!elements.has(key)) elements.set(key,create());
    return elements.get(key);
  };
  get("editor").elements = {namedItem:get};
  const window = {confirm:()=>false,addEventListener(name,fn){this[name] = fn;}};
  const document = {getElementById:get,createElement:create};
  runInNewContext(read("../catalog.js"),{window,document,TextEncoder,TextDecoder});
  const edit = (name,value) => {
    get(name).value = value;
    get("editor").oninput({target:{name,value}});
  };
  const load = async text => {
    const bytes = new TextEncoder().encode(text);
    get("file").files = [{size:bytes.length,arrayBuffer:async () => bytes.buffer}];
    await get("file").onchange();
  };
  return {get,window,edit,load};
}

test("cancel deletion and practice switch preserve in-memory drafts", () => {
  const {get,window,edit} = editor();
  edit("watch","001");
  get("copy").onclick();
  assert.equal(get("queue").children.length,2);
  get("remove").onclick();
  assert.equal(get("queue").children.length,2);
  window.confirm = () => true;
  get("remove").onclick();
  assert.equal(get("watch").value,"001");
  get("demo").onclick();
  assert.equal(get("watch").value,"demo-0");
  let warned = false;
  window.beforeunload({preventDefault(){warned = true;}});
  assert.ok(warned);
  edit("watch","training");
  window.confirm = () => false;
  get("demo").onclick();
  assert.equal(get("watch").value,"training");
  window.confirm = () => true;
  get("demo").onclick();
  assert.equal(get("watch").value,"001");
});

test("import appends atomically, leaving original unchanged on errors", async () => {
  const {get,load} = editor();
  await load(example);
  assert.equal(get("queue").children.length,7);
  const extra = {...sample,watch:"another"};
  await load(JSON.stringify(extra)+"\n{}");
  assert.equal(get("queue").children.length,7);
  await load(example);
  assert.match(get("error").textContent,/重复/);
  assert.equal(get("queue").children.length,7);
  await load(JSON.stringify(extra));
  assert.equal(get("queue").children.length,8);
  assert.equal(get("watch").value,"another");
});

test("page contains only local dependencies and disables connections", () => {
  const html = read("../index.html");
  assert.match(html,/connect-src 'none'/);
  assert.match(html,/form-action 'none'/);
  assert.doesNotMatch(html,/<(?:link|script)[^>]*https?:/);
  assert.doesNotMatch(read("../catalog.js"),/fetch\(|XMLHttpRequest|WebSocket|localStorage|sessionStorage|document\.cookie/);
  for (const key of catalog.keys) assert.ok(html.includes('name="'+key+'"'));
});

test("export locates the first invalid field across drafts", () => {
  const {get,edit} = editor();
  edit("watch","001");
  get("add").onclick();
  edit("watch","002");
  get("download").onclick();
  assert.equal(get("watch").value,"001");
  assert.equal(get("platform").focused,true);
  assert.match(get("fieldError").textContent,/第 1 条.*平台/);
});
