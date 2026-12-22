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

// 告警「对象」：有名字显示名字；号或设备已删掉显示「已删除的号/设备（…后4位）」；池级告警没有对象
export function alertTargetText(a, lang) {
  if (!a.target_kind) return a.target ? '' : (lang === 'zh' ? '池' : 'Pool');
  if (a.target_name) return a.target_name;
  const tail = '（…' + String(a.target || '').slice(-4) + '）';
  const zh = lang === 'zh';
  if (a.target_kind === 'device') return (zh ? '已删除的设备' : 'Deleted device ') + tail;
  return (zh ? '已删除的号' : 'Deleted account ') + tail;
}
