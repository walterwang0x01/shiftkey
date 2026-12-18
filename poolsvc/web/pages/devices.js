export const title = '服务器';

const STATUS = { active: '正常', pending_transfer: '待转交' };

export async function render(root, ctx) {
  const { h } = ctx;
  const admin = '/api/v1/admin/servers';
  const msg = h('p', { class: 'error', 'data-testid': 'servers-message' });
  const reload = async () => { root.replaceChildren(); await render(root, ctx); };
  const act = async (fn) => {
    try { await fn(); await reload(); } catch (e) { msg.textContent = e.message; }
  };

  const list = await ctx.api(admin);
  const pend = ctx.isAdmin ? await ctx.api(admin + '/pending') : { items: [] };
  const people = ctx.isAdmin ? (await ctx.api('/api/v1/web/people?limit=100')).items.filter((p) => p.status === 'active' && p.person_id !== 'server-pool') : [];
  const ownerSelect = (id) => h('select', { 'data-testid': id }, ...people.map((p) => h('option', { value: p.person_id }, p.name)));

  const cmd = h('pre', { 'data-testid': 'servers-command', hidden: true });
  const nameInput = h('input', { 'data-testid': 'servers-name-input', placeholder: '服务器名称', maxlength: 64 });
  const owner = ownerSelect('servers-owner-select');
  const addBox = ctx.isAdmin ? h('p', {}, nameInput, owner, h('button', {
    'data-testid': 'servers-add-button',
    onclick: () => act2(async () => {
      const r = await ctx.api(admin + '/codes', { method: 'POST', body: { name: nameInput.value, owner_person_id: owner.value } });
      cmd.textContent = '在服务器上运行（10 分钟内有效，只能用一次）：\n' + r.command + '\n用完后请清掉 shell 历史里的这一行。';
      cmd.hidden = false;
    }),
  }, '添加服务器'), cmd) : null;
  // 生成命令后不刷新页面，否则命令会消失
  const act2 = async (fn) => { try { msg.textContent = ''; await fn(); } catch (e) { msg.textContent = e.message; } };

  const pendingRows = pend.items.map((r) => h('tr', { 'data-testid': 'servers-pending-' + r.request_id },
    h('td', {}, r.name), h('td', {}, r.owner_name), h('td', {}, r.reported_name + '（' + r.reported_os + '，设备自报，仅供参考）'), h('td', {}, r.requested_at),
    h('td', {},
      h('button', { 'data-testid': 'servers-approve-' + r.request_id, onclick: () => act(() => ctx.api(admin + '/requests/' + r.request_id + '/approve', { method: 'POST' })) }, '批准'),
      h('button', { 'data-testid': 'servers-reject-' + r.request_id, onclick: () => act(() => ctx.api(admin + '/requests/' + r.request_id + '/reject', { method: 'POST' })) }, '拒绝'))));

  const rows = list.items.map((s) => {
    const sel = ownerSelect('servers-transfer-select-' + s.device_id);
    return h('tr', { 'data-testid': 'servers-row-' + s.device_id },
      h('td', {}, s.name), h('td', {}, s.os), h('td', {}, s.owner_name || ''),
      h('td', {}, s.revoked ? '已吊销' : (STATUS[s.status] || s.status)), h('td', {}, s.last_renew_at || '没有上报'),
      h('td', {}, ctx.isAdmin && !s.revoked ? [sel, h('button', {
        'data-testid': 'servers-transfer-' + s.device_id,
        onclick: () => act(() => ctx.api(admin + '/' + encodeURIComponent(s.device_id) + '/transfer', { method: 'POST', body: { owner_person_id: sel.value } })),
      }, '转交'), h('button', {
        'data-testid': 'servers-revoke-' + s.device_id,
        onclick: () => { if (confirm('吊销 ' + s.name + '？')) act(() => ctx.api('/api/v1/admin/devices/' + encodeURIComponent(s.device_id) + '/revoke', { method: 'POST' })); },
      }, '吊销')] : ''));
  });
  const table = (head, body, id, empty) => body.length
    ? h('table', { 'data-testid': id }, h('tr', {}, head.map((t) => h('th', {}, t))), body)
    : h('p', { class: 'muted' }, empty);

  root.append(addBox, msg,
    h('h3', {}, '待批准'),
    table(['名称', '负责人', '设备自报', '申请时间', '操作'], pendingRows, 'servers-pending-table', '没有待批准的设备。'),
    h('h3', {}, '服务器'),
    table(['名称', '系统', '负责人', '状态', '最后上报', '操作'], rows, 'servers-table', '还没有服务器。点「添加服务器」，在服务器上粘贴命令。'));
}
