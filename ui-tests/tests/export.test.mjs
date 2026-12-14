import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, type, gone, txt } from "./harness.mjs";

async function openExport(app) {
  await click(byText(app.container, "button", "导出"));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "导出弹窗应出现");
  return modal;
}

test("导出成功：填密码提交，显示字节数和文件路径", async () => {
  const app = await mountPage({
    "POST /export": { ok: true, path: "/Users/me/Downloads/shiftkey-1.skex", size: 2048,
      msg: "已导出到 /Users/me/Downloads/shiftkey-1.skex" },
  });
  try {
    const modal = await openExport(app);
    assert.equal(byText(modal, "button", "导出").disabled, true, "没填密码时提交是灰的");
    await type(modal.querySelector("input[type=password]"), "pw-123");
    await click(byText(modal, "button", "导出"));

    const post = app.calls.find((c) => c.method === "POST" && c.path === "/export");
    assert.deepEqual(post.body, { password: "pw-123" });
    const text = txt(app.container.querySelector(".kf-modal"));
    assert.match(text, /已导出 2048 字节。文件路径：/);
    assert.equal(txt(app.container.querySelector(".kf-modal .kf-raw")),
      "/Users/me/Downloads/shiftkey-1.skex");
  } finally { await app.unmount(); }
});

test("导出失败：后端回错误，弹窗留着并显示错误文字", async () => {
  const app = await mountPage({
    "POST /export": { ok: false, msg: "请先输入密码" },
  });
  try {
    const modal = await openExport(app);
    await type(modal.querySelector("input[type=password]"), "x");
    await click(byText(modal, "button", "导出"));
    assert.equal(txt(app.container.querySelector(".kf-modal .kf-err")), "请先输入密码");
    gone(app.container.querySelector(".kf-modal .kf-raw"));
  } finally { await app.unmount(); }
});
