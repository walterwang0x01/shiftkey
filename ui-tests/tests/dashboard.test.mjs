// 仪表盘风：额度环形进度、按钮行「更多」折叠。只测外观结构，行为在别的文件里。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, txt, byText } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const base = { "GET /list": LIST, "GET /pool": POOL };
const HIDDEN = ["usage-export-open", "diagnose-open", "auto-toggle", "alerts-toggle"];

test("现在卡：环形进度按已用百分比画，中间文字和从前一样", async () => {
  const app = await mountPage(base);
  try {
    const card = q(app, "current-card");
    const ring = card.querySelector(".kf-ring");
    assert.equal(ring.getAttribute("role"), "progressbar");
    assert.equal(ring.getAttribute("aria-valuenow"), "10");
    assert.ok(ring.contains(q(app, "current-remaining")), "剩余额度在环中间");
    assert.equal(txt(q(app, "current-remaining")), "剩 900 / 1,000");
    const fill = ring.querySelector(".kf-ring-fill");
    const len = 2 * Math.PI * 46;
    assert.ok(Math.abs(Number(fill.getAttribute("stroke-dashoffset")) - len * 0.9) < 0.01,
      "已用 10%：环只填 10%");
    assert.ok(q(app, "current-meta"), "原有读数说明还在");
  } finally { await app.unmount(); }
});

test("下一个卡：有下一个账号时环和「切过去」都在", async () => {
  const next = POOL.slots[1];
  const app = await mountPage({ ...base, "GET /pool": { ...POOL, next } });
  try {
    const bar = q(app, "next-bar");
    assert.equal(bar.getAttribute("aria-valuenow"), "20");
    assert.ok(bar.contains(q(app, "next-remaining")));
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
