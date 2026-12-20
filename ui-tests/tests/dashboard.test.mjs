// 仪表盘风：额度条、按钮行「更多」折叠。只测外观结构，行为在别的文件里。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, txt, byText } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const base = { "GET /list": LIST, "GET /pool": POOL };
const HIDDEN = ["usage-export-open", "diagnose-open", "auto-toggle", "alerts-toggle"];

test("现在卡：额度条按已用百分比画，剩余数字和从前一样", async () => {
  const app = await mountPage(base);
  try {
    const card = q(app, "current-card");
    const bar = card.querySelector(".kf-bar");
    assert.equal(bar.getAttribute("role"), "progressbar");
    assert.equal(bar.getAttribute("aria-valuenow"), "10");
    assert.equal(txt(q(app, "current-remaining")), "剩 900 / 1,000");
    assert.equal(bar.querySelector(".kf-bar-fill").style.width, "10%", "已用 10%：条只填 10%");
    assert.ok(q(app, "current-meta"), "原有读数说明还在");
  } finally { await app.unmount(); }
});

test("下一个卡：有下一个账号时额度条和「切过去」都在", async () => {
  const next = POOL.slots[1];
  const app = await mountPage({ ...base, "GET /pool": { ...POOL, next } });
  try {
    const bar = q(app, "next-bar");
    assert.equal(bar.getAttribute("aria-valuenow"), "20");
    assert.equal(bar.querySelector(".kf-bar-fill").style.width, "20%");
    assert.equal(txt(q(app, "next-remaining")), "剩 800 / 1,000");
    assert.ok(q(app, "next-switch"), "切过去按钮还在");
  } finally { await app.unmount(); }
});
test("按钮行：默认只露 备份当前/导入/导出，更多展开后其余 5 个都点得到", async () => {
  const app = await mountPage(base);
  try {
    const tools = q(app, "tools");
    for (const label of ["备份当前", "导入", "导出"]) {
      assert.ok(byText(tools, "button", label), label + " 直接显示");
    }
    assert.equal(q(app, "more-toggle").getAttribute("aria-expanded"), "false");
    for (const id of HIDDEN) gone(q(app, id), id + " 默认收起");
    gone(byText(app.container, "button", "切换区域"));

    await click(q(app, "more-toggle"));
    assert.equal(q(app, "more-toggle").getAttribute("aria-expanded"), "true");
    for (const id of HIDDEN) assert.ok(q(app, id), id + " 展开后在");
    assert.ok(byText(q(app, "more-tools"), "button", "切换区域"));

    await click(q(app, "more-toggle"));
    gone(q(app, "more-tools"), "再点一次收起");
  } finally { await app.unmount(); }
});

test("更多收起：提醒面板跟着收，不留在下面", async () => {
  const app = await mountPage(base);
  try {
    await click(q(app, "more-toggle"));
    gone(q(app, "alerts-card"), "展开更多本身不开面板");
    await click(q(app, "alerts-toggle"));
    assert.ok(q(app, "alerts-card"), "提醒面板开了");
    await click(q(app, "more-toggle"));
    gone(q(app, "more-tools"));
    gone(q(app, "alerts-card"), "收起更多后提醒面板也不在了");
    await click(q(app, "more-toggle"));
    assert.equal(q(app, "alerts-toggle").getAttribute("aria-expanded"), "false", "再展开时面板是关的");
  } finally { await app.unmount(); }
});

test("更多收起：自动切换面板也跟着收", async () => {
  const app = await mountPage(base);
  try {
    await click(q(app, "more-toggle"));
    await click(q(app, "auto-toggle"));
    assert.ok(q(app, "auto-card"));
    await click(q(app, "more-toggle"));
    gone(q(app, "auto-card"), "收起更多后自动切换面板也不在了");
  } finally { await app.unmount(); }
});
