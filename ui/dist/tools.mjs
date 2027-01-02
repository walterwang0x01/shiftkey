import { t } from "./i18n.mjs";
import { React, h, Btn } from "./core.mjs";

// 按钮行里能放的 8 个工具，顺序固定；勾上的常驻显示，没勾的收进「更多」。
export const TOOL_IDS = ["save", "import", "export", "regions", "usage-export", "diagnose", "auto", "alerts", "bridge"];
export const DEFAULT_PINNED = ["save", "import", "export"];

const LABELS = {
  save: "p039", import: "p041", export: "p042", regions: "p040",
  "usage-export": "usage_export.open", diagnose: "p043", auto: "tools.pin_auto", alerts: "xp06",
  bridge: "bridge.open",
};

export function pinnedOf(cfg) {
  const p = cfg && cfg.pinned_tools;
  return Array.isArray(p) ? p : DEFAULT_PINNED;
}

// tools：{ id: 按钮元素 }。没有收进「更多」的工具时，不画「更多」按钮。
export function ToolBar({ pinned, tools, moreOpen, onMore, extra }) {
  const shown = TOOL_IDS.filter((id) => pinned.includes(id));
  const rest = TOOL_IDS.filter((id) => !pinned.includes(id));
  return h(React.Fragment, null,
    h("div", { className: "kf-toolbar", "data-testid": "tools" },
      shown.map((id) => tools[id]),
      rest.length ? h(Btn, { quiet: true, onClick: onMore, "data-testid": "more-toggle",
        "aria-expanded": moreOpen }, t("tools.more") + (moreOpen ? t("xp16") : t("xp17"))) : null),
    rest.length && moreOpen
      ? h("div", { className: "kf-toolbar kf-more", "data-testid": "more-tools" },
          rest.map((id) => tools[id]), extra)
      : null);
}

export function PinPanel({ pinned, save }) {
  const toggle = (id) => save({ pinned_tools: TOOL_IDS.filter((x) => (x === id) !== pinned.includes(x)) });
  return h("section", { className: "kf-card", "data-testid": "pin-panel" },
    h("div", { className: "kf-card-label" }, t("tools.customize_title")),
    h("div", { className: "kf-fine" }, t("tools.customize_hint")),
    TOOL_IDS.map((id) => h("div", { key: id, className: "kf-fine" },
      h("label", { className: "kf-order-skip" },
        h("input", { type: "checkbox", checked: pinned.includes(id), onChange: () => toggle(id),
          "data-testid": "pin-" + id }),
        t(LABELS[id])))));
}
