import {
  React, h, useState, useEffect, useCallback, useRef,
  CSS, RESTART_NOTICE, api, Btn, fmtSeen,
} from "./core.mjs";
import { LoginModal } from "./login.mjs";
import {
  RegionModal, ExportModal, ImportModal, TextModal, ConfirmModal,
} from "./modals.mjs";
import { DiagnoseModal } from "./diagnose.mjs";
import { regionShort, slotWarning } from "./format.mjs";
import { ReminderLines, CurrentCard, NextCard, CrewLine } from "./cards.mjs";
import { AccountTable } from "./table.mjs";

function Page() {
  const [data, setData] = useState({ accounts: [], current_email: "", current_region: "" });
  const [listed, setListed] = useState(false);
  const [running, setRunning] = useState({ busy: true, reason: "检查中", sessions: [] });
  const [today, setToday] = useState(null);
  const [credits, setCredits] = useState(null);
  const [crew, setCrew] = useState(null);
  const [auto, setAuto] = useState(null);
  const [regionList, setRegionList] = useState({ regions: [], current: "" });
  const [modal, setModal] = useState(null);
  const [menu, setMenu] = useState(null);
  const [toast, setToast] = useState(null);
  const [autoOpen, setAutoOpen] = useState(false);
  const [filter, setFilter] = useState("all");
  const toastTimer = useRef(null);

  const flash = useCallback((text, ok) => {
    setToast({ text, ok });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 5200);
  }, []);

  const refresh = useCallback(() => {
    api("/list").then((d) => { if (d && d.accounts) setData(d); setListed(true); });
    api("/running").then((r) => { if (r && typeof r.busy === "boolean") setRunning(r); });
    api("/usage").then((r) => setToday(r ? r.today : null));
  }, []);
  const loadCredits = useCallback(() => api("/credits").then((r) =>
    setCredits(r && typeof r.available === "boolean" ? r : null)), []);
  const loadCrew = useCallback(() => api("/crew-account").then((r) =>
    setCrew(r && typeof r.available === "boolean" ? r : null)), []);
  const reloadAuto = useCallback(() => api("/auto-switch").then((r) =>
    setAuto(r && typeof r.enabled === "boolean" ? r : null)), []);

  useEffect(() => {
    refresh();
    api("/regions").then((r) => { if (r && r.regions) setRegionList(r); });
    loadCredits();
    loadCrew();
    reloadAuto();
    const t = setInterval(refresh, 8000);
    const w = setInterval(() => { loadCrew(); reloadAuto(); loadCredits(); }, 15000);
    return () => {
      clearInterval(t);
      clearInterval(w);
      if (toastTimer.current) clearTimeout(toastTimer.current);
    };
  }, [refresh, loadCredits, loadCrew, reloadAuto]);

  const poolBusy = !!(auto && auto.pool_refreshing);
  useEffect(() => {
    if (!poolBusy) return undefined;
    const t = setInterval(() => {
      api("/auto-switch").then((r) => {
        if (r && typeof r.enabled === "boolean") setAuto(r);
        if (r && r.pool_refreshing === false) loadCredits();
      });
    }, 2000);
    return () => clearInterval(t);
  }, [poolBusy, loadCredits]);

  const accounts = data.accounts || [];
  const slots = (auto && auto.slots) || [];
  const currentSlot = slots.find((s) => s.current) || null;
  const busy = !!running.busy;
  const last = data.last_switch || {};
  const drift = data.switch_state === "drift";
  const verified = data.switch_state === "ok";
  const crewSameSlot = !!(crew && crew.available && crew.signed_in
    && crew.matches_cli === true && crew.matches_target !== false);

  const act = (path, body, okText) => api(path, body).then((r) => {
    if (r.ok) { flash(okText || r.msg || "完成", true); refresh(); }
    else flash(r.reason ? r.reason + (r.sessions && r.sessions.length
      ? "：" + r.sessions.map((s) => s.title).join("、") : "") : (r.msg || "操作失败"), false);
    return r;
  });

  const afterSwitch = () => { refresh(); reloadAuto(); loadCredits(); loadCrew(); };
  const handleSwitchReply = (r) => {
    if (r.ok) { flash(r.notice || r.msg || RESTART_NOTICE, true); afterSwitch(); }
    else if (r.busy) {
      flash((r.reason || r.msg || "现在不能切换") + ((r.sessions || []).length
        ? "：" + r.sessions.map((s) => s.title).join("、") : ""), false);
      refresh();
    } else flash(r.msg || "切换失败", false);
  };
  const requestSwitch = (slot) => {
    const same = !!(slot.email && data.current_email
      && slot.email.toLowerCase() === data.current_email.toLowerCase());
    const warning = slotWarning(slot);
    setModal({ type: "switch", target: { name: slot.name, arn: slot.arn, same },
      text: "切到「" + slot.name + "」" + regionShort(slot) + "？"
        + (warning ? warning + "。" : ""), confirmNotice: data.confirm_notice || "" });
  };
  const confirmSwitch = () => {
    const target = modal && modal.target;
    if (!target) return;
    setModal(null);
    const payload = target.same ? { arn: target.arn } : { name: target.name, arn: target.arn };
    api(target.same ? "/profile" : "/use-slot", payload).then(handleSwitchReply);
  };

  const openRegions = () => { setMenu(null); setModal({ type: "region" }); };
  const onAction = (type, account) => {
    setMenu(null);
    if (type === "rename") setModal({ type: "rename", name: account.name });
    if (type === "region") setModal({ type: "region" });
    if (type === "save") act("/save", { name: account.name });
    if (type === "relogin") setModal({ type: "login", mode: "relogin",
      name: account.name, region: account.region || "" });
    if (type === "remove") setModal({ type: "remove", name: account.name });
  };

  const toggleAuto = () => api("/auto-switch", { enabled: !(auto && auto.enabled) }).then((r) => {
    flash(r.msg || (r.ok ? "完成" : "操作失败"), !!r.ok);
    if (r.state) setAuto(r.state);
    setTimeout(reloadAuto, 3000);
  });
  const checkAuto = () => api("/auto-switch/check", {}).then((r) => {
    flash(r.msg || "开始检查", !!r.ok);
    setTimeout(reloadAuto, 3000);
  });
  const refreshPool = () => api("/pool/refresh", {}).then((r) => {
    flash(r.msg || (r.ok ? "开始刷新" : "刷新失败"), !!r.ok);
    setTimeout(reloadAuto, 800);
  });

  const autoStatus = {
    ok: ["good", "额度够用"], off: ["", "没打开"], waiting: ["warn", "等空下来再切"],
    switched: ["good", "刚切换过"], all_full: ["bad", "全都快满了"], error: ["bad", "检查出错"],
  };
  const st = auto && autoStatus[auto.status];

  return h(React.Fragment, null,
    h("style", null, CSS),
    h("div", { className: "kf" },
      h("div", { className: "kf-head" },
        h("div", null,
          h("h2", { className: "kf-title" }, "账号"),
          h("div", { className: "kf-sub" }, "管理你的 Kiro 登录，随时切换账号和区域"),
          (verified || drift) ? h("div", { className: "kf-pills" },
            verified ? h("span", { className: "kf-pill good" }, h("span", { className: "kf-dot on" }),
              "切换已生效（" + (last.name || "") + "）") : null,
            drift ? h("span", { className: "kf-pill bad" }, h("span", { className: "kf-dot" }),
              "切换没有生效") : null) : null),
        h(Btn, { solid: true, "data-testid": "login-new",
          onClick: () => setModal({ type: "login", region: regionList.current || data.current_region || "" }) },
          "＋ 登录新账号")),
      h(ReminderLines, { accounts, slots, auto, running, drift,
        onRelogin: (a) => onAction("relogin", a), onAttention: () => setFilter("attention") }),
      h("div", { className: "kf-cards kf-overview" },
        h(CurrentCard, { data, credits, currentSlot, crew: crewSameSlot ? crew : null }),
        h(NextCard, { next: auto && auto.next, enabled: !!(auto && auto.enabled), busy, onSwitch: requestSwitch })),
      crewSameSlot ? null : h(CrewLine, { crew }),
      menu ? h("div", { style: { position: "fixed", inset: 0, zIndex: 25 },
        onClick: () => setMenu(null) }) : null,
      h(AccountTable, { accounts, listed, slots, busy, onSwitch: requestSwitch,
        menu, setMenu, onAction, filter, setFilter,
        auto, today, poolBusy, onRefresh: refreshPool }),
      h("div", { className: "kf-toolbar", "data-testid": "tools" },
        h(Btn, { onClick: () => act("/save", {}) }, "备份当前"),
        h(Btn, { disabled: !data.current_email, onClick: openRegions }, "切换区域"),
        h(Btn, { onClick: () => setModal({ type: "import" }) }, "导入"),
        h(Btn, { onClick: () => setModal({ type: "export" }) }, "导出"),
        h(Btn, { onClick: () => setModal({ type: "diagnose" }), "data-testid": "diagnose-open" }, "自检"),
        h(Btn, { quiet: true, onClick: () => setAutoOpen(!autoOpen), "data-testid": "auto-details",
          "aria-expanded": autoOpen }, "自动切换：" + (auto && auto.enabled ? "开" : "关") + (autoOpen ? " ▾" : " ▸"))),
      autoOpen ? h("section", { className: "kf-card kf-auto", "data-testid": "auto-switch-card" },
        h("div", { className: "kf-auto-head" },
          h("div", { className: "kf-card-label" }, "额度用完自动切换（kiro-cli）",
            st ? h("span", { className: "kf-pill " + st[0] }, st[1]) : null,
            auto && auto.checking ? h("span", { className: "kf-pill" }, "检查中…") : null),
          h("div", { className: "kf-actions" },
            h(Btn, { disabled: !auto || auto.checking, onClick: checkAuto, "data-testid": "auto-check" }, "现在检查一次"),
            h(Btn, { solid: !(auto && auto.enabled), disabled: !auto, onClick: toggleAuto,
              "data-testid": "auto-switch-toggle" }, auto && auto.enabled ? "关掉" : "打开"))),
        h("div", { className: "kf-fine" },
          "打开后每 10 分钟查一次 kiro-cli 的额度，用到 95% 就按列表顺序换到下一个还有额度的账号或区域。终端里开着 kiro-cli 聊天、或 Kiro Crew 有任务在跑时先不切，等空下来再切。定时任务和工作流查不到，不算在内。"),
        h("div", { className: "kf-fine" }, "账号池每个账号、每个区域分开算，后台每 10 分钟读一次，不用切换，也不花额度。"),
        auto && auto.detail ? h("div", { className: auto.status === "error" || auto.status === "all_full" ? "kf-warn" : "kf-fine",
          "data-testid": "auto-result" }, auto.detail + (auto.last_check ? "（" + fmtSeen(auto.last_check) + "）" : "")) : null,
        h("div", { className: "kf-fine", "data-testid": "pool-alert-note" },
          "用到 95%、用完或开始超额时弹系统通知，每格每个周期只提醒一次。"),
        auto && auto.log && auto.log.length
          ? h("div", { className: "kf-autolog", "data-testid": "auto-log" },
              auto.log.slice(0, 5).map((e, i) => h("div", { key: i, className: "kf-fine" }, fmtSeen(e.at) + "  " + e.text)))
          : null) : null,
      h("div", { className: "kf-foot" },
        h("div", null, "切换改的是 kiro-cli 的登录。Kiro Crew 跟着 kiro-cli 时也会一起换，上面的卡片能看到 Crew 现在用的是谁。"),
        h("div", null, "备份在 ", h("code", null, "~/.kiro-switch/accounts/"), "，含登录令牌，请像密码一样保管。"))),

    toast ? h("div", { className: "kf-toast" }, toast.text) : null,
    modal && modal.type === "login"
      ? h(LoginModal, { regions: regionList.regions || [], region: modal.region,
          mode: modal.mode || "add", name: modal.name || "",
          onClose: () => setModal(null), onChanged: refresh, onToast: flash }) : null,
    modal && modal.type === "region"
      ? h(RegionModal, { busy, busyLabel: running.reason || "有任务在运行",
          onClose: () => setModal(null), onChanged: refresh, onToast: flash }) : null,
    modal && modal.type === "export" ? h(ExportModal, { onClose: () => setModal(null) }) : null,
    modal && modal.type === "import"
      ? h(ImportModal, { onClose: () => setModal(null), onChanged: refresh }) : null,
    modal && modal.type === "rename"
      ? h(TextModal, { title: "改名", label: "新名字", initial: modal.name, confirm: "改名",
          onClose: () => setModal(null),
          onSubmit: (v) => api("/rename", { name: modal.name, new_name: v }).then((r) => { if (r.ok) refresh(); return r; }) }) : null,
    modal && modal.type === "remove"
      ? h(ConfirmModal, { title: "删除备份", text: "删除「" + modal.name + "」这份备份？只删备份，不影响当前登录。",
          confirm: "删除", onClose: () => setModal(null),
          onConfirm: () => { setModal(null); act("/remove", { name: modal.name }, "已删除备份「" + modal.name + "」"); } }) : null,
    modal && modal.type === "switch"
      ? h(ConfirmModal, { title: "确认切换", text: modal.text, notice: modal.confirmNotice,
          confirm: "切换", onClose: () => setModal(null), onConfirm: confirmSwitch }) : null,
    modal && modal.type === "diagnose" ? h(DiagnoseModal, { onClose: () => setModal(null) }) : null);
}

export { Page };
