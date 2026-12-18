export const title = '总览';

// 告警类型 -> [名字, 颜色, 建议下一步]
const ALERTS = {
  token_invalid: ['号需重新登录', 'red', '在「账号」页点它的「重新登录」'],
  pool_low: ['可借号偏少', 'amber', '到「账号」页入池新号'],
  account_stopped: ['号到停借线', 'amber', '等额度重置，或到「账号」页入池新号'],
  device_offline: ['设备长时间没续租', 'amber', '到「服务器」或「人员和设备」页看这台机器'],
  recon_diff_high: ['对账差额偏高', 'amber', '到「报告」页看每号差额'],
  feishu_sync_failed: ['飞书同步失败', 'red', '到「敏感参数」页检查飞书应用 ID 和密钥'],
  admin_group_small: ['管理员群人数太少', 'amber', '到「敏感参数」页检查管理员飞书群 ID'],
};

export async function render(root, ctx) {
  const { h, ui } = ctx;
  const d = await ctx.api('/api/v1/web/overview');
  const stat = (id, label, value, kind) => h('div', { class: 'card stat ' + (kind || ''), 'data-testid': 'overview-' + id },
    h('b', {}, ui.fmt(value)), h('div', { class: 'l' }, label));
  const slots = d.regions.reduce((t, r) => t + r.available_slots, 0);
  const total = d.regions.reduce((t, r) => t + r.total_slots, 0);

  const notes = [];
  if (total === 0) {
    notes.push(ui.empty('池里还没有账号', '先入池一个号，设备才有号可借。',
      ctx.isAdmin ? h('a', { class: 'btn pri', href: '#accounts', 'data-testid': 'overview-go-accounts' }, '去「账号」页入池') : null,
      'overview-empty'));
  } else if (slots <= 4) {
    notes.push(ui.banner('amber', '池里可借的格子只剩 ' + slots + ' 个。到「账号」页入池，或把需重新登录的号重新登录。 ',
      h('a', { href: '#accounts', 'data-testid': 'overview-low-link' }, '去账号页 →')));
  }

  const regionRows = d.regions.map((r) => h('tr', { 'data-testid': 'overview-region-' + (r.region || 'none') },
    h('td', {}, ui.regionLabel(r.region)), h('td', {}, r.available_slots + ' / ' + r.total_slots),
    h('td', {}, ui.fmt(r.used_sum) + ' / ' + ui.fmt(r.limit_sum)),
    h('td', {}, r.overage_sum > 0 ? ui.chip('+' + ui.fmt(r.overage_sum), 'red') : h('span', { class: 'mut' }, '0'))));

  const alertRows = d.open_alerts.map((a) => {
    const [name, kind, next] = ALERTS[a.type] || [a.type, '', ''];
    return h('tr', {}, h('td', {}, ui.chip(name, kind)), h('td', {}, a.target || '池'), h('td', {}, ui.when(a.triggered_at)),
      h('td', { class: 'mut' }, next));
  });

  root.append(
    ui.page('总览', '池子现在够不够用，有没有要处理的事'),
    h('div', { class: 'cards' },
      stat('available', '可借号', d.available_accounts),
      stat('stopped', '停借号（到线了）', d.stopped_accounts, d.stopped_accounts ? 'warn' : ''),
      stat('relogin', '需重新登录', d.needs_relogin_accounts, d.needs_relogin_accounts ? 'bad' : ''),
      stat('devices', '在线设备（2 小时内续租）', d.online_devices),
      stat('usage', '本月全池用量', d.month_usage_total)),
    ...notes,
    total ? h('h3', { class: 'sec' }, '各区域额度', h('small', {}, '每个号每个区域一份')) : null,
    total ? h('div', { class: 'card' }, h('table', { 'data-testid': 'overview-regions' },
      h('thead', {}, h('tr', {}, ...['区域', '可借格', '已用合计 / 上限合计', '超额合计'].map((t) => h('th', {}, t)))),
      h('tbody', {}, regionRows))) : null,
    h('h3', { class: 'sec' }, '未处理告警', h('small', {}, '处理后会从这里消失')),
    d.open_alerts.length === 0
      ? ui.banner('green', h('span', { 'data-testid': 'overview-no-alerts' }, '现在没有要处理的事'))
      : h('table', { 'data-testid': 'overview-alerts' },
        h('thead', {}, h('tr', {}, ...['类型', '对象', '发生时间', '建议下一步'].map((t) => h('th', {}, t)))),
        h('tbody', {}, alertRows)));
}
