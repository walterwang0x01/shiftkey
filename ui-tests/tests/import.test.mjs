import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, type, pickFile } from "./harness.mjs";

async function openImport(app) {
  await click(byText(app.container, "button", "导入"));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "导入弹窗应出现");
  return modal;
}

test("导入成功：选文件、填密码、提交，显示服务端回的结果文字", async () => {
  const app = await mountPage({
    "POST /import": () => ({
      ok: true, msg: "从「backup.skex」导入了 2 个账号", imported: ["alice", "bob"], skipped: [],
    }),
  });
  try {
    const modal = await openImport(app);
    const submit = byText(modal, "button", "导入");
    assert.equal(submit.disabled, true, "没选文件没填密码时提交按钮是灰的");

    await pickFile(modal.querySelector("input[type=file]"), "backup.skex", "FAKE-BYTES");
    await type(modal.querySelector("input[type=password]"), "pw-123");
    assert.equal(byText(modal, "button", "导入").disabled, false);

    await click(byText(modal, "button", "导入"));

    const post = app.calls.find((c) => c.method === "POST" && c.path === "/import");
    assert.ok(post, "应调用 POST /import");
    assert.equal(post.body.password, "pw-123");
    assert.equal(post.body.file_name, "backup.skex");
    assert.equal(Buffer.from(post.body.file_b64, "base64").toString(), "FAKE-BYTES");

    assert.match(app.container.querySelector(".kf-modal").textContent, /从「backup\.skex」导入了 2 个账号/);
    assert.ok(byText(app.container, "button", "好"), "完成后出现「好」按钮");
  } finally {
    await app.unmount();
  }
});

test("导入失败：后端回密码错，弹窗留着并显示错误文字", async () => {
  const app = await mountPage({
    "POST /import": () => ({ ok: false, msg: "密码不对，或者文件被改过" }),
  });
  try {
    const modal = await openImport(app);
    await pickFile(modal.querySelector("input[type=file]"), "bad.skex", "X");
    await type(modal.querySelector("input[type=password]"), "wrong");
    await click(byText(modal, "button", "导入"));

    const err = app.container.querySelector(".kf-modal .kf-err");
    assert.ok(err, "应显示错误区");
    assert.equal(err.textContent, "密码不对，或者文件被改过");
    assert.equal(byText(app.container, "button", "好"), undefined, "失败时不出现完成按钮");
    assert.ok(app.container.querySelector(".kf-modal input[type=password]"), "弹窗仍在，可重试");
  } finally {
    await app.unmount();
  }
});
