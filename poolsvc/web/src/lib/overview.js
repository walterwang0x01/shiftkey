// 纯函数：总览页的每日用量小曲线、告警表「对象」列。不碰 DOM，node --test 能直接跑。

// 北京时间的今天：{ day: '2026-12-22' }。接口按北京时间切天，所以这里也按北京时间。
export function beijingToday(nowMs) {
  return new Date(nowMs + 8 * 3600 * 1000).toISOString().slice(0, 10);
}

// 只留今天和以前的日子，今天以后不画点
export function dailyUpToToday(daily, today) {
  return (daily || []).filter((x) => x.day <= today);
}

// 本月合计是 0（或没有数据）就显示「本月还没有用量」
export function hasUsage(points) {
  return points.some((x) => x.credit > 0);
}

// 每日曲线没有点时的空状态文字。first 是最早快照日（"2026-12-22"）：有就写「从 MM-DD 开始记录」，
// 并说明本月累计已含之前的用量；没有（号上还没读数）才写「本月还没有用量」。
export function dailyEmptyText(first, lang) {
  const zh = lang === 'zh';
  if (!first || !/^\d{4}-\d{2}-\d{2}$/.test(first)) return zh ? '本月还没有用量' : 'No usage this month yet';
  const md = first.slice(5);
  return zh ? `从 ${md} 开始记录每日用量；此前的用量已计入上面的本月累计` : `Daily usage is recorded from ${md}; earlier usage is already in the month total above`;
}

// 告警「对象」：有名字显示名字（已移出的号加「已移出」）；号或设备行已不在显示「已删除的号/设备（…后4位）」；
// 池级告警（没有对象，或对象是 pool）显示「全池」
export function alertTargetText(a, lang) {
  const zh = lang === 'zh';
  if (!a.target_kind) return !a.target || a.target === 'pool' ? (zh ? '全池' : 'Whole pool') : '';
  if (a.target_name) return a.target_removed ? a.target_name + (zh ? '（已移出）' : ' (removed)') : a.target_name;
  const tail = '（…' + String(a.target || '').slice(-4) + '）';
  if (a.target_kind === 'device') return (zh ? '已删除的设备' : 'Deleted device ') + tail;
  return (zh ? '已删除的号' : 'Deleted account ') + tail;
}

// 「本月全池用量」两个口径并排：大数字是号上读到的额度合计，小字是设备上报的合计。
// source：'snapshot' 有号上读数；'reported' 号上还没读数，大数字就是设备上报。
export function usageCaption(source, reported, fmt, lang) {
  const zh = lang === 'zh';
  if (source === 'snapshot') return { note: zh ? '号上读到的额度合计，含接入号池之前的用量' : 'Read from the accounts, including usage before joining the pool', sub: (zh ? '设备上报 ' : 'Device-reported ') + fmt(reported) };
  return { note: zh ? '设备上报的用量（号上还没读到额度）' : 'Device-reported (no account readings yet)', sub: zh ? '来自设备上报' : 'From device reports' };
}

// 各区域额度里「超额」是哪个号：「kiro-02 超额 +5,110」；没有别名的写「某个号」
export function overageText(slots, fmt, lang) {
  const zh = lang === 'zh';
  return (slots || []).map((s) => `${s.alias || (zh ? '某个号' : 'An account')} ${zh ? '超额' : 'over by'} +${fmt(s.overage)}`).join(zh ? '、' : ', ');
}

// 四步引导的链接：中文保持「去看看」，英文写清去哪
const TOUR_PAGE = { accounts: 'Accounts', 'device-settings': 'Auto-switch', servers: 'Servers', overview: 'Overview', reports: 'Reports', people: 'People' };
export function tourLinkText(to, lang) {
  return lang === 'zh' ? '去看看' : 'Open ' + (TOUR_PAGE[to] || 'page');
}
