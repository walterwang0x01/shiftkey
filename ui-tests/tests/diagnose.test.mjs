// 自检弹窗：打开时读一次 GET /diagnose，每项显示状态、说明和建议。
import { test } from "node:test";
import assert from "node:assert/strict";
import { mountPage, click, gone, txt, openMore } from "./harness.mjs";

const q = (app, id) => app.container.querySelector(`[data-testid="${id}"]`);
const modalOf = (app) => app.container.querySelector(".kf-modal");

const REPORT = {
  total_seconds: 3,
  items: [
    { key: "cli", label: "kiro-cli 命令", status: "ok", detail: "找得到，版本 1.2.3", advice: "不用处理。" },
    { key: "net", label: "Kiro 接口连接", status: "unstable", detail: "美国 Kiro 服务器：3 次通 2 次，平均 1.2 秒",
      advice: "网络不太稳，过一会再自检一次。" },
    { key: "login", label: "kiro-cli 登录", status: "problem", detail: "没登录，或登录已过期",
      advice: "在终端跑 kiro-cli login" },
  ],
};

test("自检成功：三项各显示对应状态标签、说明、建议，并显示用时", async () => {
  const app = await mountPage({ "GET /diagnose": REPORT });
  try {
    await openMore(app);
    await click(q(app, "diagnose-open"));
    const modal = modalOf(app);
    assert.ok(modal, "自检弹窗应出现");
    assert.match(txt(modal), /^自检/);
    const rows = [...modal.querySelectorAll('[data-testid="diagnose-item"]')];
    assert.equal(rows.length, 3);
    const pill = (row) => row.querySelector(".kf-pill");
    assert.equal(txt(pill(rows[0])), "正常");
    assert.ok(pill(rows[0]).classList.contains("good"));
    assert.equal(txt(pill(rows[1])), "不稳");
    assert.ok(pill(rows[1]).classList.contains("warn"));
    assert.equal(txt(pill(rows[2])), "有问题");
    assert.ok(pill(rows[2]).classList.contains("bad"));
    assert.match(txt(rows[0]), /kiro-cli 命令：找得到，版本 1\.2\.3不用处理。/);
    assert.match(txt(rows[2].querySelector(".kf-diag-advice")), /kiro-cli login/);
    assert.match(txt(modal), /用时 3 秒/);
    assert.equal(app.calls.filter((c) => c.path === "/diagnose").length, 1, "只读一次");
  } finally { await app.unmount(); }
});

test("自检出错：后端回错误文字，弹窗显示它，不显示检查项和图例", async () => {
  const app = await mountPage({ "GET /diagnose": { ok: false, msg: "自检没有返回结果" } });
  try {
    await openMore(app);
    await click(q(app, "diagnose-open"));
    assert.equal(txt(modalOf(app).querySelector(".kf-err")), "自检没有返回结果");
    gone(modalOf(app).querySelector('[data-testid="diagnose-item"]'));
    assert.doesNotMatch(txt(modalOf(app)), /状态：正常/);
  } finally { await app.unmount(); }
});

test("自检没有检查项：显示「没有拿到检查项」", async () => {
  const app = await mountPage({ "GET /diagnose": { items: [], total_seconds: 0 } });
  try {
    await openMore(app);
    await click(q(app, "diagnose-open"));
    assert.equal(txt(modalOf(app).querySelector(".kf-warn")), "没有拿到检查项");
  } finally { await app.unmount(); }
});

test("自检里的未知状态按「有问题」显示；点关闭收起弹窗", async () => {
  const app = await mountPage({ "GET /diagnose": { items: [
    { key: "x", label: "某项", status: "weird", detail: "不认识", advice: "再试" }] } });
  try {
    await openMore(app);
    await click(q(app, "diagnose-open"));
    const pill = modalOf(app).querySelector('[data-testid="diagnose-item"] .kf-pill');
    assert.equal(txt(pill), "有问题");
    await click([...modalOf(app).querySelectorAll("button")].find((b) => b.textContent === "关闭"));
    gone(modalOf(app));
  } finally { await app.unmount(); }
});
