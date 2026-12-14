// 「提醒」卡里的设置：飞书机器人地址、检查新版本开关。
// 接口：POST /settings/feishu, /settings/feishu/test, /settings/feishu/clear, POST /settings
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, type, gone, txt, openMore } from "./harness.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const HOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/abcd1234efgh";
const SET = { ...SETTINGS, feishu: { set: true, tail: "efgh", signed: true } };
const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const posts = (app, path) => app.calls.filter((c) => c.method === "POST" && c.path === path);
const toast = (app) => txt(app.container.querySelector(".kf-toast"));

async function openAlerts(app) {
  await openMore(app);
  await click(q(app, "alerts-toggle"));
  assert.ok(q(app, "alerts-card"), "提醒卡应展开");
}

test("提醒卡：展开后显示切换线说明；没设飞书时显示地址和密钥输入框", async () => {
  const app = await mountPage({ "GET /settings": SETTINGS });
  try {
    gone(q(app, "alerts-card"), "默认不展开");
    await openAlerts(app);
    assert.match(txt(q(app, "alerts-card")), /某一格到 95%、用完或开始超额时/);
    assert.ok(q(app, "feishu-form"));
    gone(q(app, "feishu-state"));
    gone(q(app, "feishu-test"), "没设地址时没有测试按钮");
  } finally { await app.unmount(); }
});

test("保存飞书地址成功：请求带地址和密钥，输入框消失，显示末 4 位和「带签名」", async () => {
  const app = await mountPage({
    "GET /settings": SETTINGS,
    "POST /settings/feishu": { ok: true, msg: "已保存飞书地址", settings: SET },
  });
  try {
    await openAlerts(app);
    await type(q(app, "feishu-webhook"), HOOK);
    await type(q(app, "feishu-secret"), "s3cret");
    await click(q(app, "feishu-save"));
    assert.deepEqual(posts(app, "/settings/feishu")[0].body, { webhook: HOOK, secret: "s3cret" });
    assert.equal(toast(app), "已保存飞书地址");
    gone(q(app, "feishu-form"));
    assert.equal(txt(q(app, "feishu-state")), "已设置，地址末 4 位 efgh，带签名");
    assert.ok(q(app, "feishu-test") && q(app, "feishu-clear"), "出现测试和清除按钮");
  } finally { await app.unmount(); }
});

test("保存飞书地址失败：显示后端原因，输入框和已填的内容还在", async () => {
  const app = await mountPage({
    "GET /settings": SETTINGS,
    "POST /settings/feishu": { ok: false, msg: "网址要用 https" },
  });
  try {
    await openAlerts(app);
    await type(q(app, "feishu-webhook"), "http://open.feishu.cn/open-apis/bot/v2/hook/abcd1234");
    await click(q(app, "feishu-save"));
    assert.equal(toast(app), "网址要用 https");
    assert.equal(q(app, "feishu-webhook").value, "http://open.feishu.cn/open-apis/bot/v2/hook/abcd1234");
    gone(q(app, "feishu-state"));
  } finally { await app.unmount(); }
});

test("发测试消息：成功显示后端的话；失败显示连不上飞书", async () => {
  let n = 0;
  const app = await mountPage({
    "GET /settings": SET,
    "POST /settings/feishu/test": () => (n++ === 0
      ? { ok: true, msg: "已发出测试消息" } : { ok: false, msg: "连不上飞书" }),
  });
  try {
    await openAlerts(app);
    await click(q(app, "feishu-test"));
    assert.equal(toast(app), "已发出测试消息");
    await click(q(app, "feishu-test"));
    assert.equal(toast(app), "连不上飞书");
    assert.equal(posts(app, "/settings/feishu/test").length, 2);
  } finally { await app.unmount(); }
});

test("清除飞书地址：成功后回到输入表单；失败时仍显示已设置", async () => {
  let n = 0;
  const app = await mountPage({
    "GET /settings": SET,
    "POST /settings/feishu/clear": () => (n++ === 0
      ? { ok: false, msg: "操作失败" }
      : { ok: true, msg: "已清除飞书地址", settings: SETTINGS }),
  });
  try {
    await openAlerts(app);
    await click(q(app, "feishu-clear"));
    assert.equal(toast(app), "操作失败");
    assert.ok(q(app, "feishu-state"), "失败时还是已设置");
    await click(q(app, "feishu-clear"));
    assert.equal(toast(app), "已清除飞书地址");
    assert.ok(q(app, "feishu-form"));
    gone(q(app, "feishu-state"));
  } finally { await app.unmount(); }
});

test("检查新版本开关：点一下发 update_check:true，提示已保存，勾上；保存失败显示原因", async () => {
  let n = 0;
  const app = await mountPage({
    "GET /settings": SETTINGS,
    "POST /settings": () => (n++ === 0
      ? { ok: true, msg: "已保存", settings: { ...SETTINGS, update_check: true } }
      : { ok: false, msg: "update_check 要是 true 或 false" }),
  });
  try {
    await openAlerts(app);
    assert.equal(q(app, "update-check-toggle").checked, false);
    assert.match(txt(q(app, "alerts-card")), /检查新版本：关/);
    await click(q(app, "update-check-toggle"));
    assert.deepEqual(posts(app, "/settings")[0].body, { update_check: true });
    assert.equal(toast(app), "已保存");
    assert.equal(q(app, "update-check-toggle").checked, true);
    assert.match(txt(q(app, "alerts-card")), /检查新版本：开/);
    await click(q(app, "update-check-toggle"));
    assert.equal(toast(app), "update_check 要是 true 或 false");
  } finally { await app.unmount(); }
});
