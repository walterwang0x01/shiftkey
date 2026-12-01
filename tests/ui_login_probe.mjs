// 登录框的渲染检查：带真 hooks 的假 React，假 fetch 记下请求。不连任何真实页面。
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

const calls = [];
let remembered = { ok: true, start_url: "", region: "" };
globalThis.fetch = (url, opt) => {
  const path = url.replace("/apps/shiftkey/api", "");
  const body = opt && opt.body ? JSON.parse(opt.body) : null;
  calls.push({ path, body });
  let reply = { ok: true };
  if (path === "/login/company-link") reply = remembered;
  if (path === "/login/start") reply = { ok: true, session: { id: "1", status: "waiting", url: "https://device.sso.us-east-1.amazonaws.com/", code: "ABCD-EFGH" } };
  if (path === "/login/cancel") reply = { ok: true, session: { id: "1", status: "cancelled" } };
  return Promise.resolve({ json: () => Promise.resolve(reply) });
};

const { LoginModal } = await import(new URL("../ui/dist/login.mjs", import.meta.url));
const { Btn, Field } = await import(new URL("../ui/dist/core.mjs", import.meta.url));

const tick = () => new Promise((r) => setTimeout(r, 0));

async function mount(props) {
  const c = { state: {}, deps: {}, effects: [], dirty: false, i: 0, tree: null };
  const render = () => {
    do {
      c.dirty = false; c.i = 0; c.effects = [];
      cur = c;
      c.tree = LoginModal(props);
      cur = null;
      for (const fn of c.effects) fn();
    } while (c.dirty);
  };
  render();
  await tick(); await tick();
  render();
  c.render = async () => { await tick(); await tick(); render(); };
  return c;
}

function find(node, pred, out = []) {
  if (!node || typeof node !== "object") return out;
  if (Array.isArray(node)) { node.forEach((n) => find(n, pred, out)); return out; }
  if (pred(node)) out.push(node);
  find(node.children, pred, out);
  return out;
}
const byId = (c, id) => find(c.tree, (n) => n.props && n.props["data-testid"] === id)[0];
const text = (n) => (n === null || n === undefined ? "" : Array.isArray(n) ? n.map(text).join("")
  : typeof n === "object" ? text(n.children) : String(n));
const selectNode = (c) => find(c.tree, (n) => n.type === "select")[0];
const buttonNamed = (c, label) => find(c.tree, (n) => n.type === Btn && text(n) === label)[0];


const base = { regions: ["us-east-1", "eu-central-1"], region: "", mode: "add", name: "",
  onClose() {}, onChanged() {}, onToast() {} };
const reset = (r) => { calls.length = 0; remembered = Object.assign({ ok: true, start_url: "", region: "" }, r || {}); };

switch (process.argv[2]) {
  case "box": {
    reset();
    const add = await mount(base);
    const input = byId(add, "login-company-link-input");
    assert.ok(input, "add 模式有这个框");
    assert.equal(input.props.placeholder, "https://你的公司.awsapps.com/start/");
    assert.ok(find(add.tree, (n) => n.type === Field && n.props.label === "公司登录链接（可不填）").length === 1, "标签");
    assert.match(text(add.tree), /kiro-cli whoami/);
    reset();
    const relogin = await mount(Object.assign({}, base, { mode: "relogin", name: "x", region: "us-east-1" }));
    assert.equal(byId(relogin, "login-company-link-input"), undefined, "relogin 没有这个框");
    assert.equal(calls.filter((c) => c.path === "/login/company-link").length, 0, "relogin 不读记住的链接");
    break;
  }
  case "remembered": {
    reset({ start_url: "https://example-co.awsapps.com/start/", region: "eu-central-1" });
    const c = await mount(base);
    assert.equal(byId(c, "login-company-link-input").props.value, "https://example-co.awsapps.com/start/");
    assert.equal(selectNode(c).props.value, "eu-central-1");
    assert.ok(byId(c, "login-company-link-clear"), "有清除按钮");
    assert.equal(text(byId(c, "login-company-link-clear")), "清除记住的链接");
    reset({ start_url: "https://example-co.awsapps.com/start/", region: "ap-northeast-1" });
    const d = await mount(base);
    assert.equal(selectNode(d).props.value, "__custom", "不在列表就选手动输入");
    assert.ok(find(d.tree, (n) => n.type === "input" && n.props.value === "ap-northeast-1").length === 1);
    break;
  }
  case "empty": {
    reset();
    const c = await mount(Object.assign({}, base, { region: "eu-central-1" }));
    assert.equal(byId(c, "login-company-link-input").props.value, "");
    assert.equal(byId(c, "login-company-link-clear"), undefined);
    assert.equal(selectNode(c).props.value, "eu-central-1", "区域保持预设");
    break;
  }
  case "clear": {
    reset({ start_url: "https://example-co.awsapps.com/start/", region: "us-east-1" });
    const c = await mount(base);
    byId(c, "login-company-link-clear").props.onClick();
    await c.render();
    assert.ok(calls.some((x) => x.path === "/login/company-link/forget"), "叫后台忘掉");
    assert.equal(byId(c, "login-company-link-input").props.value, "");
    assert.equal(byId(c, "login-company-link-clear"), undefined);
    break;
  }
  case "start": {
    // 空框发空字符串；填了发去掉首尾空格的值；换个验证码也带
    reset();
    const c = await mount(base);
    buttonNamed(c, "开始登录").props.onClick();
    await c.render();
    assert.deepEqual(calls.filter((x) => x.path === "/login/start")[0].body.start_url, "");
    reset();
    const d = await mount(base);
    byId(d, "login-company-link-input").props.onChange({ target: { value: "  https://example-co.awsapps.com/start/  " } });
    await d.render();
    buttonNamed(d, "开始登录").props.onClick();
    await d.render();
    assert.equal(calls.filter((x) => x.path === "/login/start")[0].body.start_url, "https://example-co.awsapps.com/start/");
    assert.equal(calls.filter((x) => x.path === "/login/start")[0].body.mode, "add");
    buttonNamed(d, "换个验证码").props.onClick();
    await d.render();
    const starts = calls.filter((x) => x.path === "/login/start");
    assert.equal(starts.length, 2, "换个验证码重新发了一次");
    assert.equal(starts[1].body.start_url, "https://example-co.awsapps.com/start/");
    break;
  }
  default:
    throw new Error("unknown case " + process.argv[2]);
}

process.exit(0);
