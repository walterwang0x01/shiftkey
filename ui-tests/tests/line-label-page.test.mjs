// 整页：固定用量线从 poolView / settings 一路传到卡片、预测和设置页说明。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, txt, openMore } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const est = (extra) => ({ status: "estimate", estimate_at: 1900000000, seconds_remaining: 7200,
  window_hours: 2, line: 95, ...extra });

const pool = (amount) => ({
  ...POOL, threshold: 95, force_line: 98, enabled: true, switch_amount: amount,
  next: { ...POOL.slots[1], switch_at: 95 },
  slots: POOL.slots.map((s) => (s.current ? { ...s, prediction: est(amount ? { amount } : {}) } : s)),
});
const mount = (amount) => mountPage({
  "GET /list": LIST, "GET /pool": pool(amount),
  "GET /settings": { ...SETTINGS, threshold_amount: amount || null },
});

test("设了固定用量线：卡片、预测、设置页说明都按用量说", async () => {
  const app = await mount(10000);
  try {
    assert.match(txt(q(app, "next-card")), /自动切换开着，用到 10,000 会切到这里/);
    assert.match(txt(q(app, "current-prediction")), /用到 10,000（还有/);
    assert.ok(!/95%/.test(txt(q(app, "current-prediction"))), "预测不写 95%");
    await openMore(app);
    await click(q(app, "auto-toggle"));
    assert.match(txt(q(app, "auto-card")), /已用量到 10,000 时，先等终端里的 kiro-cli 聊天关掉/);
  } finally { await app.unmount(); }
});

test("没设固定用量线：卡片、预测、设置页说明保持百分比原文", async () => {
  const app = await mount(null);
  try {
    assert.match(txt(q(app, "next-card")), /自动切换开着，到 95% 会切到这里/);
    assert.match(txt(q(app, "current-prediction")), /到 95%（还有/);
    await openMore(app);
    await click(q(app, "auto-toggle"));
    assert.match(txt(q(app, "auto-card")), /用到 95% 时，先等终端里的 kiro-cli 聊天关掉/);
  } finally { await app.unmount(); }
});
