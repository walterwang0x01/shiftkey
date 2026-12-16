export const title = '总览';

export async function render(root, ctx) {
  const { h } = ctx;
  const d = await ctx.api('/api/v1/web/overview');
  const card = (id, label, value) => h('div', { class: 'card', 'data-testid': 'overview-' + id }, label, h('b', {}, value));
  root.append(
    h('div', { class: 'cards' },
      card('available', '可借号数', d.available_accounts),
      card('stopped', '停借号数', d.stopped_accounts),
      card('relogin', '需重新登录', d.needs_relogin_accounts),
      card('devices', '在线设备数', d.online_devices),
      card('usage', '本月全池用量', d.month_usage_total)),
    h('h3', {}, '未处理告警'),
    d.open_alerts.length === 0
      ? h('p', { class: 'muted', 'data-testid': 'overview-no-alerts' }, '没有未处理告警')
      : h('table', { 'data-testid': 'overview-alerts' },
          h('tr', {}, h('th', {}, '类型'), h('th', {}, '对象'), h('th', {}, '发生时间')),
          d.open_alerts.map((a) => h('tr', {}, h('td', {}, a.type), h('td', {}, a.target), h('td', {}, a.triggered_at)))));
}
