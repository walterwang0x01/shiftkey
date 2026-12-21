// 手动切换碰上 Kiro Crew 在忙：先把在跑的东西列出来，问一句「仍要切换」。
// 标题只在这里显示，关掉就丢；请求由 page.mjs 带上 force: true 再发一次。
import { h, Btn, Ico, Modal, modalTitle } from "./core.mjs";
import { t } from "./i18n.mjs";

function titlesOf(reply) {
  return (reply.sessions || []).map((s) => s.title).join(t("p101"));
}

function bodyFor(reply) {
  const kind = (reply && reply.kind) || "";
  if (kind === "running") {
    let text = t("crew.running_body", { titles: titlesOf(reply) });
    if (Number(reply.more) > 0) text += t("crew.more", { count: reply.more });
    return text;
  }
  if (kind === "subagents") return t("crew.subagents_body", { count: reply.running || 0 });
  if (kind === "unseen") return t("crew.unseen_body");
  return t("crew.unreadable_body", { reason: (reply && reply.reason) || "" });
}

function titleFor(kind) {
  if (kind === "running" || kind === "subagents") return t("crew.busy_title");
  if (kind === "unseen") return t("crew.unseen_title");
  return t("crew.unreadable_title");
}

function CrewConfirm(props) {
  const reply = props.reply || {};
  return h(Modal, { onClose: props.onCancel },
    modalTitle("alert", "warn", titleFor(reply.kind || "")),
    h("p", null, bodyFor(reply)),
    h("div", { className: "kf-callout" }, h(Ico, { n: "info", s: 14 }), t("core145")),
    h("div", { className: "kf-rowend" },
      h(Btn, { onClick: props.onCancel, "data-testid": "crew-confirm-cancel" },
        t("crew.cancel")),
      h(Btn, { solid: true, onClick: props.onForce, "data-testid": "crew-confirm-force" },
        t("crew.force"))));
}

export { CrewConfirm, bodyFor, titleFor };