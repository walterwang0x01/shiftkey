import {
  React, h, useState, useEffect,
  api, Btn, Modal, modalTitle,
} from "./core.mjs";
import { t } from "./i18n.mjs";

const DIAG_STATUS = {
  ok: ["good", () => t("dg.ok")],
  unstable: ["warn", () => t("dg.unstable")],
  problem: ["bad", () => t("dg.problem")],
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
      else setError((r && r.msg) || t("dg.no_result"));
    });
    return () => { alive = false; };
  }, []);

  const items = (state && state.items) || [];
  const body = error
    ? h("div", { className: "kf-err" }, error)
    : !state
      ? h("div", { className: "kf-wait" }, t("dg.checking"))
      : items.length
        ? h("div", null, items.map((item) => {
            const status = DIAG_STATUS[item.status] || ["", () => t("dg.problem")];
            return h("div", { key: item.key, className: "kf-diag-row", "data-testid": "diagnose-item" },
              h("span", { className: "kf-pill " + status[0] }, status[1]()),
              h("div", { className: "kf-diag-text" },
                h("span", { className: "kf-diag-label" }, item.label),
                t("p100"), item.detail,
                h("div", { className: "kf-diag-advice" }, item.advice)));
          }))
        : h("div", { className: "kf-warn" }, t("dg.no_items"));

  return h(Modal, { onClose: props.onClose },
    modalTitle("pulse", "accent", t("dg.title")),
    h("p", null, t("dg.intro")),
    body,
    state && typeof state.total_seconds === "number"
      ? h("div", { className: "kf-fine" }, t("dg.elapsed", { seconds: state.total_seconds }))
      : null,
    error ? null : h("div", { className: "kf-fine" }, t("dg.legend")),
    h("div", { className: "kf-rowend" },
      h(Btn, { solid: true, onClick: props.onClose }, t("lg199"))));
}

export { DiagnoseModal };
