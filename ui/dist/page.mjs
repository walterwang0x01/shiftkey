import { t, applyLanguage } from "./i18n.mjs";
import {
  React, h, useState, useEffect, useCallback, useRef,
  CSS, RESTART_NOTICE, api, Btn, Ico, fmtSeen, fmtN,
} from "./core.mjs";
import { LoginModal } from "./login.mjs";
import {
  RegionModal, ExportModal, UsageExportModal, ImportModal, TextModal, ConfirmModal,
} from "./modals.mjs";
import { DiagnoseModal } from "./diagnose.mjs";
import { CrewConfirm } from "./crew-confirm.mjs";
import { regionShort, slotWarning, poolReady } from "./format.mjs";
import { ReminderLines, CurrentCard, NextCard, CrewLine } from "./cards.mjs";
import { AccountTable } from "./table.mjs";
import { PickMode } from "./pick.mjs";
import { OrderList } from "./order-list.mjs";
import { NoteModal } from "./note.mjs";
import { CurveModal } from "./curve.mjs";
import { ToolBar, PinPanel, pinnedOf } from "./tools.mjs"; import { ManualSwitchGate } from "./manual-gate.mjs";

function Page() {
  const [data, setData] = useState({ accounts: [], current_email: "", current_region: "" });
  const [listed, setListed] = useState(false);
  const [listError, setListError] = useState(false);   // /list 没回账号：只影响显示，下一轮 8 秒会自己再试
  const [running, setRunning] = useState({ busy: true, checking: true, reason: t("p001"), sessions: [] });
  const [today, setToday] = useState(null);
  const [credits, setCredits] = useState(null);
  const [crew, setCrew] = useState(null);
  const [poolView, setPoolView] = useState(null);
  const [cfg, setCfg] = useState(null);
  const [thresholdDraft, setThresholdDraft] = useState("");
  const [feishuWebhook, setFeishuWebhook] = useState("");
  const [feishuSecret, setFeishuSecret] = useState("");
  const [updateInfo, setUpdateInfo] = useState(null);
  const [updateOpen, setUpdateOpen] = useState(false);
  const [regionList, setRegionList] = useState({ regions: [], current: "" });
  const [modal, setModal] = useState(null);
  const [menu, setMenu] = useState(null);
  const [toast, setToast] = useState(null);
  const [alertsOpen, setAlertsOpen] = useState(false);
  const [autoOpen, setAutoOpen] = useState(false);
  const [pinOpen, setPinOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);   // 按钮行「更多」：只管折叠显示，不碰后端
  const [filter, setFilter] = useState("all");
  const [working, setWorking] = useState(false);   // 一次切换正在进行：只有这时按钮才变灰
  const [langTick, setLangTick] = useState(0);   // 只用来在 lang 变化时触发重渲染
  const toastTimer = useRef(null);

  const flash = useCallback((text, ok) => {
    setToast({ text, ok });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 5200);
  }, []);

  const refresh = useCallback(() => {
    api("/list").then((d) => { if (d && d.accounts) setData(d); setListError(!(d && d.accounts)); setListed(true); });
    api("/running").then((r) => { if (r && typeof r.busy === "boolean") setRunning(r); });
    api("/usage").then((r) => setToday(r ? r.today : null));
  }, []);
  const loadCredits = useCallback(() => api("/credits").then((r) =>
    setCredits(r && typeof r.available === "boolean" ? r : null)), []);
  const loadCrew = useCallback(() => api("/crew-account").then((r) =>
    setCrew(r && typeof r.available === "boolean" ? r : null)), []);
  const reloadPoolView = useCallback(() => api("/pool").then((r) =>
    setPoolView(poolReady(r) ? r : null)), []);
  // 页面语言：按设置里的 language 算出 zh/en，再告诉后台（后台的回复和提醒跟着它）。
  const loadSettings = useCallback(() => api("/settings").then((r) => {
    setCfg(r && typeof r.threshold === "number" ? r : null);
    if (r && typeof r.threshold === "number") {
      const pageLang = applyLanguage(r.language);
      if (r.ui_lang !== pageLang) api("/settings", { ui_lang: pageLang });
    }
  }), []);
  const loadUpdate = useCallback(() => api("/update").then((r) =>
    setUpdateInfo(r && typeof r.current === "string" ? r : null)), []);

  useEffect(() => {
    refresh();
    api("/regions").then((r) => { if (r && r.regions) setRegionList(r); });
    loadCredits();
    loadCrew();
    reloadPoolView();
    loadSettings();
    loadUpdate();
    const t = setInterval(refresh, 8000);
    const w = setInterval(() => { loadCrew(); reloadPoolView(); loadCredits(); }, 15000);
    return () => {
      clearInterval(t);
      clearInterval(w);
      if (toastTimer.current) clearTimeout(toastTimer.current);
    };
  }, [refresh, loadCredits, loadCrew, reloadPoolView, loadSettings, loadUpdate]);

  // 设置加载好或改完后，同步切换线输入框的草稿
  useEffect(() => {
    if (cfg && typeof cfg.threshold === "number") setThresholdDraft(String(cfg.threshold));
  }, [cfg]);

  // Kiro Crew 的网页一开始是 <html lang="en">，它自己的语言包加载完才改成 zh-CN 这类。
  // lang 一变就重渲染一遍（langTick），再按设置对一次 ui_lang。只观察，不改 DOM；
  // 没有 MutationObserver 或 document 的环境直接跳过。
  useEffect(() => {
    if (typeof document === "undefined" || typeof MutationObserver === "undefined") return undefined;
    const observer = new MutationObserver(() => { setLangTick((n) => n + 1); loadSettings(); });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
    return () => observer.disconnect();
  }, [loadSettings]);

  const poolBusy = !!(poolView && poolView.pool_refreshing);
  useEffect(() => {
    if (!poolBusy) return undefined;
    const t = setInterval(() => {
      api("/pool").then((r) => {
        if (poolReady(r)) setPoolView(r);
        if (r && r.pool_refreshing === false) loadCredits();
      });
    }, 2000);
    return () => clearInterval(t);
  }, [poolBusy, loadCredits]);

  const accounts = data.accounts || [];
  const slots = (poolView && poolView.slots) || [];
  const currentSlot = slots.find((s) => s.current) || null;
  // 切换按钮不再因为 Crew 在忙变灰：忙也先问一句「仍要切换」。只有正在切时才灰。
  const switching = working;
  const last = data.last_switch || {};
  const drift = data.switch_state === "drift";
  const verified = data.switch_state === "ok";
  const crewSameSlot = !!(crew && crew.available && crew.signed_in
    && crew.matches_cli === true && crew.matches_target !== false);

  const act = (path, body, okText) => api(path, body).then((r) => {
    if (r.ok) { flash(okText || r.msg || t("p002"), true); refresh(); }
    else flash(r.reason ? r.reason + (r.sessions && r.sessions.length
      ? t("p100") + r.sessions.map((s) => s.title).join(t("p101")) : "") : (r.msg || t("p003")), false);
    return r;
  });

  const afterSwitch = () => { refresh(); reloadPoolView(); loadCredits(); loadCrew(); };
  const handleSwitchReply = (r) => {
    if (r.ok) { flash(r.notice || r.msg || RESTART_NOTICE, true); afterSwitch(); }
    else if (r.busy) {
      flash((r.reason || r.msg || t("p004")) + ((r.sessions || []).length
        ? t("p100") + r.sessions.map((s) => s.title).join(t("p101")) : ""), false);
      refresh();
    } else flash(r.msg || t("p005"), false);
  };
  const requestSwitch = (slot) => {
    const same = !!(slot.email && data.current_email
      && slot.email.toLowerCase() === data.current_email.toLowerCase());
    const warning = slotWarning(slot);
    setModal({ type: "switch", target: { name: slot.name, arn: slot.arn, same },
      text: t("xp01", { name: slot.name, region: regionShort(slot) })
        + (warning ? warning + t("p102") : ""), confirmNotice: data.confirm_notice || "" });
  };
  // 切换请求：409 带 kind 时先弹确认框，问过再带 force 发一次
  const askCrew = (path, payload, reply) => setModal({ type: "crew", path, payload, reply });
  const sendSwitch = (path, payload) => {
    setWorking(true);
    return api(path, payload).then((r) => {
      setWorking(false);
      if (!r.ok && r.busy && r.kind) askCrew(path, payload, r);
      else handleSwitchReply(r);
      return r;
    });
  };
  const confirmSwitch = () => {
    const target = modal && modal.target;
    if (!target) return;
    setModal(null);
    const payload = target.same ? { arn: target.arn } : { name: target.name, arn: target.arn };
    sendSwitch(target.same ? "/profile" : "/use-slot", payload);
  };
  const forceSwitch = () => {
    const asked = modal;
    if (!asked) return;
    setModal(null);
    sendSwitch(asked.path, Object.assign({}, asked.payload, { force: true }));
  };

  const saveCurrent = () => act("/save", {});
  const openLogin = () => setModal({ type: "login", region: regionList.current || data.current_region || "" });
  const openRegions = () => { setMenu(null); setModal({ type: "region" }); };
  const onAction = (type, account) => {
    setMenu(null);
    if (type === "rename") setModal({ type: "rename", name: account.name });
    if (type === "note") setModal({ type: "note", name: account.name, note: account.note || "" });
    if (type === "curve") setModal({ type: "curve", name: account.name });
    if (type === "region") setModal({ type: "region" });
    if (type === "save") act("/save", { name: account.name });
    if (type === "relogin") setModal({ type: "login", mode: "relogin",
      name: account.name, region: account.region || "" });
    if (type === "remove") setModal({ type: "remove", name: account.name }); if (type === "hide") { const hd = (cfg && cfg.hidden) || []; saveSettings({ hidden: hd.includes(account.name) ? hd.filter((n) => n !== account.name) : [...hd, account.name] }); }
  };

  const toggleAuto = () => api("/auto-switch", { enabled: !(poolView && poolView.enabled) })
    .then((r) => {
      flash(r.msg || (r.ok ? t("p006") : t("p007")), !!r.ok);
      if (r.state) setPoolView(r);
      setTimeout(reloadPoolView, 3000);
    });
  const checkAuto = () => api("/auto-switch/check", {}).then((r) => {
    flash(r.msg || t("p008"), !!r.ok);
    setTimeout(reloadPoolView, 3000);
  });
  const saveSettings = (patch, okText) => api("/settings", patch).then((r) => {
    flash(r.msg && r.ok ? (okText || r.msg) : (r.msg || t("p009")), !!r.ok);
    if (r.settings) setCfg(r.settings);
    if (r.ok && ("language" in patch || "ui_lang" in patch)) {
      const saved = r.settings || {};
      const pageLang = applyLanguage(patch.language !== undefined ? patch.language : saved.language);
      if (saved.ui_lang !== pageLang) api("/settings", { ui_lang: pageLang });
    }
    reloadPoolView();
    return r;
  });
  const changeLanguage = (value) => saveSettings({ language: value }, t("p013"));
  const saveThreshold = () => {
    const value = Number(thresholdDraft);
    if (!Number.isInteger(value) || value < 10 || value > 99) {
      flash(t("p010"), false);
      return;
    }
    saveSettings({ threshold: value }, t("p011"));
  };
  // 自动切换的说明：切换线在强切线之前时先等空下来；到了强切线就不等了。
  // 强切线由后台给（poolView.force_line），页面不再写死一个数。
  const autoRuleText = () => {
    const line = (poolView && poolView.threshold) || 95; const force = (poolView && poolView.force_line) || line;
    const amount = cfg && cfg.threshold_amount; const most = !!(cfg && cfg.pick === "most"); // 设了固定用量线：按用量说
    const params = { line: String(line), force: String(force), amount: amount ? fmtN(amount) : "" };
    if (amount) return t(most ? "auto_switch.rule_most_amount" : "auto_switch.rule_amount", params);
    if (most) return line < force ? t("auto_switch.rule_most", params) : t("auto_switch.rule_direct_most", params);
    return line < force ? t("auto_switch.rule", params) : t("auto_switch.rule_direct", params);
  };
  // 顺序列表：order 里的排前面（按 order 的顺序），其余按池子顺序接在后面；跳过的也显示（勾着）
  const allSlots = (poolView && poolView.slots) || [];
  const orderKeys = (cfg && cfg.order) || [];
  const skipKeys = (cfg && cfg.skip) || [];
  const saveFeishu = () => api("/settings/feishu",
    { webhook: feishuWebhook, secret: feishuSecret }).then((r) => {
      flash(r.msg || t("p014"), !!r.ok);
      if (r.settings) setCfg(r.settings);
      if (r.ok) { setFeishuWebhook(""); setFeishuSecret(""); }
      return r;
    });
  const testFeishu = () => api("/settings/feishu/test", {}).then((r) => {
    flash(r.msg || t("p015"), !!r.ok);
    return r;
  });
  const clearFeishu = () => api("/settings/feishu/clear", {}).then((r) => {
    flash(r.msg || t("p016"), !!r.ok);
    if (r.settings) setCfg(r.settings);
    return r;
  });
  const feishuSet = !!(cfg && cfg.feishu && cfg.feishu.set);
  const toggleUpdateCheck = () => saveSettings(
    { update_check: !((cfg && cfg.update_check) || false) }, t("p017"));
  const pinned = pinnedOf(cfg);
  const toggleMore = () => {   // 收起「更多」时，只带着收起里面那些工具的面板
    if (moreOpen) {
      if (!pinned.includes("auto")) setAutoOpen(false);
      if (!pinned.includes("alerts")) setAlertsOpen(false);
      setPinOpen(false);
    }
    setMoreOpen(!moreOpen);
  };
  const toolButtons = {
    save: h(Btn, { key: "save", i: "save", onClick: saveCurrent }, t("p039")),
    import: h(Btn, { key: "import", quiet: true, i: "upload", onClick: () => setModal({ type: "import" }) }, t("p041")),
    export: h(Btn, { key: "export", quiet: true, i: "download", onClick: () => setModal({ type: "export" }) }, t("p042")),
    regions: h(Btn, { key: "regions", quiet: true, i: "globe", disabled: !data.current_email, onClick: openRegions }, t("p040")),
    "usage-export": h(Btn, { key: "usage-export", quiet: true, i: "chart", onClick: () => setModal({ type: "usage-export" }),
      "data-testid": "usage-export-open" }, t("usage_export.open")),
    diagnose: h(Btn, { key: "diagnose", quiet: true, i: "pulse", onClick: () => setModal({ type: "diagnose" }),
      "data-testid": "diagnose-open" }, t("p043")),
    auto: h(Btn, { key: "auto", quiet: true, i: "swap", onClick: () => setAutoOpen(!autoOpen), "data-testid": "auto-toggle",
      "aria-expanded": autoOpen }, t("xp05", { state: poolView && poolView.enabled ? t("xp14") : t("xp15") })
      + (autoOpen ? t("xp16") : t("xp17"))),
    alerts: h(Btn, { key: "alerts", quiet: true, i: "bell", onClick: () => setAlertsOpen(!alertsOpen), "data-testid": "alerts-toggle",
      "aria-expanded": alertsOpen }, t("xp06") + (alertsOpen ? t("xp16") : t("xp17"))),
  };
  const hasUpdate = !!(updateInfo && updateInfo.newer && updateInfo.latest);
  const updateCommands = hasUpdate
    ? ["kirocrew app disable shiftkey",
       "kirocrew app uninstall shiftkey",
       "kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref " + updateInfo.latest,
       "kirocrew app enable shiftkey"].join("\n") : "";
  const copyUpdateCommands = () => {
    try {
      navigator.clipboard.writeText(updateCommands).then(
        () => flash(t("p018"), true),
        () => flash(t("p019"), false));
    } catch (e) {
      flash(t("p020"), false);
    }
  };
  const checkUpdateNow = () => api("/update/check", {}).then((r) => {
    if (r.update) setUpdateInfo(r.update);
    flash(r.ok ? t("p021") : t("p022"), !!r.ok);
    return r;
  });
  const refreshPool = () => api("/pool/refresh", {}).then((r) => {
    flash(r.msg || (r.ok ? t("p023") : t("p024")), !!r.ok);
    setTimeout(reloadPoolView, 800);
  });

  const autoStatus = {
    ok: ["good", t("p025")], off: ["", t("p026")], waiting: ["warn", t("p027")],
    switched: ["good", t("p028")], all_full: ["bad", t("p029")], error: ["bad", t("p030")],
    full_use: ["warn", t("auto_switch.full_use_label")],
  };
  const st = poolView && autoStatus[poolView.status];

  return h(React.Fragment, null,
    h("style", null, CSS),
    h("div", { className: "kf" },
      h("div", { className: "kf-head" },
        h("div", null,
          h("h2", { className: "kf-title" }, t("p031")),
          h("div", { className: "kf-sub" }, t("p032")),
          (verified || drift) ? h("div", { className: "kf-pills" },
            verified ? h("span", { className: "kf-pill good" }, h("span", { className: "kf-dot on" }),
              t("xp02", { name: (last.name || "") })) : null,
            drift ? h("span", { className: "kf-pill bad" }, h("span", { className: "kf-dot" }),
              t("p033")) : null) : null),
        h(Btn, { solid: true, "data-testid": "login-new", onClick: openLogin }, t("p034"))),
      h(ReminderLines, { accounts, slots, poolView, running, drift, auto: poolView,
        onRelogin: (a) => onAction("relogin", a), onAttention: () => setFilter("attention") }),
      hasUpdate
        ? h("div", { className: "kf-reminder info", "data-testid": "update-line" },
            h(Ico, { n: "download" }),
            h("div", { className: "kf-reminder-body" },
              h(Btn, { quiet: true, onClick: () => setUpdateOpen(!updateOpen),
                "data-testid": "update-details", "aria-expanded": updateOpen },
                t("xp03", { latest: updateInfo.latest, current: updateInfo.current })
                + (updateOpen ? " ▾" : t("p035")))))
        : null,
      hasUpdate && updateOpen
        ? h("section", { className: "kf-card kf-update", "data-testid": "update-card" },
            h("div", { className: "kf-card-label" }, t("xp04", { latest: updateInfo.latest })),
            h("pre", { className: "kf-update-cmds", "data-testid": "update-commands" }, updateCommands),
            h("div", { className: "kf-actions" },
              h(Btn, { onClick: copyUpdateCommands, "data-testid": "update-copy" }, t("p036")),
              h(Btn, { onClick: checkUpdateNow, "data-testid": "update-check" }, t("p037"))),
            h("div", { className: "kf-fine" }, t("p038")),
            h("a", { className: "kf-link", target: "_blank", rel: "noopener noreferrer",
              href: "https://github.com/walterwang0x01/shiftkey/tree/" + updateInfo.latest,
              "data-testid": "update-link" },
              "https://github.com/walterwang0x01/shiftkey/tree/" + updateInfo.latest))
        : null,
      h("div", { className: "kf-cards kf-overview" },
        h(CurrentCard, { data, credits, currentSlot, crew: crewSameSlot ? crew : null, loading: !listed,
          onLogin: openLogin, onSave: saveCurrent }),
        h(NextCard, { next: poolView && poolView.next, enabled: !!(poolView && poolView.enabled),
          threshold: poolView && poolView.threshold, amount: poolView && poolView.switch_amount, current: currentSlot, busy: switching, onSwitch: requestSwitch })),
      crewSameSlot ? null : h(CrewLine, { crew }),
      menu ? h("div", { style: { position: "fixed", inset: 0, zIndex: 25 },
        onClick: () => setMenu(null) }) : null,
      h(AccountTable, { accounts, listed, slots, busy: switching, onSwitch: requestSwitch,
        menu, setMenu, onAction, filter, setFilter, hidden: (cfg && cfg.hidden) || [],
        poolView, today, poolBusy, onRefresh: refreshPool, error: listError, onRetry: refresh,
        onLogin: openLogin, onSave: saveCurrent, onImport: () => setModal({ type: "import" }) }),
      h(ToolBar, { pinned, tools: toolButtons, moreOpen, onMore: toggleMore,
        extra: h(Btn, { quiet: true, onClick: () => setPinOpen(!pinOpen), "data-testid": "pin-open" },
          t("tools.customize")) }),
      pinOpen ? h(PinPanel, { pinned, save: saveSettings }) : null,
      autoOpen ? h("section", { className: "kf-card kf-auto", "data-testid": "auto-card" },
        h("div", { className: "kf-auto-head" },
          h("div", { className: "kf-card-label" }, t("p044"),
            st ? h("span", { className: "kf-pill " + st[0] }, st[1]) : null,
            poolView && poolView.checking ? h("span", { className: "kf-pill" }, t("p045")) : null),
          h("div", { className: "kf-actions" },
            h(Btn, { disabled: !poolView || poolView.checking, onClick: checkAuto,
              "data-testid": "auto-check" }, t("p046")),
            h(Btn, { solid: !(poolView && poolView.enabled), disabled: !poolView,
              onClick: toggleAuto, "data-testid": "auto-switch-toggle" },
              poolView && poolView.enabled ? t("p047") : t("p048")))),
        h("div", { className: "kf-fine" }, autoRuleText()), h(ManualSwitchGate, { cfg, slots: allSlots, save: saveSettings }),
        h("div", { className: "kf-fine" }, t("p049")),
        h("div", { className: "kf-fine" }, t("auto_switch.force_risk")),
        h(PickMode, { pick: (cfg && cfg.pick) || "order",
          onPick: (value) => saveSettings({ pick: value }, t("p013")) }),
        h("div", { className: "kf-fine", style: { marginTop: "12px", fontWeight: "500" } },
          (cfg && cfg.pick === "most") ? t("pick.order_note") : t("p052")),
        h(OrderList, { slots: allSlots, order: orderKeys, skip: skipKeys,
          pick: (cfg && cfg.pick) || "order", next: poolView && poolView.next,
          full: (cfg && cfg.full_use) || [], save: saveSettings }),
        poolView && poolView.detail
          ? h("div", { className: poolView.status === "error" || poolView.status === "all_full" ? "kf-warn" : "kf-fine",
              "data-testid": "auto-result" }, poolView.detail
              + (poolView.last_check ? t("p103") + fmtSeen(poolView.last_check) + t("p104") : "")) : null) : null,
      alertsOpen ? h("section", { className: "kf-card kf-alerts", "data-testid": "alerts-card" },
        h("div", { className: "kf-card-label" }, t("p058")),
        h("div", { className: "kf-fine" },
          t("xp08", { line: String((poolView && poolView.threshold) || 95) })),
        h("div", { className: "kf-feishu", "data-testid": "feishu-block" },
          feishuSet
            ? h("div", { className: "kf-fine", "data-testid": "feishu-state" },
                t("xp09", { tail: String((cfg && cfg.feishu && cfg.feishu.tail) || ""),
                  signed: cfg.feishu.signed ? t("p059") : t("p060") }))
            : h("div", { className: "kf-fields", "data-testid": "feishu-form" },
                h("input", { className: "kf-input", type: "url",
                  placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/…",
                  value: feishuWebhook, "data-testid": "feishu-webhook",
                  onChange: (e) => setFeishuWebhook(e.target.value) }),
                h("input", { className: "kf-input", type: "password",
                  placeholder: t("p061"),
                  value: feishuSecret, "data-testid": "feishu-secret",
                  onChange: (e) => setFeishuSecret(e.target.value) }),
                h(Btn, { onClick: saveFeishu, "data-testid": "feishu-save" }, t("p062"))),
          h("div", { className: "kf-actions", style: { marginTop: "6px" } },
            feishuSet
              ? [h(Btn, { key: "test", onClick: testFeishu, "data-testid": "feishu-test" },
                  t("p063")),
                 h(Btn, { key: "clear", onClick: clearFeishu, "data-testid": "feishu-clear" },
                   t("p064"))]
              : null),
          h("div", { className: "kf-fine" },
            t("p065"))),
        h("div", { className: "kf-fine", style: { marginTop: "10px" } },
          h("label", { className: "kf-order-skip" },
            h("input", { type: "checkbox", checked: (cfg && cfg.update_check) || false,
              onChange: toggleUpdateCheck, "data-testid": "update-check-toggle" }),
            t("xp10", { state: ((cfg && cfg.update_check) || false) ? t("xp14") : t("xp15") }))),
        h("div", { className: "kf-fine", style: { marginTop: "8px" }, "data-testid": "language-row" },
          h("span", null, t("settings.language_label") + t("p100")),
          h("select", { className: "kf-input", value: (cfg && cfg.language) || "auto",
            onChange: (e) => changeLanguage(e.target.value),
            "data-testid": "language-select" },
            h("option", { value: "auto" }, t("settings.language_auto")),
            h("option", { value: "zh" }, t("settings.language_zh")),
            h("option", { value: "en" }, "English"))),
        h("div", { className: "kf-fine", style: { marginTop: "8px" } },
          h(Btn, { quiet: true, onClick: () => setPinOpen(!pinOpen), "data-testid": "pin-open-settings" },
            t("tools.customize"))),
        poolView && poolView.log && poolView.log.length
          ? h("div", { className: "kf-autolog", "data-testid": "alerts-log" },
              poolView.log.slice(0, 5).map((e, i) => h("div", { key: i, className: "kf-fine" }, fmtSeen(e.at) + "  " + e.text)))
          : null) : null,
      h("div", { className: "kf-foot" },
        h("div", null, t("p066")),
        h("div", null, t("p067"), h("code", null, "~/.shiftkey/accounts/"), t("p068")),
        updateInfo && updateInfo.current
          ? h("div", { "data-testid": "app-version" }, t("xp18", { current: updateInfo.current })) : null)),

    toast ? h("div", { className: "kf-toast " + (toast.ok ? "ok" : "bad"), role: "status" },
      h(Ico, { n: toast.ok ? "check" : "alert" }), h("span", null, toast.text)) : null,
    modal && modal.type === "login"
      ? h(LoginModal, { regions: regionList.regions || [], region: modal.region,
          mode: modal.mode || "add", name: modal.name || "",
          onClose: () => setModal(null), onChanged: refresh, onToast: flash }) : null,
    modal && modal.type === "note"
      ? h(NoteModal, { name: modal.name, note: modal.note, onClose: () => setModal(null), onSaved: () => { setModal(null); refresh(); } }) : null,
    modal && modal.type === "curve"
      ? h(CurveModal, { name: modal.name, onClose: () => setModal(null) }) : null,
    modal && modal.type === "region"
      ? h(RegionModal, { onClose: () => setModal(null), onChanged: refresh, onToast: flash,
          onBlocked: askCrew }) : null,
    modal && modal.type === "export" ? h(ExportModal, { onClose: () => setModal(null) }) : null,
    modal && modal.type === "usage-export" ? h(UsageExportModal, { onClose: () => setModal(null) }) : null,
    modal && modal.type === "import"
      ? h(ImportModal, { onClose: () => setModal(null), onChanged: refresh }) : null,
    modal && modal.type === "rename"
      ? h(TextModal, { title: t("p070"), label: t("p071"), initial: modal.name, confirm: t("p072"),
          onClose: () => setModal(null),
          onSubmit: (v) => api("/rename", { name: modal.name, new_name: v }).then((r) => { if (r.ok) refresh(); return r; }) }) : null,
    modal && modal.type === "remove"
      ? h(ConfirmModal, { title: t("xp11"), text: t("xp12", { name: modal.name }),
          icon: "trash", tone: "bad", danger: true, confirm: t("p073"), onClose: () => setModal(null),
          onConfirm: () => { setModal(null); act("/remove", { name: modal.name }, t("xp13", { name: modal.name })); } }) : null,
    modal && modal.type === "switch"
      ? h(ConfirmModal, { title: t("p074"), text: modal.text, notice: modal.confirmNotice,
          icon: "swap", tone: "accent", hint: t("ui2.switch_hint"),
          confirm: t("p075"), onClose: () => setModal(null), onConfirm: confirmSwitch }) : null,
    modal && modal.type === "diagnose" ? h(DiagnoseModal, { onClose: () => setModal(null) }) : null,
    modal && modal.type === "crew"
      ? h(CrewConfirm, { reply: modal.reply, onCancel: () => setModal(null),
          onForce: forceSwitch }) : null);
}

export { Page };
