import {
  React, h, useState, useEffect, useCallback, useRef,
  CSS, RESTART_NOTICE, api, Btn, fmtSeen,
} from "./core.mjs";
import { LoginModal } from "./login.mjs";
import {
  RegionModal, ExportModal, ImportModal, TextModal, ConfirmModal,
} from "./modals.mjs";
import { DiagnoseModal } from "./diagnose.mjs";
import { regionShort, slotWarning, poolReady } from "./format.mjs";
import { ReminderLines, CurrentCard, NextCard, CrewLine } from "./cards.mjs";
import { AccountTable } from "./table.mjs";

function Page() {
  const [data, setData] = useState({ accounts: [], current_email: "", current_region: "" });
  const [listed, setListed] = useState(false);
  const [running, setRunning] = useState({ busy: true, reason: "检查中", sessions: [] });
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
  const reloadPoolView = useCallback(() => api("/pool").then((r) =>
    setPoolView(poolReady(r) ? r : null)), []);
  const loadSettings = useCallback(() => api("/settings").then((r) =>
    setCfg(r && typeof r.threshold === "number" ? r : null)), []);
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

  const afterSwitch = () => { refresh(); reloadPoolView(); loadCredits(); loadCrew(); };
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

  const toggleAuto = () => api("/auto-switch", { enabled: !(poolView && poolView.enabled) })
    .then((r) => {
      flash(r.msg || (r.ok ? "完成" : "操作失败"), !!r.ok);
      if (r.state) setPoolView(r);
      setTimeout(reloadPoolView, 3000);
    });
  const checkAuto = () => api("/auto-switch/check", {}).then((r) => {
    flash(r.msg || "开始检查", !!r.ok);
    setTimeout(reloadPoolView, 3000);
  });
  const saveSettings = (patch, okText) => api("/settings", patch).then((r) => {
    flash(r.msg && r.ok ? (okText || r.msg) : (r.msg || "没保存成"), !!r.ok);
    if (r.settings) setCfg(r.settings);
    reloadPoolView();
    return r;
  });
  const saveThreshold = () => {
    const value = Number(thresholdDraft);
    if (!Number.isInteger(value) || value < 10 || value > 99) {
      flash("切换线要是 10 到 99 的整数", false);
      return;
    }
    saveSettings({ threshold: value }, "已保存切换线");
  };
  // 顺序列表：order 里的排前面（按 order 的顺序），其余按池子顺序接在后面；跳过的也显示（勾着）
  const orderKeys = (cfg && cfg.order) || [];
  const skipKeys = (cfg && cfg.skip) || [];
  const allSlots = (poolView && poolView.slots) || [];
  const keyOf = (s) => (s.email || "").toLowerCase() + "|" + s.arn;
  const orderLines = (() => {
    const known = new Set(allSlots.map(keyOf));
    const seq = orderKeys.filter((k) => known.has(k))
      .concat(allSlots.map(keyOf).filter((k) => !orderKeys.includes(k)));
    return seq.map((key, i) => ({ key, i, skipped: skipKeys.includes(key),
      slot: allSlots.find((s) => keyOf(s) === key) }));
  })();
  const moveOrder = (i, delta) => {
    const j = i + delta;
    if (j < 0 || j >= orderLines.length) return;
    const seq = orderLines.map((row) => row.key);
    [seq[i], seq[j]] = [seq[j], seq[i]];
    saveSettings({ order: seq, skip: skipKeys });
  };
  const toggleSkip = (key) => {
    const next = skipKeys.includes(key) ? skipKeys.filter((k) => k !== key)
      : skipKeys.concat([key]);
    saveSettings({ order: orderKeys, skip: next });
  };
  const resetOrder = () => saveSettings({ order: [], skip: [] }, "已恢复默认顺序");
  const toggleBusyOverride = () => saveSettings(
    { busy_override: !((cfg && cfg.busy_override) || false) }, "已保存");
  const saveFeishu = () => api("/settings/feishu",
    { webhook: feishuWebhook, secret: feishuSecret }).then((r) => {
      flash(r.msg || "操作失败", !!r.ok);
      if (r.settings) setCfg(r.settings);
      if (r.ok) { setFeishuWebhook(""); setFeishuSecret(""); }
      return r;
    });
  const testFeishu = () => api("/settings/feishu/test", {}).then((r) => {
    flash(r.msg || "操作失败", !!r.ok);
    return r;
  });
  const clearFeishu = () => api("/settings/feishu/clear", {}).then((r) => {
    flash(r.msg || "操作失败", !!r.ok);
    if (r.settings) setCfg(r.settings);
    return r;
  });
  const feishuSet = !!(cfg && cfg.feishu && cfg.feishu.set);
  const toggleUpdateCheck = () => saveSettings(
    { update_check: !((cfg && cfg.update_check) || false) }, "已保存");
  const hasUpdate = !!(updateInfo && updateInfo.newer && updateInfo.latest);
  const updateCommands = hasUpdate
    ? ["kirocrew app disable shiftkey",
       "kirocrew app uninstall shiftkey",
       "kirocrew app install https://github.com/walterwang0x01/shiftkey.git --ref " + updateInfo.latest,
       "kirocrew app enable shiftkey"].join("\n") : "";
  const copyUpdateCommands = () => {
    try {
      navigator.clipboard.writeText(updateCommands).then(
        () => flash("已复制更新命令", true),
        () => flash("复制失败，请手动选择命令", false));
    } catch (e) {
      flash("复制失败，请手动选择命令", false);
    }
  };
  const checkUpdateNow = () => api("/update/check", {}).then((r) => {
    if (r.update) setUpdateInfo(r.update);
    flash(r.ok ? "检查完成" : "操作失败", !!r.ok);
    return r;
  });
  const refreshPool = () => api("/pool/refresh", {}).then((r) => {
    flash(r.msg || (r.ok ? "开始刷新" : "刷新失败"), !!r.ok);
    setTimeout(reloadPoolView, 800);
  });

  const autoStatus = {
    ok: ["good", "额度够用"], off: ["", "没打开"], waiting: ["warn", "等空下来再切"],
    switched: ["good", "刚切换过"], all_full: ["bad", "全都快满了"], error: ["bad", "检查出错"],
  };
  const st = poolView && autoStatus[poolView.status];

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
      h(ReminderLines, { accounts, slots, poolView, running, drift, auto: poolView,
        onRelogin: (a) => onAction("relogin", a), onAttention: () => setFilter("attention") }),
      hasUpdate
        ? h("div", { className: "kf-updateline", "data-testid": "update-line" },
            h(Btn, { quiet: true, onClick: () => setUpdateOpen(!updateOpen),
              "data-testid": "update-details", "aria-expanded": updateOpen },
              "有新版本 " + updateInfo.latest + "（现在是 " + updateInfo.current + "）"
              + (updateOpen ? " ▾" : " · 怎么更新 ▸")))
        : null,
      hasUpdate && updateOpen
        ? h("section", { className: "kf-card kf-update", "data-testid": "update-card" },
            h("div", { className: "kf-card-label" }, "更新到 " + updateInfo.latest),
            h("pre", { className: "kf-update-cmds", "data-testid": "update-commands" }, updateCommands),
            h("div", { className: "kf-actions" },
              h(Btn, { onClick: copyUpdateCommands, "data-testid": "update-copy" }, "复制"),
              h(Btn, { onClick: checkUpdateNow, "data-testid": "update-check" }, "再查一次")),
            h("div", { className: "kf-fine" }, "卸载不会删 ~/.shiftkey 里的备份。"),
            h("a", { className: "kf-link", target: "_blank", rel: "noopener noreferrer",
              href: "https://github.com/walterwang0x01/shiftkey/tree/" + updateInfo.latest,
              "data-testid": "update-link" },
              "https://github.com/walterwang0x01/shiftkey/tree/" + updateInfo.latest))
        : null,
      h("div", { className: "kf-cards kf-overview" },
        h(CurrentCard, { data, credits, currentSlot, crew: crewSameSlot ? crew : null }),
        h(NextCard, { next: poolView && poolView.next, enabled: !!(poolView && poolView.enabled),
          threshold: poolView && poolView.threshold, busy, onSwitch: requestSwitch })),
      crewSameSlot ? null : h(CrewLine, { crew }),
      menu ? h("div", { style: { position: "fixed", inset: 0, zIndex: 25 },
        onClick: () => setMenu(null) }) : null,
      h(AccountTable, { accounts, listed, slots, busy, onSwitch: requestSwitch,
        menu, setMenu, onAction, filter, setFilter,
        poolView, today, poolBusy, onRefresh: refreshPool }),
      h("div", { className: "kf-toolbar", "data-testid": "tools" },
        h(Btn, { onClick: () => act("/save", {}) }, "备份当前"),
        h(Btn, { disabled: !data.current_email, onClick: openRegions }, "切换区域"),
        h(Btn, { onClick: () => setModal({ type: "import" }) }, "导入"),
        h(Btn, { onClick: () => setModal({ type: "export" }) }, "导出"),
        h(Btn, { onClick: () => setModal({ type: "diagnose" }), "data-testid": "diagnose-open" }, "自检"),
        h(Btn, { quiet: true, onClick: () => setAutoOpen(!autoOpen), "data-testid": "auto-toggle",
          "aria-expanded": autoOpen }, "自动切换：" + (poolView && poolView.enabled ? "开" : "关")
          + (autoOpen ? " ▾" : " ▸")),
        h(Btn, { quiet: true, onClick: () => setAlertsOpen(!alertsOpen), "data-testid": "alerts-toggle",
          "aria-expanded": alertsOpen }, "提醒" + (alertsOpen ? " ▾" : " ▸"))),
      autoOpen ? h("section", { className: "kf-card kf-auto", "data-testid": "auto-card" },
        h("div", { className: "kf-auto-head" },
          h("div", { className: "kf-card-label" }, "额度用完自动切换（kiro-cli）",
            st ? h("span", { className: "kf-pill " + st[0] }, st[1]) : null,
            poolView && poolView.checking ? h("span", { className: "kf-pill" }, "检查中…") : null),
          h("div", { className: "kf-actions" },
            h(Btn, { disabled: !poolView || poolView.checking, onClick: checkAuto,
              "data-testid": "auto-check" }, "现在检查一次"),
            h(Btn, { solid: !(poolView && poolView.enabled), disabled: !poolView,
              onClick: toggleAuto, "data-testid": "auto-switch-toggle" },
              poolView && poolView.enabled ? "关掉" : "打开"))),
        h("div", { className: "kf-fine" },
          "打开后每 10 分钟查一次 kiro-cli 的额度，用到 " + String((poolView && poolView.threshold) || 95)
          + "% 就按列表顺序换到下一个还有额度的账号或区域。终端里开着 kiro-cli 聊天、或 Kiro Crew 有任务在跑时先不切，等空下来再切。定时任务和工作流查不到，不算在内。"),
        h("div", { className: "kf-fine" }, "不会切到已经满的、没开通 Kiro 的和登录过期的格。"),
        h("label", { className: "kf-order-skip", style: { marginTop: "10px", display: "flex" } },
          h("input", { type: "checkbox", checked: !!(cfg && cfg.busy_override),
            onChange: toggleBusyOverride, "data-testid": "busy-override" }),
          "Kiro Crew 在忙也切（实验）"),
        h("div", { className: "kf-fine" }, "正在跑的任务可能出错，或者还会用旧号一会儿。"),
        h("div", { className: "kf-fine", style: { marginTop: "12px", fontWeight: "500" } },
          "切换顺序（自动切换按这个顺序挑下一格）"),
        orderLines.length
          ? h("div", { className: "kf-order-list", "data-testid": "order-list" },
              orderLines.map((row) => h("div", { key: row.key, className: "kf-order-row" },
                h("span", { className: "kf-order-name" },
                  (row.slot && row.slot.name) || "—",
                  h("span", { className: "kf-badge" }, (row.slot && row.slot.region) || "")),
                h("span", { className: "kf-actions" },
                  h(Btn, { disabled: row.i === 0, onClick: () => moveOrder(row.i, -1),
                    "data-testid": "order-up-" + row.i, "aria-label": "上移" }, "↑"),
                  h(Btn, { disabled: row.i === orderLines.length - 1,
                    onClick: () => moveOrder(row.i, 1),
                    "data-testid": "order-down-" + row.i, "aria-label": "下移" }, "↓"),
                  h("label", { className: "kf-order-skip" },
                    h("input", { type: "checkbox", checked: row.skipped,
                      onChange: () => toggleSkip(row.key),
                      "data-testid": "order-skip-" + row.i }),
                    "跳过")))))
          : h("div", { className: "kf-fine" }, "还没有能用的格"),
        h("div", { className: "kf-actions", style: { marginTop: "8px" } },
          h(Btn, { onClick: resetOrder, "data-testid": "order-reset" }, "恢复默认顺序")),
        poolView && poolView.detail
          ? h("div", { className: poolView.status === "error" || poolView.status === "all_full" ? "kf-warn" : "kf-fine",
              "data-testid": "auto-result" }, poolView.detail
              + (poolView.last_check ? "（" + fmtSeen(poolView.last_check) + "）" : "")) : null) : null,
      alertsOpen ? h("section", { className: "kf-card kf-alerts", "data-testid": "alerts-card" },
        h("div", { className: "kf-card-label" }, "提醒"),
        h("div", { className: "kf-fine" },
          "每 10 分钟读一次额度。某一格到 " + String((poolView && poolView.threshold) || 95)
          + "%、用完或开始超额时，在 Kiro Crew 右上角的铃铛里提醒你；推送不出去时改用系统通知。"),
        h("div", { className: "kf-feishu", "data-testid": "feishu-block" },
          feishuSet
            ? h("div", { className: "kf-fine", "data-testid": "feishu-state" },
                "已设置，地址末 4 位 " + String((cfg && cfg.feishu && cfg.feishu.tail) || "")
                + "，" + (cfg.feishu.signed ? "带签名" : "不带签名"))
            : h("div", { className: "kf-fields", "data-testid": "feishu-form" },
                h("input", { className: "kf-input", type: "url",
                  placeholder: "https://open.feishu.cn/open-apis/bot/v2/hook/…",
                  value: feishuWebhook, "data-testid": "feishu-webhook",
                  onChange: (e) => setFeishuWebhook(e.target.value) }),
                h("input", { className: "kf-input", type: "password",
                  placeholder: "签名密钥（可不填）",
                  value: feishuSecret, "data-testid": "feishu-secret",
                  onChange: (e) => setFeishuSecret(e.target.value) }),
                h(Btn, { onClick: saveFeishu, "data-testid": "feishu-save" }, "保存")),
          h("div", { className: "kf-actions", style: { marginTop: "6px" } },
            feishuSet
              ? [h(Btn, { key: "test", onClick: testFeishu, "data-testid": "feishu-test" },
                  "发一条测试消息"),
                 h(Btn, { key: "clear", onClick: clearFeishu, "data-testid": "feishu-clear" },
                   "清除")]
              : null),
          h("div", { className: "kf-fine" },
            "把飞书群机器人的地址填进来，提醒会同时发到群里。地址就是钥匙，谁拿到都能往你的群里发消息。机器人设了关键词的话，关键词用 ShiftKey。")),
        h("div", { className: "kf-fine", style: { marginTop: "10px" } },
          h("label", { className: "kf-order-skip" },
            h("input", { type: "checkbox", checked: (cfg && cfg.update_check) || false,
              onChange: toggleUpdateCheck, "data-testid": "update-check-toggle" }),
            "检查新版本：" + ((cfg && cfg.update_check) || false ? "开" : "关"))),
        poolView && poolView.log && poolView.log.length
          ? h("div", { className: "kf-autolog", "data-testid": "alerts-log" },
              poolView.log.slice(0, 5).map((e, i) => h("div", { key: i, className: "kf-fine" }, fmtSeen(e.at) + "  " + e.text)))
          : null) : null,
      h("div", { className: "kf-foot" },
        h("div", null, "切换改的是 kiro-cli 的登录。Kiro Crew 跟着 kiro-cli 时也会一起换，上面的卡片能看到 Crew 现在用的是谁。"),
        h("div", null, "备份在 ", h("code", null, "~/.shiftkey/accounts/"), "，含登录令牌，请像密码一样保管。"))),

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
