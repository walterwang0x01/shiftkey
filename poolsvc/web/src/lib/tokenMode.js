// 纯函数：令牌模式（集中 central / 设备令牌 device）的文字和统计。不碰 DOM，node --test 能直接跑。

export const MODE_CHOICES = ['follow', 'central', 'device'];

const NAME = { central: ['集中刷新', 'Central'], device: ['设备令牌', 'Device token'] };

// 账号页「令牌模式」列：生效模式，跟随全局时加注。
export function modeText(override, effective, lang) {
  const zh = lang === 'zh';
  const name = (NAME[effective] || NAME.central)[zh ? 0 : 1];
  if (override == null) return zh ? `${name}（跟随全局）` : `${name} (follows global)`;
  return name;
}

export const modeTagColor = (effective) => (effective === 'device' ? 'purple' : 'default');

// 设成设备令牌模式的风险说明。
export function riskText(lang) {
  return lang === 'zh'
    ? '设备令牌模式下，号在目标机器上登录和刷新，号池不再刷新它；借出时下发完整令牌包（含长期令牌），会落到每台用过这个号的机器上。机器被攻破即泄露这个号；切回集中模式后，已经落到机器上的旧令牌号池收不回。'
    : 'In device token mode the account signs in and refreshes on the target machines; the pool stops refreshing it. Lending hands out the full token bundle (including the long-lived token), which stays on every machine that used the account. A compromised machine leaks the account, and switching back to central cannot take back bundles already on machines.';
}

// 跟随全局（覆盖值为空）且没移出的号有几个。
export const followCount = (accounts) => (accounts || []).filter((a) => !a.removed && a.token_mode == null).length;

// 全局从 central 改成 device 时的确认文字；其余情况返回空串。
export function globalChangeText(before, after, n, lang) {
  if (before === after || after !== 'device') return '';
  return lang === 'zh'
    ? `将有 ${n} 个跟随全局的号变为设备令牌模式，它们的完整长期令牌会下发到之后借用它们的每台机器。要让某些号保持集中模式，请先在账号页把它们单独设为 central`
    : `${n} account(s) that follow the global default will switch to device token mode, and their full long-lived tokens will go to every machine that borrows them. To keep some in central mode, set them to central on the Accounts page first`;
}
