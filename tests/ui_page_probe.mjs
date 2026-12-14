// 整页英文检查：假 React（带按路径持久化的 hooks）+ 假后端，把整棵组件树展开后
// 收集可见文字，断言英文界面没有汉字和中文标点。CSS 里的中文注释不算页面文字。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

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
const slot = (name, region, pct, extra) => Object.assign({
  name, email: name + "@example.com",
  arn: "arn:aws:codewhisperer:" + (region === "eu" ? "eu-central-1" : "us-east-1") + ":123456789012:profile/AAAA",
  level: pct >= 100 ? "full" : pct >= 95 ? "near" : "", overage: 0, current: false,
  reading: reading(pct),
}, extra || {});
let replies = {
  "/list": { accounts: [slot("a1", "us", 10, { current: true }), slot("a2", "eu", 50)],
    current_email: "a1@example.com", current_region: "us", last_switch: { name: "a1" }, switch_state: "ok" },
  "/running": { busy: false, sessions: [] },
  "/usage": { today: { credits: 1.5 } },
  "/credits": { available: true, used: 10, limit: 1000, percentage: 1, plan: "KIRO POWER" },
  "/crew-account": { available: true, signed_in: true, email: "a1@example.com", matches_cli: true,
    matches_target: true, used: 5, limit: 1000, percentage: 0.5, region_label: "us-east-1" },
  "/pool": { slots: [slot("a1", "us", 10, { current: true }), slot("a2", "eu", 50)],
    enabled: true, threshold: 95, force_line: 98, status: "ok", detail: "Checked 2 slots", last_check: ts,
    pool_refreshed: ts, next: slot("a2", "eu", 50),
    log: [{ at: ts, text: "Switched to a2 (eu)" }] },
  "/settings": { threshold: 95, language: "en", ui_lang: "en", order: [], skip: [],
    busy_override: false, update_check: false, feishu: { set: false } },
  "/update": { current: "1.2.0" },
  "/regions": { regions: ["us-east-1", "eu-central-1"], current: "us-east-1" },
  "/diagnose": { items: [{ key: "cli", status: "ok", label: "kiro-cli", detail: "v1.2.0", advice: "All good" }],
    total_seconds: 1.2 },
};
globalThis.fetch = (url, opt) => {
  const path = url.replace("/apps/shiftkey/api", "");
  const body = opt && opt.body ? JSON.parse(opt.body) : null;
  calls.push({ path, body, method: (opt && opt.method) || "GET" });
  return Promise.resolve({ json: () => Promise.resolve(replies[path] !== undefined ? replies[path] : { ok: true }) });
};
const setReply = (path, value) => { replies = Object.assign({}, replies, { [path]: value }); };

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
    ctx.i = 0;   // 每次渲染都从头数 hooks，索引才能和 state 对上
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
  if (n.type === "style") return out;   // CSS 不是页面文字，里面的中文注释不算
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
const buttonNamed = (tree, label) => find(tree, (n) =>
  n.type === "button" && textOf(n) === label)[0];

// 英文界面不许有汉字和中文标点（\u3000-\u303f、\uff00-\uffef）
const CJK = /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/;
function assertEnglish(tree, label) {
  const all = textOf(tree);
  const hit = all.match(CJK);
  assert.ok(!hit, label + " 里出现了 CJK 字符 " + (hit && hit[0].codePointAt(0).toString(16))
    + "，上下文：" + JSON.stringify(all.slice(Math.max(0, all.search(CJK) - 60), all.search(CJK) + 60)));
}

const settings = (language, uiLang) => Object.assign({}, replies["/settings"], { language, ui_lang: uiLang });
function useEnglishSettings() {
  setReply("/settings", settings("en", "en"));
  setReply("/list", Object.assign({}, replies["/list"]));
}

// ---- 假 DOM：documentElement.lang 和 MutationObserver，只观察不真改 ----
class FakeMO {
  constructor(cb) { FakeMO.instances.push(this); this.cb = cb; }
  observe() { this.observed = true; }
  disconnect() { this.disconnected = true; }
}
FakeMO.instances = [];
function withDom(lang) {
  globalThis.document = { documentElement: { lang } };
  globalThis.MutationObserver = FakeMO;
}
const posts = (path) => calls.filter((c) => c.method === "POST" && c.path === path);
const fireLangChange = (newLang) => {
  globalThis.document.documentElement.lang = newLang;
  FakeMO.instances[FakeMO.instances.length - 1].cb([], FakeMO.instances[FakeMO.instances.length - 1]);
};

async function openMore(tree) {
  const toggle = byTestId(tree, "more-toggle");
  if (!toggle || toggle.props["aria-expanded"]) return tree;
  toggle.props.onClick();
  return settle();
}

switch (process.argv[2]) {
  case "source": {
    // 页面源码里不许再直接写中文（core.mjs 的 CSS 注释是唯一例外）
    const dist = fileURLToPath(new URL("../ui/dist/", import.meta.url));
    const JS_LIT = /"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/g;
    const RUN = /[\u3000-\u303f\uff00-\uffef\u4e00-\u9fff]/;
    for (const f of ["cards.mjs", "diagnose.mjs", "modals.mjs", "page.mjs", "table.mjs", "login.mjs", "format.mjs"]) {
      const src = readFileSync(dist + f, "utf8");
      for (const m of src.matchAll(JS_LIT)) {
        assert.ok(!RUN.test(m[0]), f + " 里还有直接写的中文字符串：" + m[0].slice(0, 80));
      }
    }
    break;
  }
  case "page": {
    useEnglishSettings();
    let tree = await settle();
    assertEnglish(tree, "默认页");
    // 点「Back up current」：后台回 busy + sessions，把拼接冒号和顿号的那段toast出来
    setReply("/save", { ok: false, reason: "Tasks are running",
      sessions: [{ title: "Chat A" }, { title: "Chat B" }] });
    buttonNamed(tree, "Back up current").props.onClick();
    tree = await settle();
    assertEnglish(tree, "默认页（保存被拒后的提示）");
    const toastText = textOf(tree);
    assert.ok(/Tasks are running: Chat A, Chat B/.test(toastText), "拼接提示显示为英文标点");
    break;
  }
  case "alerts": {
    useEnglishSettings();
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "alerts-toggle").props.onClick();
    tree = await settle();
    assert.ok(byTestId(tree, "alerts-card"), "提醒卡展开了");
    assertEnglish(tree, "提醒展开");
    // 边界：飞书已设置时的状态行也检查
    setReply("/settings", Object.assign(settings("en", "en"), { feishu: { set: true, tail: "abcd1234", signed: true } }));
    tree = await settle();
    assert.ok(byTestId(tree, "feishu-state"), "飞书状态行出现");
    assertEnglish(tree, "提醒展开（飞书已设置）");
    break;
  }
  case "auto": {
    useEnglishSettings();
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "auto-toggle").props.onClick();
    tree = await settle();
    assert.ok(byTestId(tree, "auto-card"), "自动切换卡展开了");
    assertEnglish(tree, "自动切换展开");
    // 1.2.1 去掉了「Kiro Crew 在忙也切」的勾选框
    assert.ok(!byTestId(tree, "busy-override"), "不该再有 busy-override 勾选框");
    // 边界：最近一次检查带时间的那行
    setReply("/pool", Object.assign({}, replies["/pool"], { status: "error", detail: "All slots are used up" }));
    tree = await settle();
    assert.ok(byTestId(tree, "auto-result"), "自动切换结果行出现");
    assertEnglish(tree, "自动切换展开（带时间）");
    break;
  }
  case "auto-rule": {
    // 切换线小于强切线：先说等空下来，再说 98% 就不等；等于强切线：直接说切
    useEnglishSettings();
    setReply("/pool", Object.assign({}, replies["/pool"], { threshold: 90 }));
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "auto-toggle").props.onClick();
    tree = await settle();
    assert.ok(byTestId(tree, "auto-card"), "自动切换卡展开了");
    let all = textOf(tree);
    assert.ok(all.includes("90%"), "说明里有切换线 90%");
    assert.ok(all.includes("98%"), "说明里有强切线 98%");
    assert.ok(/has to be closed and opened again/.test(all), "有「不等就切」的风险说明");
    assertEnglish(tree, "自动切换说明（切换线 90）");
    setReply("/pool", Object.assign({}, replies["/pool"], { threshold: 98 }));
    tree = await settle();
    all = textOf(tree);
    assert.ok(/without waiting for anything to go idle/.test(all), "切换线 98 时用不等的那段");
    assert.ok(!/stops waiting/.test(all), "切换线 98 时不该再说等");
    assertEnglish(tree, "自动切换说明（切换线 98）");
    break;
  }
  case "diagnose": {
    useEnglishSettings();
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "diagnose-open").props.onClick();
    tree = await settle();
    assert.ok(find(tree, (n) => n.props && n.props["data-testid"] === "diagnose-item").length === 1,
      "自检弹窗里有一项");
    assertEnglish(tree, "自检弹窗");
    // 边界：后台没有返回结果时（重新挂载页面，让弹窗重新读一次）
    setReply("/diagnose", { ok: false, msg: "no result" });
    contexts.clear();
    tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "diagnose-open").props.onClick();
    tree = await settle();
    assertEnglish(tree, "自检弹窗（没有结果）");
    break;
  }
  case "usage-export": {
    useEnglishSettings();
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "usage-export-open").props.onClick();
    tree = await settle();
    assert.ok(byTestId(tree, "usage-export-range"), "导出用量弹窗打开了");
    assertEnglish(tree, "导出用量弹窗");
    // 边界：导出完成后的结果页（在弹窗子树里点提交，避开工具行同名的「Export」）
    setReply("/usage-export", { ok: true, rows: 42, path: "/tmp/shiftkey-usage.csv" });
    const mask = find(tree, (n) => n.type === "div" && String(n.props.className || "").includes("kf-mask")).pop();
    assert.ok(mask, "弹窗遮罩在树上");
    const go = buttonNamed(mask, "Export");
    go.props.onClick();
    tree = await settle();
    assert.ok(byTestId(tree, "usage-export-path"), "导出结果路径出现");
    assertEnglish(tree, "导出用量弹窗（完成）");
    break;
  }
  case "lang-post-en": {
    // 设置 language=en、后台存的 ui_lang=zh：页面按 en 渲染，并 POST {"ui_lang":"en"}
    setReply("/settings", settings("en", "zh"));
    const tree = await settle();
    assertEnglish(tree, "language=en 的页面");
    const post = posts("/settings").find((c) => c.body && c.body.ui_lang === "en");
    assert.ok(post, "把页面语言 en 通知了后台");
    // 边界：通知体里只有 ui_lang 这一个字段
    assert.deepEqual(Object.keys(post.body), ["ui_lang"]);
    break;
  }
  case "lang-auto-no-post": {
    // language=auto、Kiro Crew 网页 lang=zh-CN、后台存 ui_lang=zh：两边一致，不 POST
    withDom("zh-CN");
    setReply("/settings", settings("auto", "zh"));
    await settle();
    assert.equal(posts("/settings").length, 0, "语言一致时不 POST");
    break;
  }
  case "lang-switch": {
    // Kiro Crew 网页 lang 从 en 变成 zh-CN：页面重渲染成中文，并 POST {"ui_lang":"zh"}
    withDom("en");
    setReply("/settings", settings("auto", "en"));
    let tree = await settle();
    assertEnglish(tree, "lang=en 时按英文渲染");
    assert.equal(posts("/settings").length, 0, "两边都是 en，先不 POST");
    fireLangChange("zh-CN");
    tree = await settle();
    assert.ok(textOf(tree).includes("管理你的 Kiro 登录，随时切换账号和区域"), "重渲染成了中文");
    assert.ok(posts("/settings").some((c) => c.body && c.body.ui_lang === "zh"),
      "把页面语言 zh 通知了后台");
    break;
  }
  case "backup-locked": {
    // 备份「解不开」的样子：列表行上有标记，钥匙没了和暂时读不到两句话不一样
    const listReply = Object.assign({}, replies["/list"]);
    listReply.accounts = listReply.accounts.map((a, i) =>
      i === 0 ? Object.assign({}, a, { backup_locked: true, backup_state: "missing" }) : a);
    setReply("/list", listReply);
    setReply("/settings", settings("zh", "zh"));
    let tree = await settle();
    let badge = byTestId(tree, "backup-locked");
    assert.ok(badge, "锁死的备份行上有标记");
    assert.equal(textOf(badge), "备份解不开，要重新登录");
    // 边界：钥匙串暂时读不到是另一句话
    listReply.accounts[0].backup_state = "unavailable";
    setReply("/list", listReply);
    tree = await settle();
    badge = byTestId(tree, "backup-locked");
    assert.equal(textOf(badge), "钥匙串暂时读不到，过一会再试");
    // 英文界面：标记也要是英文（状态改回「钥匙没了」这句）
    listReply.accounts[0].backup_state = "missing";
    setReply("/list", listReply);
    setReply("/settings", settings("en", "en"));
    tree = await settle();
    badge = byTestId(tree, "backup-locked");
    assertEnglish(tree, "备份解不开的标记（英文）");
    assert.equal(textOf(badge), "Backup cannot be decrypted; log in again");
    break;
  }
  case "backup-diagnose": {
    // 自检「备份加密」的三种结果：正常、不稳、有问题三种状态都渲染出来
    useEnglishSettings();
    setReply("/diagnose", { items: [
      { key: "cli", status: "ok", label: "kiro-cli command", detail: "Found; version 1.2.3", advice: "Nothing to do." },
      { key: "backup", status: "ok", label: "Backup encryption", detail: "Backups are all encrypted", advice: "Nothing to do." },
      { key: "backup2", status: "unstable", label: "Backup encryption", detail: "3 backup files are still plaintext", advice: "Restarting the ShiftKey backend encrypts them automatically." },
      { key: "backup3", status: "problem", label: "Backup encryption", detail: "The keychain could not be read right now (exit code 51)", advice: "Run the self-check again later." },
    ], total_seconds: 1.2 });
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "diagnose-open").props.onClick();
    tree = await settle();
    const pills = find(tree, (n) => n.type === "span" && String(n.props.className || "").startsWith("kf-pill "))
      .map((n) => String(n.props.className));
    assert.ok(pills.some((c) => c.includes("good")), "正常是绿的");
    assert.ok(pills.some((c) => c.includes("warn")), "不稳是黄的");
    assert.ok(pills.some((c) => c.includes("bad")), "有问题是真的红的");
    assertEnglish(tree, "自检的备份加密三项（英文）");
    break;
  }
  case "pick": {
    useEnglishSettings();
    let tree = await settle();
    tree = await openMore(tree);
    byTestId(tree, "auto-toggle").props.onClick();
    tree = await settle();
    assert.ok(byTestId(tree, "pick-mode"), "挑格方式出现");
    assert.equal(byTestId(tree, "pick-order").props.checked, true, "默认按列表顺序");
    assert.equal(byTestId(tree, "pick-most").props.checked, false, "默认没选剩余最多");
    // 点「剩余额度最多的先」：发出 {pick: "most"}，页面改用 most 的说明和顺序行
    setReply("/settings", Object.assign({}, settings("en", "en"), { pick: "most" }));
    byTestId(tree, "pick-most").props.onChange();
    tree = await settle();
    const sent = posts("/settings").filter((c) => c.body && c.body.pick === "most");
    assert.ok(sent.length >= 1, "发出了 {pick: most}");
    let all = textOf(tree);
    assert.ok(/most credits left/.test(all), "说明用「剩余最多」那段");
    assert.ok(all.includes("when credits are equal"), "顺序那行换成剩余一样多的说法");
    assert.equal(byTestId(tree, "pick-most").props.checked, true, "现在选中剩余最多");
    assertEnglish(tree, "自动切换（剩余最多）");
    // 切换线不低于强切线：用不同等的那段
    setReply("/pool", Object.assign({}, replies["/pool"], { threshold: 98, force_line: 98 }));
    tree = await settle();
    all = textOf(tree);
    assert.ok(/without waiting for anything to go idle/.test(all), "切换线 98 时用不等那段");
    assertEnglish(tree, "自动切换（剩余最多，切换线 98）");
    break;
  }
  default:
    throw new Error("unknown case " + process.argv[2]);
}

console.log("page probe passed: " + process.argv[2]);
process.exit(0);
