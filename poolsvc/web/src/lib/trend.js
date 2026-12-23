// 纯函数：报告页趋势卡片的文字。不碰 DOM，node --test 能直接跑。
// 数据来自 /api/v1/web/reports/trend（按北京时间切天）。

// 本月对比上月同期的百分比。上月同期没数据时写「上月没有数据」，不写 0%，也不除零。
export function compareText(c, lang) {
  const zh = lang === 'zh';
  if (!c || !c.prev_has_data || c.pct == null) return zh ? '上月没有数据' : 'No data last month';
  const sign = c.pct > 0 ? '+' : '';
  return sign + c.pct.toFixed(1) + '%';
}

// 上月同期的说明：1-22 号 对 1-22 号
export function compareRange(c, lang) {
  if (!c) return '';
  const zh = lang === 'zh';
  const same = c.this_days === c.prev_days;
  return zh
    ? `本月 1-${c.this_days} 号 对 上月 1-${c.prev_days} 号${same ? '' : '（上月没有那么多天）'}`
    : `Days 1-${c.this_days} this month vs 1-${c.prev_days} last month${same ? '' : ' (last month is shorter)'}`;
}

// 月底预测的结论：够不够、哪天用完。f 为 null（看的是过去的月份）时返回 null。
export function forecastVerdict(f, lang) {
  if (!f) return null;
  const zh = lang === 'zh';
  if (f.quota_total == null) return { tone: 'default', text: zh ? '号池总额度未知，没法判断够不够' : 'Pool quota is unknown, cannot tell if it is enough' };
  if (f.used_so_far <= 0) return { tone: 'default', text: zh ? '本月还没有用量，暂时没法预测' : 'No usage yet this month, nothing to forecast' };
  if (f.will_run_out) return { tone: 'warn', text: zh ? `不够：按这个速度约 ${f.exhaust_date} 用完` : `Not enough: runs out around ${f.exhaust_date}` };
  return { tone: 'ok', text: zh ? '够：按这个速度月底前不会用完' : 'Enough: will not run out before month end' };
}

// 曲线数据：[{day, credit}] -> 横轴日号（"03"）和纵轴用量
export function dailyAxes(daily) {
  return { days: daily.map((x) => x.day.slice(8)), values: daily.map((x) => x.credit) };
}

// 曲线下面的来源说明。pool_reads = 号池定时读额度的每天快照；device_reports = 设备上报（按人员筛选时只能用这份）。
export function sourceNote(source, t) {
  if (source === 'pool_reads') return t('按北京时间每天合计，用的是号池定时读到的额度，每天用量 = 当天读数 - 前一天读数；新入池的号，第一天只算当天最后一次读数减第一次读数，入池之前累计的不算；没读到数的日子和今天之后不画点', 'Daily totals in Beijing time. A day = that day\'s read minus the previous read. For a newly added account the first day is last read minus first read of that day; usage before it joined is not counted. Days without a read and future days have no point');
  return t('按北京时间每天合计，用的是设备上报的用量；今天之后不画点', 'Daily totals in Beijing time from device usage reports; future days have no point');
}

// 曲线下面的「从 MM-DD 开始每天记录」。first 是服务端给的最早快照日（"2026-12-22"）；没有（设备上报来源）返回 ''。
export function startNote(first, lang) {
  if (!first || !/^\d{4}-\d{2}-\d{2}$/.test(first)) return '';
  const md = first.slice(5);
  return lang === 'zh' ? `从 ${md} 开始每天记录` : `Recorded daily since ${md}`;
}

// 本月对比旁边写清从哪天开始记录。first 是服务端给的最早快照日；没有返回 ''。
export function compareSince(first, lang) {
  const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(first || '');
  if (!m) return '';
  return lang === 'zh' ? `从 ${Number(m[1])} 月 ${Number(m[2])} 日开始记录，不含之前` : `Recorded since ${m[1]}-${m[2]}; nothing before that is counted`;
}

// 设备上报合计为 0 时，「没人认领的用量」表上方的提醒；不为 0 返回 ''。
export function reconZeroNote(reported, lang) {
  if (reported !== 0) return '';
  return lang === 'zh' ? '设备还没有上报用量，下面「没人认领的用量」不可信' : 'Devices have not reported any usage yet, so the unclaimed usage below is not reliable';
}

// 曲线上「今天」那个点的标注：{idx, value, text}。今天不在这个月、或今天没有点，返回 null。
export function todayMark(daily, today, asOf, lang) {
  const idx = (daily || []).findIndex((x) => x.day === today);
  if (idx < 0 || daily[idx].credit == null) return null;
  return { idx, value: daily[idx].credit, text: lang === 'zh' ? `今天截至 ${asOf}` : `Today until ${asOf}` };
}

// 月底预测卡片底部的口径说明
export function forecastNote(t) {
  return t('还能借的额度（没停借、没移出的号，上限减已用）对比「近 7 天日均 × 到月底剩余天数」；日均按有记录的天数算，不算周末和节假日；额度每月 1 号重置',
    'Remaining lendable quota (accounts not stopped or removed: limit minus used) against "last-7-day average × days left this month". The average uses only days that have records; weekends and holidays are ignored. Quota resets on the 1st');
}
