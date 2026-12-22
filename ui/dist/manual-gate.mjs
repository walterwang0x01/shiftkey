// 手动切换的门禁：勾上后，现在这号的用量低于切换线时，手动切换也会被挡住。
// 开关存设置里的 manual_switch_gate；关着（默认）时和以前一样，随时能切。
import { t } from "./i18n.mjs";
import { h } from "./core.mjs";
import { AmountLine } from "./amount-line.mjs";

function ManualSwitchGate(props) {
  const { cfg, save, slots } = props;
  const on = !!(cfg && cfg.manual_switch_gate);
  return h("div", { className: "kf-fine", style: { marginTop: "8px" } },
    h("label", { className: "kf-order-skip" },
      h("input", { type: "checkbox", checked: on,
        onChange: () => save({ manual_switch_gate: !on }, t("manual_gate.saved")),
        "data-testid": "manual-switch-gate" }),
      t("manual_gate.label")),
    h("div", { className: "kf-fine" }, t("manual_gate.note")),
    h(AmountLine, { cfg, save, slots }));
}

export { ManualSwitchGate };