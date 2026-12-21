/* 演示舞台：只用来在一个页面里切换 亮/暗、状态、宽度、弹窗。真实 Kiro Crew 里没有这一层。 */
(function () {
  var h = React.createElement, useState = React.useState;
  function parse() {
    var o = {}; (location.hash || "").replace(/^#/, "").split("&").forEach(function (kv) { if (!kv) return; var p = kv.split("="); o[p[0]] = decodeURIComponent(p[1] || ""); });
    return o;
  }
  var STATES = [["ok", "有账号"], ["empty", "没账号"], ["loading", "加载中"], ["error", "出错"], ["relogin", "需要重新登录"], ["waiting", "自动切换在等待"]];
  var MODALS = [["", "（不开弹窗）"], ["switch", "确认切换"], ["crew-running", "Crew 确认：有任务在跑"], ["crew-subagents", "Crew 确认：子代理"], ["crew-unseen", "Crew 确认：看不到对话"], ["crew-unreadable", "Crew 确认：读不到状态"],
    ["login", "登录新账号"], ["login-wait", "登录：等待确认"], ["relogin", "重新登录"], ["region", "切换区域"], ["export", "导出"], ["export-done", "导出完成"], ["import", "导入"], ["usage", "导出用量"],
    ["rename", "改名"], ["note", "备注"], ["curve", "额度曲线"], ["remove", "删除备份"], ["diagnose", "自检"]];
  var OPENS = [["", "（面板默认）"], ["auto", "自动切换面板"], ["alerts", "提醒面板"], ["more", "更多工具"], ["update", "更新说明"], ["expand", "展开账号详情"]];

  function Stage() {
    var init = parse();
    var s = useState({ theme: init.theme === "dark" ? "dark" : "light", state: init.state || "ok", w: Number(init.w) || 400, modal: init.modal || "", open: init.open || "", toast: init.toast || "", bare: init.bare === "1", n: 0 });
    var v = s[0];
    var set = function (patch) { s[1](Object.assign({}, v, patch, { n: v.n + 1 })); };
    document.documentElement.setAttribute("data-theme", v.theme);
    try { history.replaceState(null, "", "#theme=" + v.theme + "&state=" + v.state + "&w=" + v.w + (v.modal ? "&modal=" + v.modal : "") + (v.open ? "&open=" + v.open : "") + (v.bare ? "&bare=1" : "")); } catch (e) {}
    var sel = function (label, value, opts, on) {
      return h("label", null, label, h("select", { value: value, onChange: function (e) { on(e.target.value); }, "aria-label": label },
        opts.map(function (o) { return h("option", { key: o[0], value: o[0] }, o[1]); })));
    };
    return h("div", { className: "stage" + (v.bare ? " bare" : "") },
      h("div", { className: "stage-bar" },
        h("b", null, "ShiftKey 侧边栏 v2 原型"),
        sel("主题", v.theme, [["light", "亮"], ["dark", "暗"]], function (x) { set({ theme: x }); }),
        sel("状态", v.state, STATES, function (x) { set({ state: x, modal: "", open: "" }); }),
        sel("宽度", String(v.w), [["360", "360px 窄侧栏"], ["400", "400px 侧栏"], ["420", "420px 侧栏"], ["1000", "1000px 主区"]], function (x) { set({ w: Number(x) }); }),
        sel("打开弹窗", v.modal, MODALS, function (x) { set({ modal: x }); }),
        sel("展开面板", v.open, OPENS, function (x) { set({ open: x }); }),
        h("span", { style: { color: "var(--muted)" } }, "（所有数据和动作都是假的）")),
      h("div", { className: "stage-body" },
        h("div", { className: "frame", style: { width: v.bare ? "100%" : Math.min(v.w, window.innerWidth - 32) } },
          h(window.SK_App, { key: v.n, state: v.state, modal: v.modal, open: v.open, toast: v.toast }))));
  }
  ReactDOM.createRoot(document.getElementById("root")).render(h(Stage));
})();
