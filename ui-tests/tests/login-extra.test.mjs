// 登录弹窗里 login.test.mjs 没覆盖的几块：记住公司链接/清除、无痕窗口、改名。
// 接口：GET /login/company-link, POST /login/company-link/forget, POST /login/open-private, POST /rename
import { test, mock } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, type, tick, gone, txt } from "./harness.mjs";

const REGIONS = { regions: ["us-east-1"], current: "us-east-1" };
const LINK = "https://acme.awsapps.com/start/";
const WAITING = { id: "s1", status: "waiting", url: "https://device.example.com/auth", code: "ABCD-1234" };
const ADDED = { id: "s1", status: "added", saved_as: "carol",
  message: "新账号已存为「carol」。你现在的账号没变，要用它时在列表里点「切换」。" };

async function openLogin(app) {
  await click(app.container.querySelector('[data-testid="login-new"]'));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "登录弹窗应出现");
  return modal;
}
const modalOf = (app) => app.container.querySelector(".kf-modal");
const linkInput = (app) => app.container.querySelector('[data-testid="login-company-link-input"]');
const clearBtn = (app) => app.container.querySelector('[data-testid="login-company-link-clear"]');

test.beforeEach(() => { mock.timers.enable({ apis: ["setInterval", "setTimeout"] }); });
test.afterEach(() => { mock.timers.reset(); });

test("记住的公司链接：打开弹窗自动填上，开始登录时带上", async () => {
  const app = await mountPage({
    "GET /regions": REGIONS,
    "GET /login/company-link": { start_url: LINK, region: "us-east-1" },
    "POST /login/company-link/forget": { ok: true },
    "POST /login/start": { ok: true, session: WAITING },
  });
  try {
    await openLogin(app);
    assert.equal(linkInput(app).value, LINK);
    assert.ok(clearBtn(app), "有记住的链接时才显示清除按钮");
    assert.equal(txt(clearBtn(app)), "清除记住的链接");

    await click(byText(modalOf(app), "button", "开始登录"));
    const start = app.calls.find((c) => c.path === "/login/start");
    assert.equal(start.body.start_url, LINK);
  } finally { await app.unmount(); }
});

test("清除记住的链接：发 forget 请求，输入框清空，清除按钮消失", async () => {
  const app = await mountPage({
    "GET /regions": REGIONS,
    "GET /login/company-link": { start_url: LINK },
    "POST /login/company-link/forget": { ok: true },
    "POST /login/start": { ok: true, session: WAITING },
  });
  try {
    await openLogin(app);
    await click(clearBtn(app));
    assert.ok(app.calls.some((c) => c.method === "POST" && c.path === "/login/company-link/forget"));
    assert.equal(linkInput(app).value, "");
    gone(clearBtn(app), "清除后按钮消失");

    await click(byText(modalOf(app), "button", "开始登录"));
    assert.equal(app.calls.find((c) => c.path === "/login/start").body.start_url, "");
  } finally { await app.unmount(); }
});

test("清除记住的链接失败：后端没清掉，链接和清除按钮都还在", async () => {
  const app = await mountPage({
    "GET /regions": REGIONS,
    "GET /login/company-link": { start_url: LINK },
    "POST /login/company-link/forget": { ok: false },
  });
  try {
    await openLogin(app);
    await click(clearBtn(app));
    assert.equal(linkInput(app).value, LINK);
    assert.ok(clearBtn(app), "清除失败时按钮还在");
  } finally { await app.unmount(); }
});

test("没有记住的链接：没有清除按钮；手填的链接会随开始登录发出去", async () => {
  const app = await mountPage({
    "GET /regions": REGIONS,
    "GET /login/company-link": {},
    "POST /login/start": { ok: true, session: WAITING },
  });
  try {
    await openLogin(app);
    gone(clearBtn(app));
    await type(linkInput(app), "  " + LINK + "  ");
    await click(byText(modalOf(app), "button", "开始登录"));
    assert.equal(app.calls.find((c) => c.path === "/login/start").body.start_url, LINK, "首尾空格去掉");
  } finally { await app.unmount(); }
});

test("用无痕窗口打开成功：请求带会话 id，提示条显示后端的话", async () => {
  const app = await mountPage({
    "GET /regions": REGIONS,
    "GET /login/company-link": {},
    "POST /login/start": { ok: true, session: WAITING },
    "POST /login/open-private": { ok: true, msg: "已在 Chrome 里开了一个无痕窗口，请在里面用另一个账号登录" },
  });
  try {
    await openLogin(app);
    await click(byText(modalOf(app), "button", "开始登录"));
    await click(byText(modalOf(app), "button", "用无痕窗口打开"));
    const post = app.calls.find((c) => c.path === "/login/open-private");
    assert.deepEqual(post.body, { id: "s1" });
    assert.equal(txt(app.container.querySelector(".kf-toast")),
      "已在 Chrome 里开了一个无痕窗口，请在里面用另一个账号登录");
    assert.ok(byText(modalOf(app), "button", "用无痕窗口打开"), "弹窗还在，按钮恢复可点");
  } finally { await app.unmount(); }
});

test("用无痕窗口打开失败：提示条显示没找到 Chrome 的原因，弹窗仍在等待", async () => {
  const app = await mountPage({
    "GET /regions": REGIONS,
    "GET /login/company-link": {},
    "POST /login/start": { ok: true, session: WAITING },
    "POST /login/open-private": { ok: false,
      msg: "没找到 Chrome。请点「复制链接」，在 Chrome 里按 Cmd+Shift+N 开无痕窗口，粘贴进去。" },
  });
  try {
    await openLogin(app);
    await click(byText(modalOf(app), "button", "开始登录"));
    await click(byText(modalOf(app), "button", "用无痕窗口打开"));
    assert.match(txt(app.container.querySelector(".kf-toast")), /^没找到 Chrome。/);
    assert.match(txt(modalOf(app)), /ABCD-1234/, "验证码还在");
  } finally { await app.unmount(); }
});

async function loginUntilAdded(app) {
  await openLogin(app);
  await click(byText(modalOf(app), "button", "开始登录"));
  await tick(mock, 1500);
  assert.match(txt(modalOf(app)), /新账号已存为「carol」/);
}

const addedRoutes = {
  "GET /regions": REGIONS,
  "GET /login/company-link": {},
  "POST /login/start": { ok: true, session: WAITING },
  "GET /login/status": { session: ADDED },
};

test("改名成功：输入新名字，请求带旧名和新名，提示条显示已改名，弹窗回到完成页", async () => {
  const app = await mountPage({
    ...addedRoutes,
    "POST /rename": { ok: true, msg: "已改名为「dave」" },
  });
  try {
    await loginUntilAdded(app);
    await click(byText(modalOf(app), "button", "改名"));
    const input = modalOf(app).querySelector("input.kf-input");
    assert.equal(input.value, "carol", "输入框先填着现在的名字");
    await type(input, " dave ");
    await click(byText(modalOf(app), "button", "改名"));
    const post = app.calls.find((c) => c.path === "/rename");
    assert.deepEqual(post.body, { name: "carol", new_name: "dave" });
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已改名为「dave」");
    assert.ok(byText(modalOf(app), "button", "关闭"), "回到完成页");
    gone(modalOf(app).querySelector("input.kf-input"), "改名输入框收起");
  } finally { await app.unmount(); }
});

test("改名失败：后端回错误，错误显示在弹窗里，输入框还在", async () => {
  const app = await mountPage({
    ...addedRoutes,
    "POST /rename": { ok: false, msg: "已经有叫这个名字的账号了" },
  });
  try {
    await loginUntilAdded(app);
    await click(byText(modalOf(app), "button", "改名"));
    await type(modalOf(app).querySelector("input.kf-input"), "bob");
    await click(byText(modalOf(app), "button", "改名"));
    assert.equal(txt(modalOf(app).querySelector(".kf-err")), "已经有叫这个名字的账号了");
    assert.ok(modalOf(app).querySelector("input.kf-input"));
  } finally { await app.unmount(); }
});

test("改名为空：不发请求，提示名字不能为空", async () => {
  const app = await mountPage({ ...addedRoutes });
  try {
    await loginUntilAdded(app);
    await click(byText(modalOf(app), "button", "改名"));
    await type(modalOf(app).querySelector("input.kf-input"), "   ");
    await click(byText(modalOf(app), "button", "改名"));
    assert.equal(txt(modalOf(app).querySelector(".kf-err")), "名字不能为空");
    gone(app.calls.find((c) => c.path === "/rename"), "没有发 rename 请求");
  } finally { await app.unmount(); }
});
