/* 假数据。不连任何服务。所有数字都是编出来的。
   "现在"定为 12-20 21:15。额度单位：格（credits）。 */
(function () {
  var LIMIT = 3000;
  var NOW = "12-20 21:15";

  function reading(used, over, seen) {
    var pct = Math.round((used / LIMIT) * 1000) / 10;
    return { used: used, limit: LIMIT, pct: Math.min(pct, 100), overage: over || 0, resets: "01-01", seen: seen || "21:15", plan: "Pro" };
  }
  function levelOf(r) {
    if (!r) return "";
    if (r.overage > 0) return "over";
    if (r.pct >= 100) return "full";
    if (r.pct >= 95) return "near";
    return "ok";
  }
  function slot(name, region, used, extra) {
    var r = reading(used, extra && extra.over, extra && extra.seen);
    var s = { name: name, region: region, reading: r, level: levelOf(r), overage: r.overage, cost: r.overage ? Math.round(r.overage * 0.04 * 100) / 100 : 0 };
    if (extra) for (var k in extra) if (k !== "over" && k !== "seen") s[k] = extra[k];
    return s;
  }

  function base() {
    var accounts = [
      { name: "工作号", email: "lin.work@acme-demo.com", uin: "10293847", note: "主力", current: true },
      { name: "备用一号", email: "backup1@mail-demo.com", uin: "10293901" },
      { name: "备用二号", email: "backup2@mail-demo.com", uin: "10294022", note: "周末用" },
      { name: "小号", email: "small@mail-demo.com", uin: "10294555", login_expired: true, can_relogin: true },
      { name: "公司号", email: "lin@corp-demo.com", uin: "10295100" },
      { name: "测试号", email: "test@mail-demo.com", uin: "10295777" },
      { name: "工作号-副本", email: "lin.work@acme-demo.com", uin: "10293847", duplicate_of: "工作号" },
      { name: "旧号", email: "old@mail-demo.com", uin: "10290001", hidden: true }
    ];
    var slots = [
      slot("工作号", "us", 2140, { current: true, prediction: "预计（估算，按最近 24 小时的速度）约 12-27 到 95%（还有 7 天）", used24h: 96 }),
      slot("工作号", "eu", 120),
      slot("备用一号", "us", 2880, { prediction: "预计（估算）：照现在的速度，重置前用不完", used24h: 40 }),
      slot("备用一号", "eu", 300),
      slot("备用二号", "us", 410, { used24h: 0, prediction: "预计：最近没在用" }),
      slot("小号", "us", 1860, { seen: "12-18 09:30" }),
      slot("公司号", "us", 3000, { over: 240, prediction: "预计（估算）：已经超额" }),
      slot("公司号", "eu", 1500),
      { name: "测试号", region: "us", reading: null, level: "", nokiro: true },
      slot("旧号", "us", 3000)
    ];
    // 备用二号 没开欧洲；测试号没开通 Kiro；副本没有自己的格
    return {
      accounts: accounts, slots: slots,
      crew: { email: "lin.work@acme-demo.com", region: "美国", matchesCli: true, used: 2140, limit: LIMIT, pct: 71.3 },
      pool: { enabled: true, status: "ok", threshold: 95, force: 99, refreshed: "21:15", todayUsed: 128 },
      running: { busy: false, count: 0, sessions: [] },
      drift: false,
      update: { latest: "v1.6.0", current: "v1.5.2" },
      cfg: { pick: "order", manualGate: false, amountLine: "", language: "auto", updateCheck: true,
        feishu: { set: false }, pinned: ["save", "import", "export"], full: ["备用一号|us"], skip: ["测试号|us"],
        order: ["工作号|us", "备用二号|us", "备用一号|eu", "备用一号|us", "工作号|eu", "公司号|eu", "公司号|us", "小号|us", "测试号|us"] },
      log: [{ at: "12-20 18:02", text: "自动切换：工作号 → 备用二号（美国），已提醒" }, { at: "12-19 22:40", text: "「备用一号」美国到 95%，已提醒" }]
    };
  }

  /* 六种状态 */
  function makeData(state) {
    var d = base();
    if (state === "empty") {
      d.accounts = []; d.slots = []; d.crew = null; d.update = null;
      d.pool.enabled = false; d.pool.status = "off"; d.pool.refreshed = ""; d.pool.todayUsed = null;
      d.cfg.order = []; d.cfg.skip = []; d.cfg.full = []; d.log = [];
    }
    if (state === "relogin") {
      d.accounts.forEach(function (a) { if (a.name === "公司号") { a.login_expired = true; a.can_relogin = true; } });
      d.drift = true;
      d.crew = { email: "other@crew-demo.com", region: "美国", matchesCli: false, used: 980, limit: LIMIT, pct: 32.7, targetEmail: "backup2@mail-demo.com" };
    }
    if (state === "waiting") {
      // 现在这格快满，自动切换在等任务跑完
      d.slots[0] = slot("工作号", "us", 2910, { current: true, prediction: "预计（估算，按最近 24 小时的速度）约 今天 23:40 到 99%（还有 2 小时）", used24h: 310 });
      d.crew.used = 2910; d.crew.pct = 97;
      d.pool.status = "waiting";
      d.running = { busy: true, count: 2, sessions: [{ title: "整理周报" }, { title: "修复登录页" }] };
    }
    return d;
  }

  /* 额度曲线：编一组稳定的日数据 */
  function curve(name, days) {
    function series(end, start, miss) {
      var out = [], total = days, i;
      for (i = 0; i < total; i++) {
        var f = i / (total - 1);
        var val = start + (end - start) * f + Math.sin(i * 1.7) * 1.2 * (end > 20 ? 1 : 0.2);
        var day = new Date(2026, 11, 20 - (total - 1 - i));
        var lab = ("0" + (day.getMonth() + 1)).slice(-2) + "-" + ("0" + day.getDate()).slice(-2);
        out.push({ date: lab, pct: (miss && miss.indexOf(i) >= 0) ? null : Math.max(0, Math.round(val * 10) / 10) });
      }
      return out;
    }
    var endUs = name === "公司号" ? 100 : name === "备用一号" ? 96 : name === "备用二号" ? 14 : 71;
    return { us: series(endUs, endUs * 0.25, [days > 10 ? 4 : -1, days > 10 ? 11 : -1]), eu: series(name === "工作号" ? 4 : 10, 1, [2]) };
  }

  window.SK_DATA = { makeData: makeData, curve: curve, NOW: NOW, LIMIT: LIMIT, levelOf: levelOf };
})();
