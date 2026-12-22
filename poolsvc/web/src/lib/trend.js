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
