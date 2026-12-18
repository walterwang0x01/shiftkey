export const title = '账号';

const STATUS = { available: '可借', needs_relogin: '需重新登录', disabled: '已停用' };

export async function render(root, ctx) {
  const { h } = ctx;
  const items = [];
  let cursor = '';
  do {
    const d = await ctx.api('/api/v1/web/accounts?limit=500' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''));
    items.push(...d.items);
    cursor = d.next_cursor || '';
  } while (cursor);

  const msg = h('p', { class: 'error', 'data-testid': 'accounts-message' });
  const reload = async () => { root.replaceChildren(); await render(root, ctx); };
  const act = async (fn) => {
    try { await fn(); await reload(); } catch (e) { msg.textContent = e.message; }
  };
  const base = '/api/v1/admin/accounts/';

  const rowButtons = (a) => ctx.isAdmin ? h('td', {},
    h('button', {
      'data-testid': 'accounts-labels-' + a.account_id,
      onclick: () => {
        const text = prompt('标签，用逗号分隔', a.labels.join(','));
        if (text === null) return;
        const labels = text.split(',').map((s) => s.trim()).filter(Boolean);
        act(() => ctx.api(base + encodeURIComponent(a.account_id) + '/labels', { method: 'PUT', body: { labels } }));
      },
    }, '改标签'),
    h('button', {
      'data-testid': 'accounts-overage-' + a.account_id,
      onclick: () => {
        const on = !a.allow_overage;
        const text = on
          ? '允许 ' + a.alias + ' 借进付费超额？会产生真实费用。这里只改号池的借出规则，不改 Kiro 侧的超额设置；'
            + '每月重置日自动关回。'
          : '关闭 ' + a.alias + ' 的允许超额？用到套餐上限就停借。';
        if (!confirm(text)) return;
        act(() => ctx.api(base + encodeURIComponent(a.account_id) + '/overage', { method: 'POST', body: { allow: on } }));
      },
    }, a.allow_overage ? '关闭超额' : '允许超额'),
    h('button', {
      'data-testid': 'accounts-remove-' + a.account_id,
      onclick: () => {
        if (!confirm('移出 ' + a.alias + '？正在用的设备会被收回。令牌将被删除，不能恢复，再入池要重新 push。')) return;
        act(() => ctx.api(base + encodeURIComponent(a.account_id) + '/remove', { method: 'POST' }));
      },
    }, '移出')) : null;

  const head = ['别名', '标签', '状态', '借出', '已用', '上限', '超额', '在用设备', '谁在用', '读数时间', '最后被借', '闲置复核']
    .map((t) => h('th', {}, t));
  if (ctx.isAdmin) head.push(h('th', {}, '操作'));

  const who = (users) => users.map((u) => u.person_name + (u.devices.length ? '（' + u.devices.join('、') + '）' : '')).join('；');
  const reading = (x) => (x.reading_at || '无') + (x.reading_stale ? '（已过期）' : '');
  const lendText = (x) => x.lendable ? '可借' : ('不借：' + (x.why_text || ''));
  const regionName = (sl) => sl.region_known ? sl.region : '区域未读到';
  const cols = head.length;
  // 点开一个账号：每个区域一行（已用、上限、超额、读数时间、在用设备）
  const slotRows = (a) => (a.slots || []).map((sl) => h('tr', {
    class: 'muted', hidden: true, 'data-testid': 'accounts-slot-' + a.account_id + '-' + (sl.region || 'none'),
  },
  h('td', {}, '  └ ' + regionName(sl)), h('td', {}, ''), h('td', {}, ''), h('td', {}, lendText(sl)),
  h('td', {}, sl.used), h('td', {}, sl.limit), h('td', {}, sl.overage), h('td', {}, sl.device_count),
  h('td', {}, who(sl.users)), h('td', {}, reading(sl)),
  h('td', { colspan: Math.max(1, cols - 10) }, '')));

  const rows = items.flatMap((a) => {
    const subs = slotRows(a);
    const toggle = subs.length ? h('button', {
      'data-testid': 'accounts-expand-' + a.account_id,
      onclick: () => subs.forEach((r) => { r.hidden = !r.hidden; }),
    }, '区域') : null;
    return [accountRow(a, toggle), ...subs];
  });

  function accountRow(a, toggle) { return h('tr', { 'data-testid': 'accounts-row-' + a.account_id },
    h('td', {}, a.alias, toggle ? ' ' : '', toggle),
    h('td', {}, a.labels.join(', ')),
    h('td', {}, STATUS[a.status] || a.status),
    h('td', { 'data-testid': 'accounts-lend-' + a.account_id }, lendText(a) + (a.allow_overage ? '（允许超额）' : '')),
    h('td', {}, a.used),
    h('td', {}, a.limit),
    h('td', {}, a.overage),
    h('td', {}, a.device_count),
    h('td', {}, who(a.users)),
    h('td', {}, reading(a)),
    h('td', {}, a.last_borrowed_at || '从未'),
    h('td', {}, a.in_review ? '是' : ''),
    rowButtons(a)); }

  const joinHelp = h('p', { class: 'muted', 'data-testid': 'accounts-join-help', hidden: true },
    '入池要在已登录该账号的机器上执行：sk pool push（批量用 sk pool import）。网页不收账号令牌。');
  root.append(
    ctx.isAdmin ? h('p', {}, h('button', {
      'data-testid': 'accounts-add-button',
      // 弹窗由 add_account.js 提供（window.poolAddAccount）；没装时只提示
      onclick: () => { if (window.poolAddAccount) window.poolAddAccount(); else msg.textContent = '功能未装'; },
    }, '添加账号'), ' ', h('button', {
      'data-testid': 'accounts-join-button',
      onclick: () => { joinHelp.hidden = !joinHelp.hidden; },
    }, '入池'), joinHelp) : null,
    msg,
    h('table', { 'data-testid': 'accounts-table' }, h('tr', {}, head), rows));
}
