import { fmtN, fmtSeen } from "./core.mjs";

// 后台给 Unix 时间戳，这里按本机时区显示小时和分钟。
function fmtClock(ts) {
  const d = new Date(Number(ts) * 1000);
  const p = (x) => String(x).padStart(2, "0");
  return p(d.getHours()) + ":" + p(d.getMinutes());
}

function fmtPct(value) {
  return String(Math.round(Number(value || 0) * 10) / 10) + "%";
}

function fmtUSD(value) {
  return "$" + Number(value || 0).toFixed(2);
}

// 预计不是今天就带上日期；同一天只写几点。
function fmtForecastTime(ts, now) {
  const when = new Date(Number(ts) * 1000);
  const today = now || new Date();
  const dayNumber = (d) => Math.floor(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86400000);
  const diff = dayNumber(when) - dayNumber(today);
  const clock = fmtClock(ts);
  if (diff === 0) return clock;
  if (diff === 1) return "明天 " + clock;
  return (when.getMonth() + 1) + "月" + when.getDate() + "日 " + clock;
}

function remainingOf(reading) {
  if (!reading) return 0;
  const saved = Number(reading.remaining);
  if (reading.remaining !== null && reading.remaining !== undefined && Number.isFinite(saved)) {
    return Math.max(0, saved);
  }
  return Math.max(0, Number(reading.limit || 0) - Number(reading.used || 0));
}

function regionKey(arn) {
  const parts = String(arn || "").split(":");
  if (parts[3] === "us-east-1") return "us";
  if (parts[3] === "eu-central-1") return "eu";
  return "";
}

function regionText(value) {
  const text = String(value || "");
  if (text.includes("美国") || text.includes("us-east-1")) return "美国";
  if (text.includes("欧洲") || text.includes("eu-central-1")) return "欧洲";
  return text;
}

function regionShort(slot) {
  const key = regionKey(slot && slot.arn);
  if (key === "us") return "美国";
  if (key === "eu") return "欧洲";
  return regionText(slot && slot.region) || "这个区域";
}

function planText(value) {
  const text = String(value || "").replace(/^KIRO\s+/i, "").trim();
  if (!text) return "";
  return text.charAt(0).toUpperCase() + text.slice(1).toLowerCase();
}

function slotFor(slots, name, region) {
  return (slots || []).find((s) => s.name === name && regionKey(s.arn) === region) || null;
}

// 剩余时间优先用小时，少于一小时时用分钟，避免堆一长串秒数。
function fmtRemaining(seconds) {
  if (seconds >= 3600) {
    const hours = Math.round(seconds / 3600 * 10) / 10;
    return String(hours) + " 小时";
  }
  return Math.max(1, Math.round(seconds / 60)) + " 分钟";
}

// 预测是估算；已经超过 95% 时不再显示到 95% 的那一句。
function predictionText(p, now) {
  if (!p) return "";
  if (p.status === "estimate") {
    return "预计（估算）约 " + fmtForecastTime(p.estimate_at, now) + " 到 95%（还有 "
      + fmtRemaining(p.seconds_remaining) + "）";
  }
  if (p.status === "insufficient") return "预计：数据还不够";
  if (p.status === "inactive") return "预计：最近没在用";
  if (p.status === "beyond_reset") return "预计（估算）：照现在的速度，重置前用不完";
  return "";
}

// 表格格子和「下一个」卡共用确认里的补充风险说明。
function slotWarning(slot) {
  if (!slot) return "";
  const r = slot.reading;
  if (slot.error || !r) return "这格这次没读到额度";
  if (slot.level === "near") return "这格已用 " + fmtPct(r.percentage) + "，快用完了";
  if (slot.level === "full") return "这格已用完，切过去也用不了";
  if (slot.level === "over") {
    return Number(slot.overage) > 0 ? "这格已超额，继续用要另外付钱" : "继续用要另外付钱";
  }
  return "";
}

// 后台账号池的数据到了没有：回包里带 slots 数组就算到了。
function poolReady(r) {
  return !!r && Array.isArray(r.slots);
}

// Kiro 说这个账号没开通 Kiro：按后台给的 kind 判断，不看文字。
function isNoKiro(slot) {
  return !!(slot && slot.error && slot.error.kind === "no_kiro");
}

export {
  isNoKiro, fmtN, fmtSeen, fmtClock, fmtPct, fmtUSD, fmtForecastTime, remainingOf,
  regionKey, regionText, regionShort, planText, slotFor, predictionText, slotWarning,
  poolReady,
};
