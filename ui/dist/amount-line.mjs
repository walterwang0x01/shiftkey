// 固定用量切换线：已用量到这个数才切（设置里的 threshold_amount）。
// 空 = 关闭（照旧按百分比）；正整数 1 到 1000000 = 已用量 >= 它才切。
import { t } from "./i18n.mjs";
import { h, Btn, useState, useEffect } from "./core.mjs";

const AMOUNT_RE = /^[0-9]{1,7}$/;

function AmountLine(props) {
  const { cfg, save } = props;
  const saved = cfg && cfg.threshold_amount ? String(cfg.threshold_amount) : "";
  const [draft, setDraft] = useState(saved);
  const [err, setErr] = useState("");
  useEffect(() => { setDraft(saved); }, [saved]);
  const send = () => {
    const text = draft.trim();
    const value = text === "" ? null : (AMOUNT_RE.test(text) ? Number(text) : NaN);
    if (value !== null && !(value >= 1 && value <= 1000000)) {
      setErr(t("amount_line.bad"));
      return;
    }
    setErr("");
    save({ threshold_amount: value }, t("amount_line.saved"));
  };
  return h("div", { className: "kf-fine", style: { marginTop: "8px" } },
    h("label", { className: "kf-order-skip" }, t("amount_line.label"),
      h("input", { className: "kf-input", value: draft, inputMode: "numeric", maxLength: 7,
        style: { width: "110px", marginLeft: "8px" }, placeholder: t("amount_line.off"),
        onChange: (e) => setDraft(e.target.value),
        onKeyDown: (e) => { if (e.key === "Enter") send(); },
        "data-testid": "amount-line-input" }),
      h(Btn, { onClick: send, "data-testid": "amount-line-save" }, t("amount_line.save"))),
    err ? h("div", { className: "kf-err", "data-testid": "amount-line-error" }, err) : null,
    h("div", { className: "kf-fine" }, t("amount_line.note")));
}

export { AmountLine };
