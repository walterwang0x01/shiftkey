// 第一次登录的引导：总览页顶部一张卡，四步走一遍主要流程。关掉后记在服务端（按人），不再弹。
import { h, api } from '/web/app.js';

const ADMIN_STEPS = [
  ['入池第一个号', '到「账号」页点「＋ 入池新账号」，用页面登录、上传 .skex 或在电脑上运行 sk pool push。', 'accounts'],
  ['设池默认值', '到「自动切换设置」页定好自动切换、阈值、固定用量线，设备下次续租就会拿到。', 'settings-dev'],
  ['让人和服务器加入', '成员在自己电脑上运行 sk pool join；服务器到「服务器」页生成一次性命令，回来批准。', 'servers'],
  ['回总览看有没有要处理的事', '告警写着下一步点哪里；用量和对账在「报告」页。', 'overview'],
];
const READ_STEPS = [
  ['看总览', '池子够不够用、有没有告警。', 'overview'],
  ['看账号', '每个号每个区域的额度，谁在用。', 'accounts'],
  ['看人员和设备', '谁借着哪个号，本月用了多少。', 'people'],
  ['看报告和审计', '按月用量、对账差额，以及谁改了什么。', 'reports'],
];

export async function maybeTour(ctx, root) {
  let done = true;
  try { done = (await api('/api/v1/web/tour')).done; } catch (e) { return; }
  if (done) return;
  const steps = ctx.isAdmin ? ADMIN_STEPS : READ_STEPS;
  const card = h('div', { class: 'card tour', 'data-testid': 'tour' },
    h('b', {}, '第一次用？四步走一遍'),
    h('ol', {}, ...steps.map(([t, text, page]) => h('li', {}, h('b', {}, t + '：'), text, ' ',
      h('a', { href: '#' + page, 'data-testid': 'tour-go-' + page }, '去看看')))),
    h('button', {
      class: 'btn sm x', 'data-testid': 'tour-close',
      onclick: async () => {
        try { await api('/api/v1/web/tour', { method: 'PUT', body: { done: true } }); } catch (e) { /* 记不上也先关掉，下次再问 */ }
        card.remove();
      },
    }, '我知道了，不再显示'));
  root.prepend(card);
}
