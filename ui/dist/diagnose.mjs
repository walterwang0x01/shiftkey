import {
  React, h, useState, useEffect,
  api, Btn, Modal,
} from "./core.mjs";

const DIAG_STATUS = {
  ok: ["good", "正常"],
  unstable: ["warn", "不稳"],
  problem: ["bad", "有问题"],
};

// 自检弹窗只读取一次 GET /api/diagnose，每项显示状态和一句处理建议。
function DiagnoseModal(props) {
  const [state, setState] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    api("/diagnose").then((r) => {
      if (!alive) return;
      if (r && Array.isArray(r.items)) setState(r);
      else setError((r && r.msg) || "自检没有返回结果");
    });
    return () => { alive = false; };
  }, []);

  const items = (state && state.items) || [];
  const body = error
    ? h("div", { className: "kf-err" }, error)
    : !state
      ? h("div", { className: "kf-wait" }, "正在检查 kiro-cli、网络、网关和配置目录…")
      : items.length
        ? h("div", null, items.map((item) => {
            const status = DIAG_STATUS[item.status] || ["", "有问题"];
            return h("div", { key: item.key, className: "kf-diag-row", "data-testid": "diagnose-item" },
              h("span", { className: "kf-pill " + status[0] }, status[1]),
              h("div", { className: "kf-diag-text" },
                h("span", { className: "kf-diag-label" }, item.label),
                "：", item.detail,
                h("div", { className: "kf-diag-advice" }, item.advice)));
          }))
        : h("div", { className: "kf-warn" }, "没有拿到检查项");

  return h(Modal, { onClose: props.onClose },
    h("h3", null, "自检"),
    h("p", null, "只检查，不改账号、登录或配置。每项单独限时，一项卡住不会拖住其他项。"),
    body,
    state && typeof state.total_seconds === "number"
      ? h("div", { className: "kf-fine" }, "用时 " + state.total_seconds + " 秒")
      : null,
    error ? null : h("div", { className: "kf-fine" }, "状态：正常 / 不稳 / 有问题。"),
    h("div", { className: "kf-rowend" },
      h(Btn, { solid: true, onClick: props.onClose }, "关闭")));
}

export { DiagnoseModal };
