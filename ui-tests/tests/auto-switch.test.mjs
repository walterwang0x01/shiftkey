// 自动切换卡：展开、打开/关闭、立即检查、选法、切换顺序。
// 接口（读 ui/dist/page.mjs）：POST /auto-switch, POST /auto-switch/check, POST /settings
import { test, mock } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, tick, gone, txt, openMore } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const base = (pool = POOL) => ({ "GET /list": LIST, "GET /pool": pool, "GET /settings": SETTINGS });
const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const posts = (app, path) => app.calls.filter((c) => c.method === "POST" && c.path === path);

async function openAuto(app) {
  await openMore(app);
  await click(q(app, "auto-toggle"));
  assert.ok(q(app, "auto-card"), "自动切换卡应展开");
}

test.beforeEach(() => { mock.timers.enable({ apis: ["setInterval", "setTimeout"] }); });
test.afterEach(() => { mock.timers.reset(); });

test("展开：规则文字用后台给的切换线和强切线，状态标签是「没打开」，按钮是「打开」", async () => {
  const app = await mountPage(base({ ...POOL, threshold: 90, force_line: 97, status: "off" }));
  try {
    gone(q(app, "auto-card"), "默认不展开");
    await openMore(app);
    assert.match(txt(q(app, "auto-toggle")), /^自动切换：关 ▸/);
    await openAuto(app);
    const card = txt(q(app, "auto-card"));
    assert.match(card, /用到 90% 时，先等终端里的 kiro-cli 聊天关掉/);
    assert.match(card, /到 97% 还没空下来就不等了/);
    assert.match(card, /没打开/);
    assert.equal(txt(q(app, "auto-switch-toggle")), "打开");
  } finally { await app.unmount(); }
});

test("切换线等于强切线：显示「不等空下来」的那条规则；选「剩余额度最多」时换成对应说法", async () => {
  const app = await mountPage({
    ...base({ ...POOL, threshold: 95, force_line: 95 }),
    "GET /settings": { ...SETTINGS, pick: "most" },
  });
  try {
    await openAuto(app);
    assert.match(txt(q(app, "auto-card")), /用到 95% 就换到剩余额度最多的账号或区域，不等空下来/);
  } finally { await app.unmount(); }
});

test("打开成功：请求带 enabled:true，按钮变「关掉」，提示条显示后端的话", async () => {
  const app = await mountPage({
    ...base(),
    "POST /auto-switch": { ok: true, msg: "已打开自动切换", state: "on",
      ...POOL, enabled: true, status: "ok" },
  });
  try {
    await openAuto(app);
    await click(q(app, "auto-switch-toggle"));
    assert.deepEqual(posts(app, "/auto-switch")[0].body, { enabled: true });
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已打开自动切换");
    assert.equal(txt(q(app, "auto-switch-toggle")), "关掉");
    await openMore(app);
    assert.match(txt(q(app, "auto-toggle")), /^自动切换：开/);
    assert.match(txt(q(app, "auto-card")), /额度够用/);
  } finally { await app.unmount(); }
});

test("打开失败：没给文字时提示「操作失败」，按钮仍是「打开」", async () => {
  const app = await mountPage({ ...base(), "POST /auto-switch": { ok: false } });
  try {
    await openAuto(app);
    await click(q(app, "auto-switch-toggle"));
    assert.equal(txt(app.container.querySelector(".kf-toast")), "操作失败");
    assert.equal(txt(q(app, "auto-switch-toggle")), "打开");
  } finally { await app.unmount(); }
});

test("现在检查一次：发 check 请求，提示条显示后端的话；3 秒后重读池子", async () => {
  const app = await mountPage({
    ...base(),
    "POST /auto-switch/check": { ok: true, msg: "已用 40%，不用切" },
  });
  try {
    await openAuto(app);
    const before = app.calls.filter((c) => c.path === "/pool").length;
    await click(q(app, "auto-check"));
    assert.equal(posts(app, "/auto-switch/check").length, 1);
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已用 40%，不用切");
    await tick(mock, 3000);
    assert.equal(app.calls.filter((c) => c.path === "/pool").length, before + 1);
  } finally { await app.unmount(); }
});

test("现在检查一次失败：提示条显示失败原因（后端文案）", async () => {
  const app = await mountPage({
    ...base(),
    "POST /auto-switch/check": { ok: false, msg: "自动切换正在检查，请稍等再切" },
  });
  try {
    await openAuto(app);
    await click(q(app, "auto-check"));
    assert.equal(txt(app.container.querySelector(".kf-toast")), "自动切换正在检查，请稍等再切");
  } finally { await app.unmount(); }
});

test("正在检查：「现在检查一次」按钮变灰，状态旁出现「检查中…」", async () => {
  const app = await mountPage(base({ ...POOL, checking: true }));
  try {
    await openAuto(app);
    assert.equal(q(app, "auto-check").disabled, true);
    assert.match(txt(q(app, "auto-card")), /检查中…/);
  } finally { await app.unmount(); }
});

test("全都快满了：状态标签和说明都显示，说明用警告样式", async () => {
  const app = await mountPage(base({ ...POOL, status: "all_full",
    detail: "所有账号和区域的额度都快用完了，没有可切的" }));
  try {
    await openAuto(app);
    assert.match(txt(q(app, "auto-card")), /全都快满了/);
    const result = q(app, "auto-result");
    assert.equal(txt(result), "所有账号和区域的额度都快用完了，没有可切的");
    assert.ok(result.classList.contains("kf-warn"));
  } finally { await app.unmount(); }
});

test("选法：点「剩余额度最多的先」发 pick:most 并提示已保存；保存失败时显示后端原因", async () => {
  let n = 0;
  const app = await mountPage({
    ...base(),
    "POST /settings": () => (n++ === 0
      ? { ok: true, msg: "已保存", settings: { ...SETTINGS, pick: "most" } }
      : { ok: false, msg: "没保存成" }),
  });
  try {
    await openAuto(app);
    await click(q(app, "pick-most"));
    assert.deepEqual(posts(app, "/settings")[0].body, { pick: "most" });
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已保存");
    assert.equal(q(app, "pick-most").checked, true);
    await click(q(app, "pick-order"));
    assert.equal(txt(app.container.querySelector(".kf-toast")), "没保存成");
  } finally { await app.unmount(); }
});

test("切换顺序：点下移发新顺序；点跳过发 skip；第一行的上移是灰的", async () => {
  const app = await mountPage({
    ...base(),
    "POST /settings": { ok: true, msg: "已保存" },
  });
  try {
    await openAuto(app);
    assert.equal(q(app, "order-up-0").disabled, true);
    assert.equal(q(app, "order-down-1").disabled, true);
    await click(q(app, "order-down-0"));
    const first = posts(app, "/settings")[0].body;
    assert.deepEqual(first.order.length, 2);
    assert.ok(first.order[0].endsWith("BOB") && first.order[1].endsWith("ALICE"), "两格对调");
    await click(q(app, "order-skip-1"));
    const second = posts(app, "/settings")[1].body;
    assert.deepEqual(second.order, []);
    assert.equal(second.skip.length, 1);
  } finally { await app.unmount(); }
});

test("恢复默认顺序：发空顺序，提示「已恢复默认顺序」", async () => {
  const app = await mountPage({
    ...base(),
    "POST /settings": { ok: true, msg: "已恢复默认顺序" },
  });
  try {
    await openAuto(app);
    await click(q(app, "order-reset"));
    assert.deepEqual(posts(app, "/settings")[0].body, { order: [], skip: [] });
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已恢复默认顺序");
  } finally { await app.unmount(); }
});
