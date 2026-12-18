import { openDrawer } from '/web/dev_settings.js';

export const title = '服务器';

const STATUS = { active: ['正常', 'green'], pending_transfer: ['待转交', 'amber'] };

export async function render(root, ctx) {
  const { h, ui } = ctx;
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

  // 生成命令后不刷新页面，否则命令会消失
  const cmdBox = h('div', { hidden: true });
  const nameInput = h('input', { type: 'text', 'data-testid': 'servers-name-input', placeholder: '服务器名称（如 dev-server-01）', maxlength: 64 });
  const owner = ownerSelect('servers-owner-select');
  let timer = null;
  const act2 = async (fn) => { try { msg.textContent = ''; await fn(); } catch (e) { msg.textContent = e.message; } };

  function showCommand(r) {
    const left = h('span', { 'data-testid': 'servers-countdown' });
    const tick = () => {
      const s = Math.max(0, Math.round((Date.parse(r.expires_at) - Date.now()) / 1000));
      left.textContent = s ? '剩 ' + String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0') : '已过期，请重新生成';
      if (!s || !left.isConnected) clearInterval(timer);
    };
    clearInterval(timer);
    cmdBox.replaceChildren(
      h('div', { class: 'sm mut' }, '在服务器上运行（10 分钟内有效，只能用一次，', left, '）：'),
      h('pre', { class: 'cmd', 'data-testid': 'servers-command' }, r.command),
      h('div', { class: 'hint' }, '用完后请清掉 shell 历史里的这一行。'));
    cmdBox.hidden = false;
    tick();
    timer = setInterval(tick, 1000);
  }

  const addBox = ctx.isAdmin ? h('div', { class: 'card' }, h('b', {}, '添加服务器'),
    h('div', { class: 'steps' },
      h('div', { class: 's' }, h('b', {}, '① 生成命令'), '填名称、选负责人，点按钮'),
      h('div', { class: 's' }, h('b', {}, '② 在服务器上粘贴'), '10 分钟内有效，只能用一次'),
      h('div', { class: 's' }, h('b', {}, '③ 回到这里批准'), '在下面「待批准」点批准')),
    h('div', { class: 'row' }, nameInput, owner, h('button', {
      class: 'btn pri', 'data-testid': 'servers-add-button',
      onclick: () => act2(async () => {
        showCommand(await ctx.api(admin + '/codes', { method: 'POST', body: { name: nameInput.value, owner_person_id: owner.value } }));
      }),
    }, '生成命令')), cmdBox) : null;

  const pendingRows = pend.items.map((r) => h('tr', { 'data-testid': 'servers-pending-' + r.request_id },
    h('td', {}, r.name), h('td', {}, r.owner_name), h('td', {}, r.reported_name + '（' + r.reported_os + '，设备自报，仅供参考）'), h('td', {}, ui.when(r.requested_at)),
    h('td', {},
      h('button', { class: 'btn blue sm', 'data-testid': 'servers-approve-' + r.request_id, onclick: () => act(() => ctx.api(admin + '/requests/' + r.request_id + '/approve', { method: 'POST' })) }, '批准'), ' ',
      h('button', { class: 'btn danger sm', 'data-testid': 'servers-reject-' + r.request_id, onclick: () => act(() => ctx.api(admin + '/requests/' + r.request_id + '/reject', { method: 'POST' })) }, '拒绝'))));

  const rows = list.items.map((s) => {
    const sel = ownerSelect('servers-transfer-select-' + s.device_id);
    const st = s.revoked ? ['已吊销', 'red'] : (STATUS[s.status] || [s.status, '']);
    return h('tr', { class: s.revoked ? 'dim' : '', 'data-testid': 'servers-row-' + s.device_id },
      h('td', {}, h('b', {}, s.name)), h('td', {}, s.os), h('td', {}, s.owner_name || ''),
      h('td', {}, ui.chip(st[0], st[1])), h('td', { class: 'sm' }, ui.when(s.last_renew_at, '没有上报')),
      h('td', {}, ctx.isAdmin && !s.revoked ? [sel, ' ', h('button', {
        class: 'btn sm', 'data-testid': 'servers-transfer-' + s.device_id,
        onclick: () => act(() => ctx.api(admin + '/' + encodeURIComponent(s.device_id) + '/transfer', { method: 'POST', body: { owner_person_id: sel.value } })),
      }, '转交'), ' ', h('button', {
        class: 'btn danger sm', 'data-testid': 'servers-revoke-' + s.device_id,
        onclick: () => { if (confirm('吊销 ' + s.name + '？')) act(() => ctx.api('/api/v1/admin/devices/' + encodeURIComponent(s.device_id) + '/revoke', { method: 'POST' })); },
      }, '吊销'), ' ', h('button', {
        class: 'btn sm', 'data-testid': 'servers-settings-' + s.device_id, onclick: () => openDrawer(ctx, s, reload),
      }, '设置')] : ''));
  });
  const table = (head, body, id, emptyNode) => body.length
    ? h('table', { 'data-testid': id }, h('thead', {}, h('tr', {}, head.map((t) => h('th', {}, t)))), h('tbody', {}, body))
    : emptyNode;

  ui.put(root, ui.page('服务器', '没有浏览器的机器（比如远程开发机）加入号池'), addBox, msg,
    h('h3', { class: 'sec' }, '待批准 ', pend.items.length ? ui.chip(String(pend.items.length), 'amber') : null),
    table(['名称', '负责人', '设备自报（仅供参考）', '申请时间', '操作'], pendingRows, 'servers-pending-table',
      h('p', { class: 'muted' }, '没有待批准的设备。')),
    h('h3', { class: 'sec' }, '服务器'),
    table(['名称', '系统', '负责人', '状态', '最后上报', '操作'], rows, 'servers-table',
      ui.empty('还没有服务器', '在上面填名称、点「生成命令」，把命令粘贴到服务器上。', null, 'servers-empty')));
}
