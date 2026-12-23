// 纯函数：报告页新排版要用的判断和文字。不碰 DOM，node --test 能直接跑。
import { forecastVerdict } from './trend.js';

// 顶部「够不够用」。forecast：对象 = 本月预测；null = 看的是过去的月份；undefined = 还没加载好。
// kind: past 过去的月份 | loading 预测还没到 | unknown 总额度未知或本月没用量 | short 不够 | enough 够
export function capacityHead({ month, current, used, forecast, fmt, lang }) {
  const zh = lang === 'zh';
  if (!current || forecast === null) {
    return { kind: 'past', tone: 'default', title: zh ? `${month} 全月用量` : `Usage in ${month}`, quota: null, line: '' };
  }
  const title = zh ? '本月已用' : 'Used this month';
  if (forecast === undefined) return { kind: 'loading', tone: 'default', title, quota: null, line: '' };
  const quota = forecast.quota_total == null ? null : forecast.quota_total;
  if (quota == null || forecast.used_so_far <= 0) {
    return { kind: 'unknown', tone: 'default', title, quota, line: forecastVerdict(forecast, lang).text };
  }
  const left = fmt(Math.round(forecast.remaining_quota));
  if (forecast.will_run_out) {
    const md = String(forecast.exhaust_date || '').slice(5);
    return { kind: 'short', tone: 'warn', title, quota, line: zh ? `还能借 ${left}，按现在速度约 ${md} 用完` : `Can still lend ${left}. At this pace it runs out around ${md}` };
  }
  return { kind: 'enough', tone: 'ok', title, quota, line: zh ? `还能借 ${left}，够用到月底` : `Can still lend ${left}. Enough until month end` };
}

// 「谁用了多少」：设备上报合计为 0，或三张表都是空的，就是机器还没上报。
export function noReport(d) {
  if (d.pool_usage_reported === 0) return true;
  return (d.per_person || []).length === 0 && (d.per_account || []).length === 0 && (d.per_device || []).length === 0;
}

// 改过名的词，中英文各一份
export function reportWords(lang) {
  const zh = lang === 'zh';
  return {
    gap: zh ? '没人认领的用量' : 'Unclaimed usage',
    gapHint: zh ? '号上涨了，但没有设备报过的那部分用量；不算到任何人头上，已移出的号不含' : 'Usage the accounts show but no device reported. It is not charged to anyone. Removed accounts are left out',
    idle: zh ? '没人用的号' : 'Idle accounts',
    stops: zh ? '停借（号·区）次数' : 'Stops (account · region)',
    noReport: zh ? '机器还没上报，暂时看不出谁用的' : 'No device has reported yet, so we cannot tell who used it',
  };
}
