// 自动切换挑下一格的两种选法：按列表顺序（默认），或剩余额度最多的那一格先。
import { t } from "./i18n.mjs";
import { h } from "./core.mjs";

function PickMode({ pick, onPick }) {
  const current = pick === "most" ? "most" : "order";
  const option = (value, labelKey, testid) => h("label", { className: "kf-pick-option" },
    h("input", { type: "radio", name: "pick-mode", value,
      checked: current === value, onChange: () => onPick(value),
      "data-testid": testid }),
    h("span", { className: "kf-pick-text" }, t(labelKey)));
  return h("div", { className: "kf-fine kf-pick", "data-testid": "pick-mode" },
    h("div", { className: "kf-pick-label" }, t("pick.label")),
    option("order", "pick.order", "pick-order"),
    option("most", "pick.most", "pick-most"));
}

export { PickMode };
