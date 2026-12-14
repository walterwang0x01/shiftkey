// 登录流程用到的接口（读 ui/dist/login.mjs 得出）：
// GET /login/company-link, POST /login/company-link/forget, POST /login/start,
// GET /login/status?id=, POST /login/cancel, POST /login/open-private, POST /rename
import { test, mock } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, tick, seq, gone, txt } from "./harness.mjs";

const REGIONS = { regions: ["us-east-1"], current: "us-east-1" };
const WAITING = { id: "s1", status: "waiting", url: "https://device.example.com/auth", code: "ABCD-1234" };
const base = { "GET /regions": REGIONS, "GET /login/company-link": {} };

async function openLogin(app) {
  await click(app.container.querySelector('[data-testid="login-new"]'));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "登录弹窗应出现");
  return modal;
}

test.beforeEach(() => { mock.timers.enable({ apis: ["setInterval", "setTimeout"] }); });
test.afterEach(() => { mock.timers.reset(); });

test("登录成功：开始后显示验证码，轮询到登上后显示新账号已存，点关闭刷新列表", async () => {
  const app = await mountPage({
    ...base,
    "POST /login/start": { ok: true, session: WAITING },
    "GET /login/status": seq(
      { session: WAITING },
      { session: { id: "s1", status: "added", saved_as: "carol",
          message: "新账号已存为「carol」。你现在的账号没变，要用它时在列表里点「切换」。" } },
    ),
  });
  try {
    const modal = await openLogin(app);
    await click(byText(modal, "button", "开始登录"));
    const start = app.calls.find((c) => c.method === "POST" && c.path === "/login/start");
    assert.deepEqual(start.body, { region: "us-east-1", mode: "add", name: "", start_url: "" });
    let text = txt(app.container.querySelector(".kf-modal"));
    assert.match(text, /ABCD-1234/);
    assert.match(text, /https:\/\/device\.example\.com\/auth/);
    assert.match(text, /等待确认…/);

    await tick(mock, 1500);
    assert.ok(app.calls.some((c) => c.path === "/login/status?id=s1"));
    assert.match(txt(app.container.querySelector(".kf-modal")), /等待确认…/, "第一次轮询还在等");

    await tick(mock, 1500);
    text = txt(app.container.querySelector(".kf-modal"));
    assert.match(text, /新账号已存为「carol」/);
    assert.equal(text.includes("ABCD-1234"), false, "验证码不再显示");

    const listBefore = app.calls.filter((c) => c.path === "/list").length;
    await click(byText(app.container.querySelector(".kf-modal"), "button", "关闭"));
    gone(app.container.querySelector(".kf-modal"));
    assert.equal(app.calls.filter((c) => c.path === "/list").length, listBefore + 1);
  } finally { await app.unmount(); }
});

test("登录启动失败：后端回错误，弹窗留在第一步并显示错误", async () => {
  const app = await mountPage({
    ...base,
    "POST /login/start": { ok: false, msg: "无法开始登录" },
  });
  try {
    const modal = await openLogin(app);
    await click(byText(modal, "button", "开始登录"));
    const now = app.container.querySelector(".kf-modal");
    assert.equal(txt(now.querySelector(".kf-err")), "无法开始登录");
    assert.ok(byText(now, "button", "开始登录"), "还能再点开始");
  } finally { await app.unmount(); }
});

test("登录中途失败：轮询到失败状态，显示失败信息和「重新开始」", async () => {
  const app = await mountPage({
    ...base,
    "POST /login/start": { ok: true, session: WAITING },
    "GET /login/status": { session: { id: "s1", status: "failed", message: "登录没有完成", raw: [] } },
  });
  try {
    const modal = await openLogin(app);
    await click(byText(modal, "button", "开始登录"));
    await tick(mock, 1500);
    const now = app.container.querySelector(".kf-modal");
    assert.match(now.textContent, /登录没有完成/);
    assert.ok(byText(now, "button", "重新开始"));
    assert.equal(now.textContent.includes("ABCD-1234"), false);
  } finally { await app.unmount(); }
});

test("取消登录：等待中点取消，发 cancel 请求，弹窗关，提示显示后端的话", async () => {
  const app = await mountPage({
    ...base,
    "POST /login/start": { ok: true, session: WAITING },
    "POST /login/cancel": { ok: true, session: { id: "s1", status: "cancelled", message: "已取消登录" } },
  });
  try {
    const modal = await openLogin(app);
    await click(byText(modal, "button", "开始登录"));
    await click(byText(app.container.querySelector(".kf-modal"), "button", "取消登录"));
    const cancel = app.calls.find((c) => c.path === "/login/cancel");
    assert.deepEqual(cancel.body, { id: "s1" });
    gone(app.container.querySelector(".kf-modal"));
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已取消登录");
  } finally { await app.unmount(); }
});
