// 纯函数：固定用量线（设备设置里的 amount）和池里各号总额的关系。不碰 DOM，node --test 能直接跑。
// 设备端 reached()（backend/pool_state.py）设了固定线就只看已用量是否到线，不再看百分比。
// 号的总额（套餐上限）比固定线小，已用量永远到不了这条线，设备自己就不会换号（号池服务端续租时按 95% 兜底）。

// 到不了固定线的号：没移出、上限已知（> 0）、所有已知上限都小于固定线。返回 [{alias, limit}]。
export function unreachableAccounts(amount, accounts) {
  if (!amount || !Array.isArray(accounts)) return [];
  const out = [];
  for (const a of accounts) {
    if (a.removed) continue;
    const limits = (a.slots || []).map((s) => s.limit).filter((x) => typeof x === 'number' && x > 0);
    if (limits.length === 0) continue;
    const top = Math.max(...limits);
    if (top < amount) out.push({ alias: a.alias, limit: top });
  }
  return out;
}

const num = (n) => n.toLocaleString('en-US');

// 提示文字。没有到不了的号返回 null。
export function fixedLineWarning(amount, accounts, lang) {
  const list = unreachableAccounts(amount, accounts);
  if (list.length === 0) return null;
  const names = list.map((x) => `${x.alias}（${num(x.limit)}）`).join('、');
  const namesEn = list.map((x) => `${x.alias} (${num(x.limit)})`).join(', ');
  const zh = `固定线 ${num(amount)} 比这些号的总额大，已用量到不了，设备自己不会因这条线换号：${names}。建议改用百分比阈值（清空固定线）。`;
  const en = `The fixed line ${num(amount)} is above the total of these accounts, so usage never reaches it and the device will not switch on this line: ${namesEn}. Use the percentage threshold instead (clear the fixed line).`;
  return { list, text: lang === 'zh' ? zh : en };
}
