// 语言：页面按设置里的 language 和 document.documentElement.lang 决定中文还是英文，
// 并用 POST /settings { ui_lang } 告诉后台。现有别的测试都只走中文。
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { mountPage, flush, choose, click, gone, txt, openMore } from "./harness.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const posts = (app) => app.calls.filter((c) => c.method === "POST" && c.path === "/settings");
const title = (app) => txt(app.container.querySelector(".kf-title"));

// document 要等 harness 第一次挂载后才有，所以先空挂载一次再改 lang。
async function setLang(value) {
  await (await mountPage({})).unmount();
  if (value) document.documentElement.lang = value;
  else document.documentElement.removeAttribute("lang");
}

// 语言存在 i18n 模块里，测试之间要还原：lang 清空 + 设置回 auto。
afterEach(async () => {
  await setLang("");
  const app = await mountPage({ "GET /settings": SETTINGS });
  await app.unmount();
});

test("lang=zh-CN 且设置是 auto：页面是中文，后台已记的 ui_lang 也是 zh，不再发 ui_lang", async () => {
  await setLang("zh-CN");
  const app = await mountPage({ "GET /settings": SETTINGS });
  try {
    assert.equal(title(app), "账号");
    assert.equal(txt(q(app, "login-new")), "＋ 登录新账号");
    assert.equal(posts(app).length, 0);
  } finally { await app.unmount(); }
});

test("lang=en 且设置是 auto：页面是英文，并发 ui_lang:en 告诉后台", async () => {
  await setLang("en");
  const app = await mountPage({ "GET /settings": SETTINGS });
  try {
    assert.equal(title(app), "Accounts");
    assert.equal(txt(q(app, "login-new")), "+ Log in a new account");
    assert.deepEqual(posts(app).map((c) => c.body), [{ ui_lang: "en" }]);
    await openMore(app);
    assert.match(txt(q(app, "auto-toggle")), /^Auto switch: /);
  } finally { await app.unmount(); }
});

test("lang 不是 zh 开头（如 fr）也走英文；没有 lang 走中文", async () => {
  await setLang("fr");
  let app = await mountPage({ "GET /settings": SETTINGS });
  try { assert.equal(title(app), "Accounts"); } finally { await app.unmount(); }
  await setLang("");
  app = await mountPage({ "GET /settings": SETTINGS });
  try { assert.equal(title(app), "账号"); } finally { await app.unmount(); }
});

test("设置里写死 language:zh：即使 lang=en 也是中文；写死 en：即使 lang=zh-CN 也是英文", async () => {
  await setLang("en");
  let app = await mountPage({ "GET /settings": { ...SETTINGS, language: "zh", ui_lang: "zh" } });
  try { assert.equal(title(app), "账号"); } finally { await app.unmount(); }
  await setLang("zh-CN");
  app = await mountPage({ "GET /settings": { ...SETTINGS, language: "en", ui_lang: "en" } });
  try { assert.equal(title(app), "Accounts"); } finally { await app.unmount(); }
});

test("Kiro Crew 的界面语言中途变成 zh-CN：页面重读设置，跟着变中文", async () => {
  await setLang("en");
  const app = await mountPage({ "GET /settings": { ...SETTINGS, ui_lang: "en" } });
  try {
    assert.equal(title(app), "Accounts");
    document.documentElement.lang = "zh-CN";
    await flush();
    await flush();
    assert.equal(title(app), "账号");
    assert.ok(app.calls.filter((c) => c.path === "/settings").length >= 2, "重新读了设置");
  } finally { await app.unmount(); }
});

test("切换语言成功：下拉选 English，发 language:en，整页变英文，再发 ui_lang:en", async () => {
  const app = await mountPage({
    "GET /settings": SETTINGS,
    "POST /settings": (body) => (body.language
      ? { ok: true, msg: "已保存", settings: { ...SETTINGS, language: "en", ui_lang: "zh" } }
      : { ok: true }),
  });
  try {
    await openMore(app);
    await click(q(app, "alerts-toggle"));
    assert.equal(q(app, "language-select").value, "auto");
    await choose(q(app, "language-select"), "en");
    await flush();
    assert.deepEqual(posts(app).map((c) => c.body), [{ language: "en" }, { ui_lang: "en" }]);
    assert.equal(title(app), "Accounts");
    assert.match(txt(q(app, "language-row")), /^Language/);
  } finally { await app.unmount(); }
});

test("切换语言失败：后端没保存，页面语言不变，提示条显示后端原因", async () => {
  const app = await mountPage({
    "GET /settings": SETTINGS,
    "POST /settings": { ok: false, msg: "没保存成" },
  });
  try {
    await openMore(app);
    await click(q(app, "alerts-toggle"));
    await choose(q(app, "language-select"), "en");
    await flush();
    assert.equal(title(app), "账号");
    assert.equal(txt(app.container.querySelector(".kf-toast")), "没保存成");
    assert.deepEqual(posts(app).map((c) => c.body), [{ language: "en" }], "没有再发 ui_lang");
  } finally { await app.unmount(); }
});

test("英文页的错误路径：自检出错、搜不到账号时显示英文文案", async () => {
  await setLang("en");
  const app = await mountPage({
    "GET /settings": { ...SETTINGS, ui_lang: "en" },
    "GET /diagnose": { ok: false, msg: "The self-check returned no result" },
    "GET /list": { accounts: [], current_email: "", current_region: "" },
  });
  try {
    assert.match(txt(q(app, "accounts-table")), /No accounts yet\./);
    await openMore(app);
    await click(q(app, "diagnose-open"));
    assert.equal(txt(app.container.querySelector(".kf-modal h3")), "Self-check");
    assert.equal(txt(app.container.querySelector(".kf-modal .kf-err")), "The self-check returned no result");
    gone(app.container.querySelector('[data-testid="diagnose-item"]'));
  } finally { await app.unmount(); }
});
