// 切换顺序列表的探针：假 React（带按路径持久化的 hooks）+ 假后端，整页渲染后
// 按 data-testid 找元素，直接调它的 onClick / onChange / onDrag*，看发给 /settings 的请求。
import assert from "node:assert/strict";

let nameSeq = 0;
const React = {
  Fragment: "Fragment",
  createElement(type, props, ...children) {
    return { type, props: props || {}, children: children.flat(Infinity).filter((v) => v !== null && v !== undefined && v !== false) };
  },
  useState(initial) {
    const c = cur, i = c.i++;
    if (!(i in c.state)) c.state[i] = initial;
    return [c.state[i], (v) => {
      c.state[i] = typeof v === "function" ? v(c.state[i]) : v;
      c.dirty = true;
    }];
  },
  useEffect(fn, deps) {
    const c = cur, i = c.i++;
    const old = c.deps[i];
    if (deps && old && deps.length === old.length && deps.every((d, k) => d === old[k])) return;
    c.deps[i] = deps;
    c.effects.push(fn);
  },
  useCallback(fn) { return fn; },
  useRef(v) { const c = cur, i = c.i++; if (!(i in c.state)) c.state[i] = { current: v }; return c.state[i]; },
};
globalThis.window = { __kirocrew_modules: { react: React } };

// ---- 假后端 ----
const calls = [];
const ts = Math.floor(Date.parse("2026-12-01T11:00:00Z") / 1000);
const reading = (pct) => ({ used: pct * 10, limit: 1000, remaining: 1000 - pct * 10,
  percentage: pct, resets: "2026-12-15", plan: "KIRO POWER", overage_used: 0, seen_at: ts });
const ARN = (region, tag) => "arn:aws:codewhisperer:" + region + ":123456789012:profile/" + tag;
const slot = (name, region, pct, extra) => Object.assign({
  name, email: "test.user@example.com".replace("test.user", name),
  arn: ARN(region === "eu" ? "eu-central-1" : "us-east-1", name.toUpperCase()),
  level: pct >= 100 ? "full" : pct >= 95 ? "near" : "", overage: 0, current: false,
  reading: reading(pct),
}, extra || {});
// 五格：a b c d e（池子顺序）
const slots = [
  slot("a", "us", 10), slot("b", "us", 20), slot("c", "eu", 30),
  slot("d", "us", 40), slot("e", "eu", 50),
];
const keyOf = (s) => (s.email || "").toLowerCase() + "|" + s.arn;
const keys = slots.map(keyOf);
const names = slots.map((s) => s.name);

const baseSettings = {
  threshold: 95, language: "zh", ui_lang: "zh", order: [], skip: [], pick: "order",
  busy_override: false, update_check: false, feishu: { set: false },
};
let replies = {
  "/list": { accounts: slots.map((s) => Object.assign({}, s, { current: false })), current_email: "",
    current_region: "us", last_switch: null, switch_state: "ok" },
  "/running": { busy: false, sessions: [] },
  "/usage": { today: { credits: 1.5 } },
  "/credits": { available: true, used: 10, limit: 1000, percentage: 1, plan: "KIRO POWER" },
  "/crew-account": { available: true, signed_in: true },
  "/pool": { slots, enabled: true, threshold: 95, force_line: 98, status: "ok", detail: "",
    last_check: ts, pool_refreshed: ts, next: null, log: [] },
  "/settings": Object.assign({}, baseSettings),
  "/update": { current: "1.3.0" },
  "/regions": { regions: ["us-east-1", "eu-central-1"], current: "us-east-1" },
  "/diagnose": { items: [], total_seconds: 0 },
};
globalThis.fetch = (url, opt) => {
  const path = url.replace("/apps/shiftkey/api", "");
  const body = opt && opt.body ? JSON.parse(opt.body) : null;
  calls.push({ path, body, method: (opt && opt.method) || "GET" });
  return Promise.resolve({ json: () => Promise.resolve(replies[path] !== undefined ? replies[path] : { ok: true }) });
};
const setReply = (path, value) => { replies = Object.assign({}, replies, { [path]: value }); };
const setSettings = (patch) => { setReply("/settings", Object.assign({}, replies["/settings"], patch)); };
const setPool = (patch) => { setReply("/pool", Object.assign({}, replies["/pool"], patch)); };
const slotNamed = (name) => slots.find((s) => s.name === name);
const withCurrent = (name) => slots.map((s) => Object.assign({}, s, { current: s.name === name }));
const withNext = (name) => (name ? Object.assign({}, slotNamed(name)) : null);

const { Page } = await import(new URL("../ui/dist/page.mjs", import.meta.url));

// ---- 组件树展开器：按「路径:函数名」持久化每个组件实例的 hooks ----
const tick = () => new Promise((r) => setTimeout(r, 0));
let cur = null;
const effectQueue = [];
const contexts = new Map();
const componentName = (fn) => fn.__probeName || (fn.__probeName = "fn" + (++nameSeq));

function expand(node, path) {
  if (node === null || node === undefined || typeof node === "string" || typeof node === "number") return node;
  if (Array.isArray(node)) return node.map((n, i) => expand(n, path + "/" + i));
  if (typeof node.type === "function") {
    const key = path + ":" + componentName(node.type);
    let ctx = contexts.get(key);
    if (!ctx) { ctx = { state: {}, deps: {}, effects: [], dirty: false, i: 0 }; contexts.set(key, ctx); }
    ctx.i = 0;
    cur = ctx;
    let sub;
    try { sub = node.type(Object.assign({}, node.props, { children: node.children })); } finally { cur = null; }
    if (ctx.effects.length) { effectQueue.push(...ctx.effects); ctx.effects = []; }
    return expand(sub, path + "(" + componentName(node.type) + ")");
  }
  return Object.assign({}, node, { children: expand(node.children, path + "/c") });
}

function renderOnce() {
  effectQueue.length = 0;
  const tree = expand(React.createElement(Page), "");
  const fx = [...effectQueue];
  for (const fn of fx) fn();
  return tree;
}

async function settle(rounds) {
  let tree = null;
  for (let i = 0; i < (rounds || 6); i++) {
    tree = renderOnce();
    await tick(); await tick();
  }
  return tree;
}

function text(n, out) {
  out = out || [];
  if (n === null || n === undefined) return out;
  if (Array.isArray(n)) { n.forEach((x) => text(x, out)); return out; }
  if (typeof n === "string" || typeof n === "number") { out.push(String(n)); return out; }
  if (n.type === "style") return out;
  text(n.children, out);
  return out;
}
const textOf = (n) => text(n).join("");

function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) { node.forEach((n) => find(n, pred, out)); return out; }
  if (pred(node)) out.push(node);
  find(node.children, pred, out);
  return out;
}
const byTestId = (tree, id) => find(tree, (n) => n.props && n.props["data-testid"] === id)[0];
const allTestId = (tree, id) => find(tree, (n) => n.props && n.props["data-testid"] === id);
const cls = (n) => String((n && n.props && n.props.className) || "");

// 英文界面不许有汉字和中文标点
const CJK = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
function assertEnglish(tree, label) {
  const all = textOf(tree);
  const hit = all.match(CJK);
  assert.ok(!hit, label + " 里出现了 CJK 字符 "
    + (hit && hit[0].codePointAt(0).toString(16)) + "，上下文："
    + JSON.stringify(all.slice(Math.max(0, all.search(CJK) - 60), all.search(CJK) + 60)));
}

const posts = (path) => calls.filter((c) => c.method === "POST" && c.path === path);
const fakeEvent = () => {
  const log = { prevented: 0, data: {}, effectAllowed: "", dropEffect: "" };
  const ev = { preventDefault() { log.prevented += 1; },
    dataTransfer: {
      setData(kind, value) { log.data[kind] = value; },
      get effectAllowed() { return log.effectAllowed; },
      set effectAllowed(value) { log.effectAllowed = value; },
      get dropEffect() { return log.dropEffect; },
      set dropEffect(value) { log.dropEffect = value; },
    } };
  return { ev, log };
};
const rowCls = (tree, i) => cls(byTestId(tree, "order-row-" + i));
const postsWith = (field) => posts("/settings").filter((c) => c.body && field in c.body);
const lastOrder = () => { const l = postsWith("order"); return l[l.length - 1]; };

async function openMore(tree) {
  const toggle = byTestId(tree, "more-toggle");
  if (!toggle || toggle.props["aria-expanded"]) return tree;
  toggle.props.onClick();
  return settle();
}

async function openAuto(patch) {
  useSettings(patch);
  let tree = await settle();
  tree = await openMore(tree);
  byTestId(tree, "auto-toggle").props.onClick();
  tree = await settle();
  assert.ok(byTestId(tree, "auto-card"), "自动切换卡展开了");
  return tree;
}
function useSettings(patch) {
  setReply("/settings", Object.assign({}, baseSettings, patch || {}));
}
// 行名字（按列表从上到下）
const rowNames = (tree) => find(tree, (n) => cls(n) === "kf-order-name")
  .map((n) => String(n.children[0] || "").trim());

switch (process.argv[2]) {
  case "move-up": {
    const tree = await openAuto();
    assert.deepEqual(rowNames(tree), names, "默认按池子顺序 a b c d e");
    byTestId(tree, "order-up-2").props.onClick();
    await settle();
    const sent = lastOrder();
    assert.ok(sent, "发出了 order");
    assert.deepEqual(sent.body.order, [keys[0], keys[2], keys[1], keys[3], keys[4]], "c 挪到 b 前面");
    assert.deepEqual(sent.body.skip, [], "skip 照原样带上");
    break;
  }
  case "move-down": {
    const tree = await openAuto();
    byTestId(tree, "order-down-0").props.onClick();
    await settle();
    const sent = lastOrder();
    assert.ok(sent, "发出了 order");
    assert.deepEqual(sent.body.order, [keys[1], keys[0], keys[2], keys[3], keys[4]], "a 挪到 b 后面");
    break;
  }
  case "ends-disabled": {
    const tree = await openAuto();
    assert.equal(byTestId(tree, "order-up-0").props.disabled, true, "第一行不能上移");
    assert.equal(byTestId(tree, "order-down-4").props.disabled, true, "最后一行不能下移");
    assert.ok(!byTestId(tree, "order-up-1").props.disabled, "第二行能上移");
    assert.ok(!byTestId(tree, "order-down-3").props.disabled, "倒数第二行能下移");
    break;
  }
  case "skip-toggle": {
    let tree = await openAuto();
    byTestId(tree, "order-skip-1").props.onChange();
    await settle();
    let last = postsWith("skip").pop();
    assert.deepEqual(last.body.skip, [keys[1]], "b 进了 skip");
    setSettings({ skip: [keys[1]] });
    tree = await settle();
    assert.equal(byTestId(tree, "order-skip-1").props.checked, true, "勾上了 b");
    byTestId(tree, "order-skip-1").props.onChange();
    await settle();
    last = postsWith("skip").pop();
    assert.deepEqual(last.body.skip, [], "再点就去掉了 b");
    break;
  }
  case "reset": {
    setSettings({ order: [keys[2], keys[0]], skip: [keys[1]] });
    const tree = await openAuto();
    byTestId(tree, "order-reset").props.onClick();
    await settle();
    const last = posts("/settings").pop();
    assert.deepEqual(last.body, { order: [], skip: [] }, "恢复默认发的是空 order 和空 skip");
    break;
  }
  case "partial": {
    const tree = await openAuto({ order: [keys[2], keys[0]] });
    assert.deepEqual(rowNames(tree), ["c", "a", "b", "d", "e"], "order 里的排前面，其余按池子顺序");
    break;
  }
  case "empty": {
    setPool({ slots: [], next: null });
    const tree = await openAuto();
    assert.equal(byTestId(tree, "order-list"), undefined, "没有格就不画列表");
    assert.ok(textOf(tree).includes("还没有能用的格"), "显示 p056");
    break;
  }
  case "marks": {
    setPool({ slots: withCurrent("c"), next: withNext("d") });
    const tree = await openAuto();
    const rows = find(tree, (n) => cls(n).split(" ").includes("kf-order-row"));
    assert.equal(rows.length, 5, "五行都在");
    const has = (row, id) => find(row, (n) => n.props && n.props["data-testid"] === id).length;
    const curs = rows.map((r, i) => (cls(r).split(" ").includes("cur") ? i : -1)).filter((i) => i >= 0);
    assert.deepEqual(curs, [2], "只有 c 那一行带 cur");
    const nows = rows.map((r, i) => (has(r, "order-now") ? i : -1)).filter((i) => i >= 0);
    assert.deepEqual(nows, [2], "只有 c 那一行有「现在」");
    assert.equal(textOf(find(rows[2], (n) => n.props && n.props["data-testid"] === "order-now")[0]), "现在");
    const nexts = rows.map((r, i) => (has(r, "order-next") ? i : -1)).filter((i) => i >= 0);
    assert.deepEqual(nexts, [3], "只有 d 那一行有「下一个」");
    assert.equal(textOf(find(rows[3], (n) => n.props && n.props["data-testid"] === "order-next")[0]), "下一个");
    break;
  }
  case "marks-no-next": {
    setPool({ slots: withCurrent("c"), next: null });
    const tree = await openAuto();
    assert.equal(allTestId(tree, "order-next").length, 0, "没有 next 就不加标记");
    assert.equal(allTestId(tree, "order-now").length, 1, "「现在」还在");
    break;
  }
  case "marks-no-current": {
    setPool({ slots: withCurrent(""), next: withNext("d") });
    const tree = await openAuto();
    assert.equal(allTestId(tree, "order-now").length, 0, "当前格不在列表里就没有「现在」");
    const rows = find(tree, (n) => cls(n).split(" ").includes("kf-order-row"));
    assert.equal(rows.filter((r) => cls(r).split(" ").includes("cur")).length, 0, "也没有 cur");
    assert.equal(allTestId(tree, "order-next").length, 1, "「下一个」还在");
    break;
  }
  case "hint-order": {
    let tree = await openAuto({ pick: "order" });
    assert.ok(byTestId(tree, "order-ring-hint"), "pick 是 order 时有说明");
    assert.ok(textOf(byTestId(tree, "order-ring-hint")).includes("下面那一行"));
    const saved = replies["/settings"];
    delete saved.pick;
    setReply("/settings", Object.assign({}, saved));
    tree = await settle();
    assert.ok(byTestId(tree, "order-ring-hint"), "没存 pick 时也有说明");
    break;
  }
  case "hint-most": {
    const tree = await openAuto({ pick: "most" });
    assert.equal(byTestId(tree, "order-ring-hint"), undefined, "pick 是 most 时不显示说明");
    break;
  }
  case "english": {
    let tree = await openAuto({ language: "en", ui_lang: "en", pick: "order" });
    assertEnglish(tree, "自动切换卡片");
    setPool({ slots: withCurrent("c"), next: withNext("d") });
    tree = await settle();
    assertEnglish(tree, "自动切换卡片（带现在和下一个）");
    break;
  }
  case "drag-down": {
    let tree = await openAuto();
    byTestId(tree, "order-row-0").props.onDragStart(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-2").props.onDragOver(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-2").props.onDrop(fakeEvent().ev);
    await settle();
    const sent = postsWith("order");
    assert.equal(sent.length, 1, "只发一次");
    assert.deepEqual(sent[0].body.order, [keys[1], keys[2], keys[0], keys[3], keys[4]], "a 拖到 c 后面");
    assert.deepEqual(sent[0].body.skip, [], "skip 照原样带上");
    break;
  }
  case "drag-up": {
    let tree = await openAuto({ skip: [keys[3]] });
    byTestId(tree, "order-row-4").props.onDragStart(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-1").props.onDragOver(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-1").props.onDrop(fakeEvent().ev);
    await settle();
    const sent = postsWith("order");
    assert.equal(sent.length, 1, "只发一次");
    assert.deepEqual(sent[0].body.order, [keys[0], keys[4], keys[1], keys[2], keys[3]], "e 拖到 b 前面");
    assert.deepEqual(sent[0].body.skip, [keys[3]], "skip 照原样带上");
    break;
  }
  case "drag-self": {
    let tree = await openAuto();
    byTestId(tree, "order-row-1").props.onDragStart(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-1").props.onDragOver(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-1").props.onDrop(fakeEvent().ev);
    await settle();
    assert.equal(postsWith("order").length, 0, "松在自己那一行上什么都不发");
    break;
  }
  case "drag-end": {
    let tree = await openAuto();
    byTestId(tree, "order-row-0").props.onDragStart(fakeEvent().ev);
    tree = await settle();
    assert.ok(rowCls(tree, 0).includes("dragging"), "拖着的行变淡");
    byTestId(tree, "order-row-0").props.onDragEnd(fakeEvent().ev);
    tree = await settle();
    assert.equal(postsWith("order").length, 0, "没放下就什么都不发");
    assert.ok(!rowCls(tree, 0).includes("dragging"), "拖动的样子清掉了");
    break;
  }
  case "drag-events": {
    let tree = await openAuto();
    const start = fakeEvent();
    byTestId(tree, "order-row-0").props.onDragStart(start.ev);
    assert.equal(start.log.effectAllowed, "move", "effectAllowed 是 move");
    assert.equal(start.log.data["text/plain"], keys[0], "按 text/plain 记下了键");
    tree = await settle();
    const over = fakeEvent();
    byTestId(tree, "order-row-2").props.onDragOver(over.ev);
    assert.ok(over.log.prevented >= 1, "dragOver 调了 preventDefault");
    assert.equal(over.log.dropEffect, "move", "dropEffect 是 move");
    tree = await settle();
    assert.ok(rowCls(tree, 2).includes("drop-below"), "往下拖，线画在下边");
    assert.ok(rowCls(tree, 0).includes("dragging"), "拖着的行带 dragging");
    const lined = find(tree, (n) => cls(n).split(" ").includes("kf-order-row")
      && /drop-(above|below)/.test(cls(n)));
    assert.equal(lined.length, 1, "只有停的那一行画线");
    const up = fakeEvent();
    byTestId(tree, "order-row-4").props.onDragStart(up.ev);
    tree = await settle();
    byTestId(tree, "order-row-2").props.onDragOver(fakeEvent().ev);
    tree = await settle();
    assert.ok(rowCls(tree, 2).includes("drop-above"), "往上拖，线画在上边");
    const drop = fakeEvent();
    byTestId(tree, "order-row-2").props.onDrop(drop.ev);
    assert.ok(drop.log.prevented >= 1, "onDrop 调了 preventDefault");
    break;
  }
  case "drag-rerender": {
    let tree = await openAuto();
    byTestId(tree, "order-row-0").props.onDragStart(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-2").props.onDragOver(fakeEvent().ev);
    tree = await settle(10);   // 拖到一半列表重画
    assert.deepEqual(rowNames(tree), names, "还是那五行");
    byTestId(tree, "order-row-2").props.onDrop(fakeEvent().ev);
    await settle();
    const sent = postsWith("order");
    assert.equal(sent.length, 1, "只发一次");
    assert.deepEqual(sent[0].body.order, [keys[1], keys[2], keys[0], keys[3], keys[4]], "重画以后结果照样对");
    break;
  }
  case "english-drag": {
    let tree = await openAuto({ language: "en", ui_lang: "en" });
    byTestId(tree, "order-row-0").props.onDragStart(fakeEvent().ev);
    tree = await settle();
    byTestId(tree, "order-row-2").props.onDragOver(fakeEvent().ev);
    tree = await settle();
    assertEnglish(tree, "拖动中的自动切换卡片");
    break;
  }
  default:
    throw new Error("unknown case " + process.argv[2]);
}

console.log("order probe passed: " + process.argv[2]);
process.exit(0);
