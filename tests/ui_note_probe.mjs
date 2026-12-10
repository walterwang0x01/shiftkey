// 账号备注的探针：假 React（带按路径持久化的 hooks）+ 假后端，整页渲染后按
// data-testid 找元素，直接调 onClick / onChange，看小标、弹窗和发给 /note 的请求。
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
const account = (name, note) => ({
  name, note: note || "", email: name + ".user@example.com", region: "us-east-1",
  kiro_region: "us-east-1", kiro_label: "美国 us-east-1", profile: "KiroProfile-us-east-1",
  uin: "123456789012", current: name === "a", same_login: name === "a", can_relogin: true,
  duplicate_of: "", no_region: false, backup_locked: false, backup_state: "",
  login_expired: false,
});
const slot = (name, pct) => ({ name, email: name + ".user@example.com", arn: ARN(name),
  region: "us-east-1", current: name === "a", reading: reading(pct), full: false,
  level: "", overage: 0, prediction: null, overage_cost: 0, error: null });
const accounts = [account("a", "主力号"), account("b", "")];
const slots = [slot("a", 10), slot("b", 20)];

const baseSettings = {
  threshold: 95, language: "zh", ui_lang: "zh", order: [], skip: [], pick: "order",
  update_check: false, feishu: { set: false },
};
let replies = {
  "/list": { accounts, current_email: "a.user@example.com", current_region: "us-east-1",
    last_switch: null, switch_state: "ok" },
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
  if (path === "/note") {
    const note = String(body.note || "");
    replies["/list"] = Object.assign({}, replies["/list"], {
      accounts: accounts.map((a) => Object.assign({}, a, { note: a.name === body.name ? note : a.note })),
    });
    return Promise.resolve({ json: () => Promise.resolve({ ok: true, msg: "ok", note }) });
  }
  return Promise.resolve({ json: () => Promise.resolve(replies[path] !== undefined ? replies[path] : { ok: true }) });
};
const setNote = (name, note) => {
  replies["/list"] = Object.assign({}, replies["/list"], {
    accounts: replies["/list"].accounts.map((a) => Object.assign({}, a, { note: a.name === name ? note : a.note })),
  });
};
const useSettings = (patch) => { replies = Object.assign({}, replies, { "/settings": Object.assign({}, baseSettings, patch || {}) }); };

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
const byAccount = (tree, name) => find(tree, (n) => n.props && n.props["data-account"] === name)[0];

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
const fakeEvent = (value) => ({ target: { value }, key: "" });

async function openNote(name) {
  let tree = await settle();
  const row = byAccount(tree, name);
  assert.ok(row, "有这一行：" + name);
  find(row, (n) => n.props && n.props["data-testid"] === "account-menu")[0].props.onClick();
  tree = await settle();
  const item = byTestId(tree, "note-mi");
  assert.ok(item, "「···」菜单里有备注那一项");
  item.props.onClick();
  tree = await settle();
  assert.ok(byTestId(tree, "note-input"), "备注弹窗打开了");
  return tree;
}

switch (process.argv[2]) {
  case "badge": {
    const tree = await settle();
    const badges = allTestId(tree, "account-note");
    assert.equal(badges.length, 1, "只有写了备注的那一行有小标");
    assert.equal(textOf(badges[0]), "主力号");
    assert.equal(badges[0].props.className, "kf-badge");
    break;
  }
  case "open": {
    const tree = await openNote("b");
    assert.ok(byTestId(tree, "note-save"), "有保存按钮");
    assert.ok(byTestId(tree, "note-cancel"), "有取消按钮");
    assert.ok(!byTestId(tree, "note-clear"), "没有备注时不显示删掉备注");
    assert.equal(byTestId(tree, "note-input").props.maxLength, 30, "输入框最多 30 个字");
    break;
  }
  case "open-with-note": {
    const tree = await openNote("a");
    assert.equal(byTestId(tree, "note-input").props.value, "主力号", "输入框里是原来的备注");
    assert.ok(byTestId(tree, "note-clear"), "有备注时显示删掉备注");
    break;
  }
  case "save": {
    let tree = await openNote("b");
    byTestId(tree, "note-input").props.onChange(fakeEvent("新的备注"));
    const sent = posts("/note");
    assert.equal(sent.length, 0, "改字还没发请求");
    tree = await settle();
    byTestId(tree, "note-save").props.onClick();
    await settle();
    const one = posts("/note");
    assert.equal(one.length, 1, "点了保存发一次 /note");
    assert.deepEqual(one[0].body, { name: "b", note: "新的备注" });
    assert.ok(!byTestId(await settle(), "note-input"), "保存后弹窗关掉了");
    break;
  }
  case "clear": {
    let tree = await openNote("a");
    byTestId(tree, "note-clear").props.onClick();
    await settle();
    const one = posts("/note");
    assert.equal(one.length, 1);
    assert.deepEqual(one[0].body, { name: "a", note: "" });
    break;
  }
  case "english": {
    useSettings({ language: "en", ui_lang: "en" });
    setNote("a", "Main account");      // 备注是用户自己写的字，检查只看页面自己的文字
    const tree = await openNote("a");
    assertEnglish(tree, "开着备注弹窗的英文页面");
    break;
  }
  default:
    throw new Error("未知用例：" + process.argv[2]);
}

console.log("note probe passed: " + process.argv[2]);
process.exit(0);
