// 手动切换门禁的勾选框：显示、能勾、勾一下发 POST /settings 存 manual_switch_gate。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, openMore, txt } from "./harness.mjs";
import { SETTINGS } from "./fixtures-settings.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const posts = (app, path) => app.calls.filter((c) => c.method === "POST" && c.path === path);
const toast = (app) => txt(app.container.querySelector(".kf-toast"));

async function openAuto(app) {
  await openMore(app);
  await click(q(app, "auto-toggle"));
  assert.ok(q(app, "auto-card"), "自动切换卡应展开");
}

test("手动切换门禁：勾选框在自动切换卡里，勾上发 true、再点发 false", async () => {
  let n = 0;
  const app = await mountPage({
    "GET /settings": SETTINGS,
    "POST /settings": () => (n++ === 0
      ? { ok: true, msg: "已保存", settings: { ...SETTINGS, manual_switch_gate: true } }
      : { ok: true, msg: "已保存", settings: { ...SETTINGS, manual_switch_gate: false } }),
  });
  try {
    await openAuto(app);
    const gate = q(app, "manual-switch-gate");
    assert.ok(gate, "勾选框应在自动切换卡里");
    assert.equal(gate.checked, false, "默认不勾");
    assert.match(txt(q(app, "auto-card")), /低于切换线时不手动切/);
    assert.match(txt(q(app, "auto-card")), /低于切换线时，手动切换也会被挡住/);

    await click(gate);
    assert.deepEqual(posts(app, "/settings")[0].body, { manual_switch_gate: true });
    assert.equal(toast(app), "已保存");
    assert.equal(q(app, "manual-switch-gate").checked, true, "保存后勾上");

    await click(q(app, "manual-switch-gate"));
    assert.deepEqual(posts(app, "/settings")[1].body, { manual_switch_gate: false });
    assert.equal(q(app, "manual-switch-gate").checked, false, "再点一下取消");
  } finally { await app.unmount(); }
});