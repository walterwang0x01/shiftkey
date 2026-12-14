import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, gone, txt, openMore } from "./harness.mjs";
import { LIST, POOL } from "./fixtures.mjs";

const US = "arn:aws:codewhisperer:us-east-1:111111111111:profile/ALICE";
const EU = "arn:aws:codewhisperer:eu-central-1:111111111111:profile/ALICE";
const PROFILES = { ok: true, profiles: [
  { arn: US, name: "alice", active: true, credits: { used: 100, limit: 1000, seen_at: 1700000000 } },
  { arn: EU, name: "alice", active: false },
] };
const base = { "GET /list": LIST, "GET /pool": POOL, "GET /profiles": PROFILES };

async function openRegion(app) {
  await openMore(app);
  await click(byText(app.container, "button", "切换区域"));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "区域弹窗应出现");
  return modal;
}

test("区域切换成功：列出两个区域，点欧洲，请求带 arn，弹窗关、提示显示", async () => {
  const app = await mountPage({
    ...base,
    "POST /profile": { ok: true, msg: "已切到欧洲。" },
  });
  try {
    const modal = await openRegion(app);
    assert.match(modal.textContent, /美国/);
    assert.match(modal.textContent, /欧洲/);
    assert.match(modal.textContent, /使用中/);
    assert.match(modal.textContent, /还没看到过这个区域的额度/);
    await click(modal.querySelector('[data-testid="region-switch"]'));
    const post = app.calls.find((c) => c.method === "POST" && c.path === "/profile");
    assert.deepEqual(post.body, { arn: EU });
    gone(app.container.querySelector(".kf-modal"));
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已切到欧洲。");
  } finally { await app.unmount(); }
});

test("区域切换失败：弹窗留着，显示后端的失败原因", async () => {
  const app = await mountPage({
    ...base,
    "POST /profile": { ok: false, msg: "切换失败" },
  });
  try {
    const modal = await openRegion(app);
    await click(modal.querySelector('[data-testid="region-switch"]'));
    assert.equal(txt(app.container.querySelector(".kf-modal .kf-err")), "切换失败");
    assert.ok(app.container.querySelector('.kf-modal [data-testid="region-switch"]'), "弹窗还在，可重试");
  } finally { await app.unmount(); }
});

test("区域读不到：显示读不到的提示，没有切换按钮", async () => {
  const app = await mountPage({
    ...base,
    "GET /profiles": { ok: false, profiles: [], msg: "读不到区域" },
  });
  try {
    const modal = await openRegion(app);
    assert.equal(txt(modal.querySelector(".kf-err")), "读不到区域");
    gone(modal.querySelector('[data-testid="region-switch"]'));
  } finally { await app.unmount(); }
});

test("区域切换时 Kiro Crew 在忙：弹出仍要切换确认，再发时带 force", async () => {
  const app = await mountPage({
    ...base,
    "POST /profile": (body) => (body.force
      ? { ok: true, msg: "已切到欧洲。" }
      : { ok: false, busy: true, kind: "unseen" }),
  });
  try {
    const modal = await openRegion(app);
    await click(modal.querySelector('[data-testid="region-switch"]'));
    await click(app.container.querySelector('[data-testid="crew-confirm-force"]'));
    const posts = app.calls.filter((c) => c.path === "/profile" && c.method === "POST");
    assert.equal(posts.length, 2);
    assert.deepEqual(posts[1].body, { arn: EU, force: true });
  } finally { await app.unmount(); }
});
