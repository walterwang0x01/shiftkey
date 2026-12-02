// A1 修复验证：渲染 5 处改动的地方，断言中文和 1.1.0 原文一字不差。
// 带真 hooks 的假 React，假 fetch。不连真实页面或账号。
import assert from "node:assert/strict";

let cur = null;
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
globalThis.fetch = () => Promise.resolve({ json: () => Promise.resolve({ ok: true }) });

const dist = new URL("../ui/dist/", import.meta.url);
const { ReminderLines, PoolLine } = await import(new URL("cards.mjs", dist));
const { ExpandedDetails } = await import(new URL("table.mjs", dist));
const { ConfirmModal } = await import(new URL("modals.mjs", dist));
const { LoginModal } = await import(new URL("login.mjs", dist));
const { ZH } = await import(new URL("i18n-zh.mjs", dist));

const tick = () => new Promise((r) => setTimeout(r, 0));

async function mount(component, props) {
  const c = { state: {}, deps: {}, effects: [], dirty: false, i: 0, tree: null };
  const render = () => {
    do {
      c.dirty = false; c.i = 0; c.effects = [];
      cur = c;
      c.tree = component(props);
      cur = null;
      for (const fn of c.effects) fn();
    } while (c.dirty);
  };
  render();
  await tick(); await tick();
  render();
  return c;
}

function text(n) {
  if (n === null || n === undefined) return "";
  if (Array.isArray(n)) return n.map(text).join("");
  if (typeof n === "string" || typeof n === "number") return String(n);
  return text(n.children);
}

function findByTestId(node, id, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) { node.forEach((n) => findByTestId(n, id, out)); return out; }
  if (node.props && node.props["data-testid"] === id) out.push(node);
  findByTestId(node.children, id, out);
  return out;
}
function findByType(node, type, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) { node.forEach((n) => findByType(n, type, out)); return out; }
  if (node.type === type) out.push(node);
  findByType(node.children, type, out);
  return out;
}

const slot = (level) => ({ name: "test.user", arn: "arn:aws:codewhisperer:us-east-1:123456789012:profile/AAAA",
  level, overage: 0, reading: { used: 500, limit: 1000, remaining: 500, percentage: 50,
    resets: "2026-12-01", plan: "KIRO POWER", overage_used: 0, seen_at: 1764558000 } });

switch (process.argv[2]) {
  case "reminder": {
    // 有超额格时的提醒行：xc05 与 1.1.0 原文一字不差
    const line = ReminderLines({ accounts: [], slots: [slot("over")], poolView: { overage_total: 2.5 },
      running: { busy: false }, drift: null, auto: null, onRelogin() {}, onAttention() {} });
    const over = findByTestId(line, "overage-reminder")[0];
    assert.ok(over, "有超额提醒行");
    assert.equal(text(over), "超额 1 格 · 本月约 $2.50（估算）");
    break;
  }
  case "pool": {
    // 还没刷新时的池子那一行：xc28，不是另一处的「开始刷新」
    const line = PoolLine({ poolView: null, slots: [slot("")], today: null, poolBusy: false, onRefresh() {} });
    const all = text(line);
    assert.ok(all.includes("还没刷新"), "没刷新时说「还没刷新」");
    assert.ok(!all.includes("开始刷新"), "不借用工具行的「开始刷新」");
    // 边界：poolView 有但没刷新时间，同样说「还没刷新」
    const line2 = PoolLine({ poolView: { slots: [] }, slots: [slot("")], today: null, poolBusy: false, onRefresh() {} });
    assert.ok(text(line2).includes("还没刷新"));
    break;
  }
  case "login-title": {
    // 登录框标题：xl08「登录新账号」；工具行按钮的「＋ 登录新账号」是另一处（p034）
    const add = await mount(LoginModal, { regions: ["us-east-1"], region: "", mode: "add", name: "",
      onClose() {}, onChanged() {}, onToast() {} });
    const h3add = findByType(add.tree, "h3")[0];
    assert.ok(h3add, "有标题");
    assert.equal(text(h3add), "登录新账号");
    const relogin = await mount(LoginModal, { regions: ["us-east-1"], region: "us-east-1", mode: "relogin", name: "测试名",
      onClose() {}, onChanged() {}, onToast() {} });
    assert.equal(text(findByType(relogin.tree, "h3")[0]), "重新登录「测试名」");
    // 工具行按钮保持 p034 原文（中文全角＋是 1.1.0 原文）；英文里是半角加号
    assert.equal(ZH.p034, "＋ 登录新账号");
    const { EN } = await import(new URL("i18n-en.mjs", dist));
    assert.equal(EN.p034, "+ Log in a new account");
    break;
  }
  case "details": {
    // 展开的详情：xt07 带回百分比
    const details = ExpandedDetails({ account: { name: "test.user", email: "test.user@example.com", uin: "" },
      slots: [slot("")] });
    const us = findByTestId(details, "detail-us")[0];
    assert.ok(us, "有 us 区域详情");
    const divTexts = findByType(us, "div").map(text);
    assert.ok(divTexts.includes("已用 500 / 1,000（50%）"),
      "用量那行带百分比，实际：" + JSON.stringify(divTexts));
    break;
  }
  case "confirm": {
    // 删除备份的确认框：xp12 与 1.1.0 原文一字不差
    const modal = ConfirmModal({ title: "删除备份", text: "删除「备份名」这份备份？只删备份，不影响当前登录。",
      confirm: "删除", onClose() {}, onConfirm() {} });
    const p = findByType(modal, "p")[0];
    assert.ok(p, "有正文");
    assert.equal(text(p), "删除「备份名」这份备份？只删备份，不影响当前登录。");
    break;
  }
  default:
    throw new Error("unknown case " + process.argv[2]);
}

console.log("a1 probe passed: " + process.argv[2]);
process.exit(0);
