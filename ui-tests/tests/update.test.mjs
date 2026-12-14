// 更新提示：有新版本时的提示行、展开的命令卡、复制命令、再查一次。
// 接口：GET /update, POST /update/check
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, txt } from "./harness.mjs";

const NEWER = { current: "1.7.0", latest: "1.8.0", newer: true };
const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const toast = (app) => txt(app.container.querySelector(".kf-toast"));

// jsdom 没有剪贴板；给 navigator 临时装一个，用完删掉。
function fakeClipboard(writeText) {
  Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
}
const dropClipboard = () => { delete navigator.clipboard; };

test("没有新版本：不显示更新提示", async () => {
  const app = await mountPage({ "GET /update": { current: "1.8.0", latest: "1.8.0", newer: false } });
  try {
    gone(q(app, "update-line"));
    gone(q(app, "update-card"));
  } finally { await app.unmount(); }
});

test("有新版本：提示行显示版本号；点开显示四条命令（带新版本号）和链接，再点收起", async () => {
  const app = await mountPage({ "GET /update": NEWER });
  try {
    assert.match(txt(q(app, "update-details")), /^有新版本 1\.8\.0（现在是 1\.7\.0） · 怎么更新 ▸/);
    gone(q(app, "update-card"), "默认收起");
    await click(q(app, "update-details"));
    assert.equal(q(app, "update-details").getAttribute("aria-expanded"), "true");
    assert.equal(txt(q(app, "update-commands")), [
      "kirocrew app disable shiftkey",
      "kirocrew app uninstall shiftkey",
      "kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref 1.8.0",
      "kirocrew app enable shiftkey",
    ].join("\n"));
    assert.equal(q(app, "update-link").getAttribute("href"),
      "https://github.com/walterwang0x01/shiftkey/tree/1.8.0");
    assert.match(txt(q(app, "update-card")), /卸载不会删 ~\/\.shiftkey 里的备份。/);
    await click(q(app, "update-details"));
    gone(q(app, "update-card"));
  } finally { await app.unmount(); }
});

test("复制命令成功：把四条命令写进剪贴板，提示已复制", async () => {
  const written = [];
  fakeClipboard((text) => { written.push(text); return Promise.resolve(); });
  const app = await mountPage({ "GET /update": NEWER });
  try {
    await click(q(app, "update-details"));
    await click(q(app, "update-copy"));
    assert.equal(written.length, 1);
    assert.match(written[0], /--ref 1\.8\.0\nkirocrew app enable shiftkey$/);
    assert.equal(toast(app), "已复制更新命令");
  } finally { await app.unmount(); dropClipboard(); }
});

test("复制命令失败：剪贴板拒绝时提示手动选择命令", async () => {
  fakeClipboard(() => Promise.reject(new Error("denied")));
  const app = await mountPage({ "GET /update": NEWER });
  try {
    await click(q(app, "update-details"));
    await click(q(app, "update-copy"));
    assert.equal(toast(app), "复制失败，请手动选择命令");
  } finally { await app.unmount(); dropClipboard(); }
});

test("再查一次成功：后端回已是最新，提示行消失，提示检查完成", async () => {
  const app = await mountPage({
    "GET /update": NEWER,
    "POST /update/check": { ok: true, update: { current: "1.8.0", latest: "1.8.0", newer: false } },
  });
  try {
    await click(q(app, "update-details"));
    await click(q(app, "update-check"));
    assert.equal(app.calls.filter((c) => c.method === "POST" && c.path === "/update/check").length, 1);
    assert.equal(toast(app), "检查完成");
    gone(q(app, "update-line"));
  } finally { await app.unmount(); }
});

test("再查一次失败：提示操作失败，更新卡和版本号保持不变", async () => {
  const app = await mountPage({
    "GET /update": NEWER,
    "POST /update/check": { ok: false, msg: "连不上 GitHub" },
  });
  try {
    await click(q(app, "update-details"));
    await click(q(app, "update-check"));
    assert.equal(toast(app), "操作失败");
    assert.ok(q(app, "update-card"));
    assert.match(txt(q(app, "update-details")), /1\.8\.0/);
  } finally { await app.unmount(); }
});
