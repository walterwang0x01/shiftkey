// 手动切换碰上 Kiro Crew 在忙：先弹确认框，点「仍要切换」才带 force 再发一次。
// 假 React（按路径持久化 hooks）+ 假后端，不连接真实页面、账号或网关。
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

const calls = [];
const ts = Math.floor(Date.parse("2026-12-01T11:00:00Z") / 1000);
const reading = (pct) => ({ used: pct * 10, limit: 1000, remaining: 1000 - pct * 10,
  percentage: pct, resets: "2026-12-15", plan: "KIRO POWER", overage_used: 0, seen_at: ts });
const slot = (name, region, pct, extra) => Object.assign({
  name, email: name + "@example.com",
  arn: "arn:aws:codewhisperer:" + (region === "eu" ? "eu-central-1" : "us-east-1") + ":123456789012:profile/AAAA",
  level: pct >= 100 ? "full" : pct >= 95 ? "near" : "", overage: 0, current: false,
  reading: reading(pct),
}, extra || {});

let replies = {
  "/list": { accounts: [slot("a1", "us", 10, { current: true }), slot("a2", "eu", 50)],
    current_email: "a1@example.com", current_region: "us",
    last_switch: { name: "a1" }, switch_state: "ok" },
  "/running": { busy: false, kind: "", reason: "", running: 0, chats: 1, sessions: [] },
  "/usage": { today: { credits: 1.5 } },
  "/credits": { available: true, used: 10, limit: 1000, percentage: 1, plan: "KIRO POWER" },
  "/crew-account": { available: true, signed_in: true, email: "a1@example.com", matches_cli: true,
    matches_target: true, used: 5, limit: 1000, percentage: 0.5, region_label: "us-east-1" },
  "/pool": { slots: [slot("a1", "us", 10, { current: true }), slot("a2", "eu", 50)],
    enabled: false, threshold: 95, force_line: 98, status: "ok", detail: "",
    pool_refreshed: ts, next: slot("a2", "eu", 50), log: [] },
  "/settings": { threshold: 95, language: "zh", ui_lang: "zh", order: [], skip: [],
    update_check: false, feishu: { set: false } },
  "/update": { current: "1.2.2" },
  "/regions": { regions: ["us-east-1", "eu-central-1"], current: "us-east-1" },
};
globalThis.fetch = (url, opt) => {
  const path = url.replace("/apps/shiftkey/api", "");
  const body = opt && opt.body ? JSON.parse(opt.body) : null;
  calls.push({ path, body, method: (opt && opt.method) || "GET" });
  return Promise.resolve({ json: () => Promise.resolve(replies[path] !== undefined ? replies[path] : { ok: true }) });
};
const setReply = (path, value) => { replies = Object.assign({}, replies, { [path]: value }); };

const { Page } = await import(new URL("../ui/dist/page.mjs", import.meta.url));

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
const maskOf = (tree) => find(tree, (n) => n.type === "div"
  && String(n.props.className || "").includes("kf-mask")).pop();

const CJK = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
function assertEnglish(tree, label) {
  const all = textOf(tree);
  const hit = all.match(CJK);
  assert.ok(!hit, label + " 里出现了 CJK 字符：" + JSON.stringify(all.slice(Math.max(0, all.search(CJK) - 60), all.search(CJK) + 60)));
}

const english = (zh, en, extra) => Object.assign({}, replies["/settings"],
  { language: en ? "en" : "zh", ui_lang: en ? "en" : "zh" }, extra || {});

function busyRunning(en) {
  setReply("/running", { busy: true, kind: "running", running: 2, chats: 2, sessions: [],
    reason: en ? "2 tasks are running" : "2 个任务在运行" });
  setReply("/use-slot", { ok: false, busy: true, kind: "running", running: 2, more: 2,
    reason: en ? "2 tasks are running" : "2 个任务在运行",
    sessions: [{ key: "k1", title: en ? "Weekly report" : "写周报" },
      { key: "k2", title: en ? "Running tests" : "跑测试" }] });
}

async function clickSwitch(tree) {
  const cell = find(tree, (n) => n.type === "button" && n.props && n.props["data-slot"] === "a2-eu")[0];
  assert.ok(cell, "账号表格里有 a2 欧洲的切换按钮");
  cell.props.onClick();
  tree = await settle();
  const mask = maskOf(tree);
  assert.ok(mask, "先弹普通的切换确认框");
  const go = find(mask, (n) => n.type === "button" && textOf(n).trim() === (replies["/settings"].language === "en" ? "Switch" : "切换"))[0];
  assert.ok(go, "确认框里有切换按钮");
  go.props.onClick();
  return settle();
}

const posts = (path) => calls.filter((c) => c.method === "POST" && c.path === path);

switch (process.argv[2]) {
  case "confirm": {
    busyRunning(false);
    let tree = await settle();
    tree = await clickSwitch(tree);
    const force = byTestId(tree, "crew-confirm-force");
    const cancel = byTestId(tree, "crew-confirm-cancel");
    assert.ok(force && cancel, "弹出「仍要切换 / 取消」确认框");
    const body = textOf(tree);
    assert.ok(body.includes("写周报") && body.includes("跑测试"), "标题都列出来了：" + body);
    assert.ok(body.includes("还有 2 个。"), "没列出来的只给个数");
    assert.ok(body.includes("Kiro Crew 里有任务在运行"), "标题是那一句");
    // 带 force 重发这一次就切成功了（再回 409 的话确认框会又弹出来）
    setReply("/use-slot", { ok: true, msg: "ok", notice: "switched" });
    force.props.onClick();
    tree = await settle();
    assert.ok(!byTestId(tree, "crew-confirm-force"), "点过以后确认框关掉");
    const sent = posts("/use-slot");
    assert.equal(sent.length, 2, "确认后重发了一次：" + JSON.stringify(sent));
    assert.equal(sent[sent.length - 1].body.force, true, "重发的请求带 force: true");
    break;
  }
  case "cancel": {
    busyRunning(false);
    let tree = await settle();
    tree = await clickSwitch(tree);
    byTestId(tree, "crew-confirm-cancel").props.onClick();
    tree = await settle();
    assert.ok(!byTestId(tree, "crew-confirm-force"), "取消后确认框关掉");
    assert.equal(posts("/use-slot").length, 1, "取消不再发请求");
    assert.ok(!textOf(tree).includes("写周报"), "关掉以后标题不再显示");
    break;
  }
  case "enabled": {
    busyRunning(false);
    let tree = await settle();
    const cell = find(tree, (n) => n.type === "button" && n.props && n.props["data-slot"] === "a2-eu")[0];
    assert.ok(cell && !cell.props.disabled, "Crew 在忙时切换按钮不是灰的");
    assert.ok(byTestId(tree, "next-switch"), "下一个那张卡还在");
    assert.ok(!byTestId(tree, "next-switch").props.disabled, "「切过去」也不是灰的");
    break;
  }
  case "en": {
    setReply("/settings", english(false, true));
    busyRunning(true);
    let tree = await settle();
    tree = await clickSwitch(tree);
    assert.ok(byTestId(tree, "crew-confirm-force"), "确认框开着");
    assertEnglish(tree, "英文界面的 Crew 确认框");
    break;
  }
  default:
    throw new Error("unknown case " + process.argv[2]);
}

console.log("crew probe passed: " + process.argv[2]);
process.exit(0);