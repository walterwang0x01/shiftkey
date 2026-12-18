export const title = '账号';

const STATUS = { available: ['可借', 'green'], needs_relogin: ['需重新登录', 'red'], disabled: ['已停用', ''] };

export async function render(root, ctx) {
  const { h, ui } = ctx;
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
  // 入池弹窗在 add_account.js 里，点的时候才加载
  const openAdd = () => import('/web/add_account.js').then((m) => m.addAccount(reload)).catch((e) => { msg.textContent = e.message; });

  // ---- 弹窗：改标签、移出 ----
  function labelsDialog(a) {
    const input = h('input', { type: 'text', class: 'wide', value: a.labels.join(','), 'data-testid': 'accounts-labels-input' });
    const m = ui.modal('改标签 · ' + a.alias,
      h('label', { class: 'f' }, h('span', {}, '标签，用逗号分隔'), input),
      h('div', { class: 'row' },
        h('button', {
          class: 'btn pri', 'data-testid': 'accounts-labels-save',
          onclick: () => {
            const labels = input.value.split(',').map((s) => s.trim()).filter(Boolean);
            m.close();
            act(() => ctx.api(base + encodeURIComponent(a.account_id) + '/labels', { method: 'PUT', body: { labels } }));
          },
        }, '保存'),
        h('button', { class: 'btn', 'data-testid': 'accounts-labels-cancel', onclick: () => m.close() }, '取消')));
  }

  function removeDialog(a) {
    const m = ui.modal('移出 ' + a.alias + '？',
      ui.banner('red', '正在用它的 ', h('b', {}, String(a.device_count)),
        ' 台设备会被收回，下次续租时换号。令牌从池里删除，不能恢复，再入池要重新 push。'),
      h('div', { class: 'row' },
        h('button', {
          class: 'btn danger', 'data-testid': 'accounts-remove-confirm',
          onclick: () => { m.close(); act(() => ctx.api(base + encodeURIComponent(a.account_id) + '/remove', { method: 'POST' })); },
        }, '确认移出'),
        h('button', { class: 'btn', 'data-testid': 'accounts-remove-cancel', onclick: () => m.close() }, '取消')));
  }

  function overage(a) {
    const on = !a.allow_overage;
    const text = on
      ? '允许 ' + a.alias + ' 借进付费超额？会产生真实费用。这里只改号池的借出规则，不改 Kiro 侧的超额设置；'
        + '每月重置日自动关回。'
      : '关闭 ' + a.alias + ' 的允许超额？用到套餐上限就停借。';
    if (!confirm(text)) return;
    act(() => ctx.api(base + encodeURIComponent(a.account_id) + '/overage', { method: 'POST', body: { allow: on } }));
  }

  // ---- 区域格 ----
  const pctOf = (s) => (s.limit > 0 ? Math.round((s.used / s.limit) * 1000) / 10 : 0);
  const kindOf = (s) => (s.overage > 0 ? 'red' : (pctOf(s) >= 95 ? 'amber' : ''));
  const regionsSeen = [...new Set(items.flatMap((a) => (a.slots || []).map((s) => s.region)))]
    .sort((x, y) => (x === '') - (y === '') || (y === 'us-east-1') - (x === 'us-east-1') || x.localeCompare(y));

  function cell(a, region) {
    const s = (a.slots || []).find((x) => x.region === region);
    if (!s) return h('div', { class: 'cell empty' }, '没开');
    if (!s.reading_at) return h('div', { class: 'cell empty' }, '读不到额度');
    const kind = kindOf(s);
    const users = s.users.length
      ? s.users.map((u) => ui.chip(u.person_name + (u.devices.length ? ' · ' + u.devices.join('、') : ''), 'blue'))
      : [h('span', { class: 'sm mut' }, '没人在用')];
    const used = s.overage > 0
      ? h('span', { class: 't red' }, '超额 +' + ui.fmt(s.overage) + '　已用 ' + ui.fmt(s.used))
      : h('span', { class: 't' }, '已用 ' + pctOf(s) + '% · 剩 ' + ui.fmt(Math.max(0, s.limit - s.used)));
    return h('div', { class: 'cell' + (s.users.length ? ' using' : ''), 'data-testid': 'accounts-slot-' + a.account_id + '-' + (s.region || 'none') },
      ui.bar(pctOf(s), kind), used,
      h('div', { class: 'sm mut' }, (s.reset_at ? s.reset_at + ' 重置 · ' : '') + '读数 ' + ui.when(s.reading_at),
        s.reading_stale ? ui.chip('已过期', 'amber') : null),
      h('div', {}, users),
      s.lendable ? null : h('div', { class: 'sm' }, ui.chip('不借：' + s.why_text, s.block_reason === 'stop_line' || s.block_reason === 'needs_relogin' ? 'red' : 'amber')));
  }

  const adminButtons = (a) => ctx.isAdmin ? h('td', { class: 'nowrap' },
    h('button', { class: 'btn sm', 'data-testid': 'accounts-labels-' + a.account_id, onclick: () => labelsDialog(a) }, '改标签'), ' ',
    a.status === 'needs_relogin'
      ? h('button', { class: 'btn blue sm', 'data-testid': 'accounts-relogin-' + a.account_id, onclick: openAdd }, '重新登录') : null, ' ',
    h('button', { class: 'btn sm', 'data-testid': 'accounts-overage-' + a.account_id, onclick: () => overage(a) },
      a.allow_overage ? '关闭超额' : '允许超额'), ' ',
    h('button', { class: 'btn danger sm', 'data-testid': 'accounts-remove-' + a.account_id, onclick: () => removeDialog(a) }, '移出')) : null;

  const head = ['账号', '状态', ...regionsSeen.map(ui.regionLabel), '设备', '最后被借'].map((t) => h('th', {}, t));
  if (ctx.isAdmin) head.push(h('th', {}, '操作'));

  const rows = items.map((a) => {
    const st = STATUS[a.status] || [a.status, ''];
    const max = a.max_devices || (a.slots[0] || {}).max_devices || 3;
    return h('tr', { class: a.status === 'available' ? '' : 'dim', 'data-testid': 'accounts-row-' + a.account_id },
      h('td', {}, h('b', {}, a.alias), h('div', {}, a.labels.length ? a.labels.map((l) => ui.chip(l)) : h('span', { class: 'sm mut' }, '没标签')),
        h('div', {}, a.allow_overage ? ui.chip('允许超额', 'amber') : null, a.in_review ? ui.chip('闲置复核', 'amber') : null)),
      h('td', { class: 'nowrap' }, ui.chip(st[0], st[1])),
      ...regionsSeen.map((r) => h('td', {}, cell(a, r))),
      h('td', { 'data-testid': 'accounts-lend-' + a.account_id },
        a.device_count + ' / ' + max, ' ', a.why === 'devices_full' ? ui.chip('已满', 'amber') : null),
      h('td', { class: 'sm mut nowrap' }, ui.when(a.last_borrowed_at, '从未')),
      adminButtons(a));
  });

  // ---- 顶部摘要、两张大卡 ----
  const slots = items.flatMap((a) => (a.slots || []).filter((s) => s.reading_at).map((s) => ({ a, s })));
  const overSlots = slots.filter((x) => x.s.overage > 0);
  const staleAccounts = items.filter((a) => (a.slots || []).some((s) => s.reading_stale)).length;
  const summary = [];
  if (overSlots.length) summary.push('超额 ' + overSlots.length + ' 格 · 超额合计 +' + ui.fmt(overSlots.reduce((t, x) => t + x.s.overage, 0)));
  if (staleAccounts) summary.push(staleAccounts + ' 个号读数已过期（超过 2 小时）');

  function big(x, label, over) {
    const { a, s } = x;
    const p = pctOf(s);
    const inner = over
      ? [h('span', {}, '超额'), h('br'), h('b', { class: 'red' }, '+' + ui.fmt(s.overage)), h('br'), h('span', {}, '/ ' + ui.fmt(s.limit))]
      : [h('span', {}, '剩'), h('br'), h('b', {}, ui.fmt(Math.max(0, s.limit - s.used))), h('br'), h('span', {}, '/ ' + ui.fmt(s.limit))];
    return h('div', { class: 'card cur' + (over ? ' over' : ''), 'data-testid': over ? 'accounts-big-over' : 'accounts-big-top' },
      ui.ring(Math.min(100, p), kindOf(s), ...inner),
      h('div', {},
        h('div', { class: 'sm mut' }, label + ' · ' + (s.region || '区域未读到')),
        h('div', {}, h('b', {}, a.alias), ' ', s.users.length ? ui.chip(s.users.length + ' 人在用', 'blue') : null,
          s.lendable ? null : ui.chip('停借', 'red')),
        h('div', { class: 'pct' + (over ? ' red' : '') }, p + '%'),
        h('div', { class: 'sm mut' }, '已用 ' + ui.fmt(s.used) + (s.reset_at ? ' · ' + s.reset_at + ' 重置' : '') + ' · ' + ui.when(s.reading_at) + ' 读取')));
  }
  const top = slots.slice().sort((x, y) => pctOf(y.s) - pctOf(x.s))[0];
  const worst = overSlots.slice().sort((x, y) => y.s.overage - x.s.overage)[0];
  const bigs = [top ? big(top, '用得最多的号', false) : null, worst && worst !== top ? big(worst, '超额最多', true) : null].filter(Boolean);

  const joinHelp = h('p', { class: 'muted', 'data-testid': 'accounts-join-help', hidden: true },
    '入池要在已登录该账号的机器上执行：sk pool push（批量用 sk pool import）。网页不收账号令牌。');

  root.append(
    ui.page('账号', '池里每个号、每个区域各自的额度，谁在用',
      ctx.isAdmin ? h('p', {}, h('button', { class: 'btn pri', 'data-testid': 'accounts-add-button', onclick: openAdd }, '＋ 入池新账号'), ' ',
        h('button', { class: 'btn', 'data-testid': 'accounts-join-button', onclick: () => { joinHelp.hidden = !joinHelp.hidden; } }, '命令行入池'),
        joinHelp) : null),
    msg,
    summary.length ? ui.banner('amber', summary.join(' · ')) : null,
    bigs.length ? h('div', { class: 'bigs' }, ...bigs) : null,
    h('h3', { class: 'sec' }, '池里的账号 ', ui.chip(String(items.length)),
      h('small', {}, '每个区域的额度分开算 · 每号最多同时给若干台设备用（两个区域合计）'), h('span', { class: 'sp' }),
      h('button', { class: 'btn sm', 'data-testid': 'accounts-refresh', onclick: reload }, '刷新')),
    items.length
      ? h('table', { 'data-testid': 'accounts-table' }, h('thead', {}, h('tr', {}, head)), h('tbody', {}, rows))
      : ui.empty('池里还没有账号', '先入池一个号，设备才有号可借。',
        ctx.isAdmin ? h('button', { class: 'btn pri', 'data-testid': 'accounts-empty-add', onclick: openAdd }, '＋ 入池新账号') : null,
        'accounts-empty'),
    items.length ? null : h('p', { class: 'sm mut' }, '三种方式：页面登录加号 · 上传 .skex 文件 · 在已登录的电脑上运行 ', h('code', {}, 'sk pool push')));
}
