// 告警说明里「号到线停借」那行的真实规则。纯函数，node --test 能直接跑。
// 规则出处：poolsvc/scheduler.py lines()、backend/pool_state.py reached()。

// 设备自己的切号规则（池默认值）：设了固定线就看已用量，没设看已用百分比
export function deviceRuleText(pd, isSet, lang) {
  const zh = lang === 'zh';
  if (!pd) return zh ? '池默认值没读到' : 'pool default not loaded';
  const on = pd.auto_switch ? (zh ? '开' : 'on') : (zh ? '关' : 'off');
  const head = (zh ? '池默认：自动切换' : 'Pool default: auto-switch ') + on + (isSet ? '' : (zh ? '（管理员还没设过，用内置默认）' : ' (never set, built-in default)'));
  if (pd.amount) return head + (zh ? `，固定线 ${pd.amount}（已用 ≥ ${pd.amount} 就切，不看百分比）` : `, fixed line ${pd.amount} (switches at used >= ${pd.amount}, % ignored)`);
  return head + (zh ? `，阈值 ${pd.threshold}%（已用百分比 ≥ ${pd.threshold}% 就切），没设固定线` : `, threshold ${pd.threshold}% (switches at used % >= ${pd.threshold}%), no fixed line`);
}

export function accountStoppedText(cfg, pd, isSet, lang) {
  const stop = cfg.pool_stop_at, sw = cfg.pool_switch_at;
  if (lang === 'zh') {
    return `某个号在某个区域的已用量达到停借线：号的套餐上限和池停借线 ${stop} 取小的（打开「允许超额」的号只看 ${stop}）。` +
      `设备自己按自己的设置切号：${deviceRuleText(pd, isSet, lang)}。` +
      `号池兜底：续租时已用 ≥ min(${sw}, 停借线 × 95%) 也会让设备换号。`;
  }
  return `An account in a region reached the stop line: the smaller of the plan limit and the pool stop line ${stop} (accounts with "allow overage" use only ${stop}). ` +
    `Devices switch by their own settings: ${deviceRuleText(pd, isSet, lang)}. ` +
    `Pool fallback: on renewal, used >= min(${sw}, stop line x 95%) also tells the device to switch.`;
}
