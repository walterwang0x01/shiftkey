// 「用到 100%」的探针：假 React（带按路径持久化的 hooks）+ 假后端，整页渲染后按
// data-testid 找元素，直接调 onClick / onChange，看勾选、说明和发给 /settings 的请求。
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
const ARN = (name) => "arn:aws:codewhisperer:us-east-1:123456789012:profile/" + name.toUpperCase();
const slot = (name, pct) => ({ name, email: name + "@example.com", arn: ARN(name),
  region: "us-east-1", region_label: "美国 us-east-1", current: name === "a",
  reading: reading(pct), full: false, level: "", overage: 0, prediction: null,
  overage_cost: 0, error: null, line: 95 });
const slots = [slot("a", 97), slot("b", 20)];
const account = (s) => ({ name: s.name, note: "", email: s.email, region: "us-east-1",
  kiro_region: "us-east-1", kiro_label: "美国 us-east-1", profile: "KiroProfile-us-east-1",
  uin: "123456789012", current: s.current, same_login: s.current, can_relogin: true,
  duplicate_of: "", no_region: false, backup_locked: false, backup_state: "", login_expired: false });
const keyOf = (s) => s.email.toLowerCase() + "|" + s.arn;

const baseSettings = {
  threshold: 95, language: "zh", ui_lang: "zh", order: [], skip: [], full_use: [],
  pick: "order", update_check: false, feishu: { set: false },
};
const basePool = { slots, enabled: true, threshold: 95, force_line: 98, status: "ok", detail: "",
  last_check: ts, pool_refreshed: ts, next: null, log: [] };
let replies = {
  "/list": { accounts: slots.map(account), current_email: "a@example.com",
    current_region: "us-east-1", last_switch: null, switch_state: "ok" },
  "/running": { busy: false, sessions: [] },
  "/usage": { today: { credits: 1.5 } },
  "/credits": { available: true, used: 970, limit: 1000, percentage: 97, plan: "KIRO POWER" },
  "/crew-account": { available: true, signed_in: true },
  "/pool": Object.assign({}, basePool),
  "/settings": Object.assign({}, baseSettings),
  "/update": { current: "1.3.0" },
  "/regions": { regions: ["us-east-1"], current: "us-east-1" },
  "/diagnose": { items: [], total_seconds: 0 },
};
globalThis.fetch = (url, opt) => {
  const path = url.replace("/apps/shiftkey/api", "");
  const body = opt && opt.body ? JSON.parse(opt.body) : null;
  calls.push({ path, body, method: (opt && opt.method) || "GET" });
  return Promise.resolve({ json: () => Promise.resolve(replies[path] !== undefined ? replies[path] : { ok: true }) });
};
const setReply = (path, value) => { replies = Object.assign({}, replies, { [path]: value }); };
const setSettings = (patch) => setReply("/settings", Object.assign({}, replies["/settings"], patch));
const setPool = (patch) => setReply("/pool", Object.assign({}, replies["/pool"], patch));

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
const postsWith = (field) => posts("/settings").filter((c) => c.body && field in c.body);

async function openMore(tree) {
  const toggle = byTestId(tree, "more-toggle");
  if (!toggle || toggle.props["aria-expanded"]) return tree;
  toggle.props.onClick();
  return settle();
}

async function openAuto() {
  let tree = await settle();
  tree = await openMore(tree);
  byTestId(tree, "auto-toggle").props.onClick();
  tree = await settle();
  assert.ok(byTestId(tree, "auto-card"), "自动切换卡展开了");
  return tree;
}

switch (process.argv[2]) {
  case "full-rows": {
    const tree = await openAuto();
    const boxes = allTestId(tree, "order-full-0");
    assert.equal(boxes.length, 1, "每一行有「用到 100%」");
    assert.ok(byTestId(tree, "order-full-1"), "第二行也有");
    assert.ok(byTestId(tree, "order-full-hint"), "列表下面有说明");
    assert.equal(textOf(byTestId(tree, "order-full-hint")).length > 0, true);
    break;
  }
  case "full-toggle": {
    let tree = await openAuto();
    byTestId(tree, "order-full-0").props.onChange();
    await settle();
    let sent = postsWith("full_use");
    assert.equal(sent.length, 1, "勾一下发一次 full_use");
    assert.deepEqual(sent[0].body.full_use, [keyOf(slots[0])]);
    assert.ok(!("order" in sent[0].body), "只带 full_use");
    setSettings({ full_use: sent[0].body.full_use });
    tree = await settle();      // 卡片本来就开着，不用再点一次
    assert.equal(byTestId(tree, "order-full-0").props.checked, true, "勾着的行是选中状态");
    assert.equal(byTestId(tree, "order-full-1").props.checked, false);
    byTestId(tree, "order-full-0").props.onChange();
    await settle();
    sent = postsWith("full_use");
    assert.deepEqual(sent[sent.length - 1].body.full_use, [], "再点一下取消");
    break;
  }
  case "checked-from-settings": {
    setSettings({ full_use: [keyOf(slots[1])] });
    const tree = await openAuto();
    assert.equal(byTestId(tree, "order-full-1").props.checked, true);
    assert.equal(byTestId(tree, "order-full-0").props.checked, false);
    break;
  }
  case "old-data": {
    const settings = Object.assign({}, baseSettings);
    delete settings.full_use;                 // 旧数据里没有这一项
    setReply("/settings", settings);
    const tree = await openAuto();
    assert.equal(byTestId(tree, "order-full-0").props.checked, false, "没有 full_use 也不报错");
    break;
  }
  case "english": {
    setSettings({ language: "en", ui_lang: "en" });
    const tree = await openAuto();
    assertEnglish(tree, "英文的自动切换卡片");
    break;
  }
  case "status-full-use": {
    setPool({ status: "full_use", detail: "这一格勾了「用到 100%」，现在是 97%" });
    const tree = await openAuto();
    const pill = find(tree, (n) => cls(n).startsWith("kf-pill warn"))[0];
    assert.ok(pill, "状态 pill 是 warn");
    assert.ok(!byTestId(tree, "auto-reminder"), "full_use 不弹提醒");
    assert.ok(!byTestId(tree, "reminders") || !textOf(byTestId(tree, "reminders")).includes("100%"),
      "提醒区里没有 full_use 那句");
    break;
  }
  case "next-switch-at": {
    setPool({ next: Object.assign({}, slots[1], { switch_at: 100 }) });
    let tree = await settle();
    assert.ok(textOf(byTestId(tree, "next-card")).includes("100%"), "当前格勾了，写 100%");
    setPool({ next: Object.assign({}, slots[1], { switch_at: 95 }) });
    tree = await settle();
    assert.ok(textOf(byTestId(tree, "next-card")).includes("95%"), "当前格没勾，写切换线");
    break;
  }
  default:
    throw new Error("未知用例：" + process.argv[2]);
}

console.log("full use probe passed: " + process.argv[2]);
process.exit(0);
