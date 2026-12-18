// 修改密码：用户名密码登录的人改自己的密码。飞书登录的人没有本地密码，只看到提示。
export const title = '修改密码';

export async function render(root, ctx) {
  const { h, ui } = ctx;
  const info = await ctx.api('/api/v1/web/password');
  if (!info.local_login) {
    root.append(h('p', { class: 'muted', 'data-testid': 'password-feishu-only' }, '你是用飞书登录的，没有本地密码，不需要在这里修改。'));
    return;
  }
  const msg = h('p', { class: 'muted', 'data-testid': 'password-message' });
  const field = (name, label, auto) => h('label', { class: 'f' }, h('span', {}, label),
    h('input', { type: 'password', name, autocomplete: auto, 'data-testid': 'password-' + name }));
  const current = field('current_password', '当前密码', 'current-password');
  const next = field('new_password', '新密码（10 到 128 个字符）', 'new-password');
  const again = field('new_password_again', '再输一次新密码', 'new-password');
  const value = (label) => label.querySelector('input').value;

  async function submit(ev) {
    ev.preventDefault();
    if (value(next) !== value(again)) { msg.textContent = '两次输入的新密码不一样'; return; }
    try {
      const d = await ctx.api('/api/v1/web/password', {
        method: 'PUT', body: { current_password: value(current), new_password: value(next) },
      });
      for (const l of [current, next, again]) l.querySelector('input').value = '';
      ctx.mustChangePassword = false;
      notice.hidden = true;
      msg.textContent = '密码已修改' + (d.other_sessions_ended ? '，其他 ' + d.other_sessions_ended + ' 处登录已退出' : '');
    } catch (e) {
      msg.textContent = e.message;
    }
  }

  const notice = h('div', { class: 'banner amber', 'data-testid': 'password-must-change', hidden: !info.must_change },
    '你还在用系统生成的初始密码，请先改成自己的密码。');
  root.append(
    ui.page('修改密码', '只对用账号密码登录的人显示；飞书登录的人没有这一页'),
    h('p', {}, '用户名：', h('b', { 'data-testid': 'password-username' }, info.username)),
    notice,
    h('form', { class: 'card narrow', 'data-testid': 'password-form', onsubmit: submit },
      current, next, again, h('button', { type: 'submit', class: 'btn pri', 'data-testid': 'password-submit' }, '修改密码')),
    msg);
}
