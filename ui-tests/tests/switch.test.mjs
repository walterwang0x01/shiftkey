import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, byText, click, gone, txt } from "./harness.mjs";
import { LIST, POOL, BOB_US_ARN } from "./fixtures.mjs";

const base = { "GET /list": LIST, "GET /pool": POOL };
const slotButton = (app) => app.container.querySelector('[data-slot="bob-us"]');

async function askSwitch(app) {
  await click(slotButton(app));
  const modal = app.container.querySelector(".kf-modal");
  assert.ok(modal, "确认弹窗应出现");
  assert.match(modal.textContent, /切到「bob」美国？/);
  return modal;
}

test("切换成功：点格子、确认，请求带对应账号，提示条显示结果", async () => {
  const app = await mountPage({
    ...base,
    "POST /use-slot": { ok: true, msg: "已切到「bob」美国" },
  });
  try {
    const modal = await askSwitch(app);
    await click(byText(modal, "button", "切换"));
    const post = app.calls.find((c) => c.method === "POST" && c.path === "/use-slot");
    assert.deepEqual(post.body, { name: "bob", arn: BOB_US_ARN });
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已切到「bob」美国");
    gone(app.container.querySelector(".kf-modal"), "确认弹窗已关");
    assert.ok(app.calls.filter((c) => c.path === "/list").length >= 2, "切完重新读列表");
  } finally { await app.unmount(); }
});

test("切换失败：后端回没切成，提示条显示失败原因", async () => {
  const app = await mountPage({
    ...base,
    "POST /use-slot": { ok: false, msg: "没有切成功" },
  });
  try {
    const modal = await askSwitch(app);
    await click(byText(modal, "button", "切换"));
    assert.equal(txt(app.container.querySelector(".kf-toast")), "没有切成功");
  } finally { await app.unmount(); }
});

test("Kiro Crew 在忙：先弹确认，选「仍要切换」后带 force 再发一次", async () => {
  const app = await mountPage({
    ...base,
    "POST /use-slot": (body) => (body.force
      ? { ok: true, msg: "已切到「bob」美国" }
      : { ok: false, busy: true, kind: "running", reason: "Kiro Crew 有任务在运行，等跑完再切",
          sessions: [{ title: "整理周报" }] }),
  });
  try {
    const modal = await askSwitch(app);
    await click(byText(modal, "button", "切换"));
    const crew = app.container.querySelector(".kf-modal");
    assert.match(crew.textContent, /Kiro Crew 里有任务在运行/);
    assert.match(crew.textContent, /在运行的：整理周报。/);
    assert.equal(app.calls.filter((c) => c.path === "/use-slot").length, 1);

    await click(crew.querySelector('[data-testid="crew-confirm-force"]'));
    const posts = app.calls.filter((c) => c.path === "/use-slot");
    assert.equal(posts.length, 2);
    assert.equal(posts[1].body.force, true);
    assert.equal(txt(app.container.querySelector(".kf-toast")), "已切到「bob」美国");
  } finally { await app.unmount(); }
});

test("Kiro Crew 在忙：点「取消」不再发请求", async () => {
  const app = await mountPage({
    ...base,
    "POST /use-slot": { ok: false, busy: true, kind: "running", sessions: [{ title: "整理周报" }] },
  });
  try {
    const modal = await askSwitch(app);
    await click(byText(modal, "button", "切换"));
    await click(app.container.querySelector('[data-testid="crew-confirm-cancel"]'));
    assert.equal(app.calls.filter((c) => c.path === "/use-slot").length, 1);
    gone(app.container.querySelector(".kf-modal"));
  } finally { await app.unmount(); }
});
