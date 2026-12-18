// 敏感参数：飞书应用、告警机器人等不进仓库的参数，在这里单独配置。只有管理员能看和改。
// 密钥类的项接口不返回原值，页面只显示「已设置」；输入框不回填，留空不改。
export const title = '敏感参数';

const LABELS = {
  public_url: ['服务公网地址', 'https:// 开头，飞书登录回调用它拼地址'],
  feishu_app_id: ['飞书应用 ID', '飞书开放平台里应用的 App ID'],
  feishu_app_secret: ['飞书应用密钥', '飞书开放平台里应用的 App Secret'],
  feishu_admin_group: ['管理员飞书群 ID', '群里的人是管理员'],
  feishu_viewer_group: ['查看者飞书群 ID', '群里的人是查看者'],
  alert_webhook: ['告警群机器人地址', 'https:// 开头的群机器人 Webhook'],
};
const SOURCE = { page: ['已设置（本页）', 'green'], startup: ['已设置（启动配置）', 'green'], none: ['未设置', 'amber'] };

export async function render(root, ctx) {
  const { h, ui } = ctx;
  if (!ctx.isAdmin) {
    root.append(h('p', { class: 'muted', 'data-testid': 'settings-admin-only' }, '只有管理员能查看和修改敏感参数。'));
    return;
  }
  const msg = h('p', { class: 'muted', 'data-testid': 'settings-message' });
  const body = h('tbody', { 'data-testid': 'settings-rows' });

  async function send(payload, done) {
    try {
      const d = await ctx.api('/api/v1/admin/sensitive', { method: 'PUT', body: payload });
      msg.textContent = done;
      fill(d.items);
    } catch (e) {
      msg.textContent = e.message;
    }
  }

  function row(it) {
    const [label, hint] = LABELS[it.key] || [it.key, ''];
    const input = h('input', {
      type: it.secret ? 'password' : 'text', autocomplete: 'off', size: 40,
      placeholder: it.secret ? (it.set ? '输入新值替换，留空不改' : '输入值') : (it.value || '输入值'),
      'data-testid': 'settings-input-' + it.key,
    });
    const save = h('button', {
      class: 'btn sm', 'data-testid': 'settings-save-' + it.key,
      onclick: () => {
        if (!input.value.trim()) { msg.textContent = '请先输入 ' + label; return; }
        send({ changes: { [it.key]: input.value } }, '已保存 ' + label);
      },
    }, '保存');
    const clear = it.source === 'page'
      ? h('button', {
        class: 'btn sm', 'data-testid': 'settings-clear-' + it.key,
        onclick: () => {
          if (!confirm('清除本页设置的 ' + label + '？会回到启动配置的值。')) return;
          send({ clear: [it.key] }, '已清除 ' + label);
        },
      }, '清除')
      : '';
    const current = it.secret ? (it.set ? '（不显示）' : '') : (it.value || '');
    return h('tr', { 'data-testid': 'settings-row-' + it.key },
      h('td', {}, label, h('div', { class: 'hint' }, hint)),
      h('td', { 'data-testid': 'settings-state-' + it.key }, ui.chip(...(SOURCE[it.source] || [it.source, ''])),
        it.updated_at ? h('div', { class: 'hint' }, ui.when(it.updated_at)) : ''),
      h('td', { 'data-testid': 'settings-value-' + it.key }, current),
      h('td', {}, input, ' ', save, ' ', clear));
  }

  function fill(items) {
    body.replaceChildren(...items.map(row));
  }

  root.append(
    ui.page('敏感参数', '飞书应用、告警机器人等不进仓库的参数。只有管理员能看和改'),
    ui.banner('amber',
      '这里设的值加密存在服务器的数据库里，不进代码仓库，优先于启动配置，保存后马上生效。'
      + '密钥类的项保存后不再显示原值，输入框留空就是不改。改飞书应用 ID、密钥或公网地址会影响飞书登录：已登录的会话不受影响，'
      + '填错了可以在这里改回；如果没人能登录，在服务器上运行 python3 -m poolsvc.main clear-sensitive 后重启服务。'),
    msg,
    h('table', {},
      h('thead', {}, h('tr', {}, ...['参数', '状态', '当前值', '修改'].map((t) => h('th', {}, t)))),
      body));
  const d = await ctx.api('/api/v1/admin/sensitive');
  fill(d.items);
}
