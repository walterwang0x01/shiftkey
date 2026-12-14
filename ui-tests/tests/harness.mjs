// 测试骨架：jsdom + 我们自己固定版本的 React，真实挂载 ui/dist 的 Page，
// fetch 换成假路由（不起服务、不联网、不碰 ~/.shiftkey）。
import { JSDOM } from "jsdom";
import { pathToFileURL } from "node:url";
import { fileURLToPath } from "node:url";
import path from "node:path";
import assert from "node:assert/strict";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DIST = path.resolve(HERE, "../../ui/dist");
const API = "/apps/shiftkey/api";

// 页面启动时会 GET 的路径，给空/最小响应。其它路径一律当作测试漏配，直接报错。
const BASE_GET = {
  "/list": { accounts: [], current_email: "", current_region: "" },
  "/running": { busy: false, checking: false, reason: "", sessions: [] },
  "/usage": { today: null },
  "/regions": { regions: [], current: "" },
  "/credits": {}, "/crew-account": {}, "/pool": {}, "/settings": {}, "/update": {},
};

let booted = false;
let React, act, createRoot;

async function boot() {
  if (booted) return;
  booted = true;
  const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://localhost/", pretendToBeVisual: true,
  });
  const w = dom.window;
  for (const k of ["window", "document", "MutationObserver", "File", "Blob", "FileReader",
    "HTMLElement", "HTMLInputElement", "HTMLSelectElement", "Event", "MouseEvent", "Node"]) {
    Object.defineProperty(globalThis, k, { value: w[k] ?? globalThis[k], configurable: true, writable: true });
  }
  Object.defineProperty(globalThis, "navigator", { value: w.navigator, configurable: true });
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  // 平台在运行时注入 React，这里照做。
  // react-dom 在加载时就判断有没有 DOM，所以必须先建好 jsdom 再 import。
  ({ default: React, act } = await import("react"));
  ({ createRoot } = await import("react-dom/client"));
  w.__kirocrew_modules = { react: React };
}

// routes: { "POST /import": (body) => ({...}) | { status, json } , ... }
export async function mountPage(routes = {}) {
  await boot();
  const calls = [];
  globalThis.fetch = async (url, opt = {}) => {
    const method = (opt.method || "GET").toUpperCase();
    const p = String(url).startsWith(API) ? String(url).slice(API.length) : null;
    if (p === null) throw new Error("test blocked non-API fetch: " + url);
    const body = opt.body ? JSON.parse(opt.body) : undefined;
    calls.push({ method, path: p, body });
    const key = method + " " + p.split("?")[0];
    let out;
    if (routes[key]) out = typeof routes[key] === "function" ? routes[key](body, calls.filter((c) => c.method + " " + c.path.split("?")[0] === key).length - 1) : routes[key];
    else if (method === "GET" && BASE_GET[p]) out = BASE_GET[p];
    else if (method === "POST" && p === "/settings") out = { ok: true };
    else throw new Error("test has no fake for " + key);
    return { json: async () => out };
  };
  const { default: Page } = await import(pathToFileURL(path.join(DIST, "index.mjs")).href);
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => { root.render(React.createElement(Page)); });
  await flush();
  return {
    container, calls,
    unmount: async () => { await act(async () => root.unmount()); container.remove(); },
  };
}

// 用 setImmediate 而不是 setTimeout：测试里 mock.timers 会接管 setTimeout/setInterval。
export async function flush() {
  await act(async () => { await new Promise((r) => setImmediate(r)); });
}

// 按调用次序返回：seq(a, b, c) 第 1 次回 a，第 2 次回 b……用完后一直回最后一个。
export const seq = (...items) => (body, n) => items[Math.min(n, items.length - 1)];

// 推进 mock.timers 并让随之触发的 fetch/状态更新落地。
export async function tick(mock, ms) {
  await act(async () => { mock.timers.tick(ms); });
  await flush();
}

export async function choose(select, value) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, "value").set;
  await act(async () => {
    setter.call(select, value);
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
}

export const byText = (root, sel, text) =>
  [...root.querySelectorAll(sel)].find((el) => el.textContent.trim() === text);

export async function click(el) {
  if (!el) throw new Error("click: element not found");
  await act(async () => { el.dispatchEvent(new window.MouseEvent("click", { bubbles: true })); });
  await flush();
}

// 按钮行的「更多」：展开一次（已展开就不动），好点到收进去的按钮。
export async function openMore(app) {
  const toggle = app.container.querySelector('[data-testid="more-toggle"]');
  if (toggle && toggle.getAttribute("aria-expanded") !== "true") await click(toggle);
}

// React 受控输入框：必须走原生 value setter 再发 input 事件。
export async function type(el, value) {
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
  await act(async () => {
    setter.call(el, value);
    el.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

export async function pickFile(input, name, text) {
  const file = new window.File([text], name);
  // jsdom 没有 Blob.arrayBuffer，用 FileReader 补；记下 promise 好等它读完。
  let pending = Promise.resolve();
  if (!file.arrayBuffer) {
    file.arrayBuffer = () => (pending = new Promise((res, rej) => {
      const r = new window.FileReader();
      r.onload = () => res(r.result); r.onerror = rej; r.readAsArrayBuffer(file);
    }));
  }
  Object.defineProperty(input, "files", { value: [file], configurable: true });
  await act(async () => {
    input.dispatchEvent(new window.Event("change", { bubbles: true }));
    await pending;
  });
  await flush();
}

// 断言元素不存在。不用 assert.equal(el, null)：它失败时会把整个 DOM 节点打印出来，慢到像卡死。
export const gone = (el, msg) => assert.ok(!el, msg || "element should not exist");

// 取元素文字；找不到时是断言失败（FAIL），不是 TypeError（ERROR）。
export const txt = (el) => { assert.ok(el, "找不到要读文字的元素"); return el.textContent; };
