// 纯函数：「在这台机器上登录」的状态文字、倒计时、可选设备和账号。不碰 DOM，node --test 能直接跑。

export const LOGIN_ACTIVE = ['queued', 'waiting', 'authorized'];
export const isActive = (status) => LOGIN_ACTIVE.includes(status);

const TEXT = {
  queued: ['等待设备领取', 'Waiting for the device'],
  waiting: ['等待授权', 'Waiting for sign-in'],
  authorized: ['等待授权', 'Waiting for sign-in'],
  success: ['成功', 'Succeeded'],
  denied: ['拒绝', 'Declined'],
  expired: ['过期', 'Expired'],
  failed: ['失败', 'Failed'],
  cancelled: ['已取消', 'Cancelled'],
};

export function statusText(status, lang) {
  const s = TEXT[status];
  if (!s) return String(status || '');
  return s[lang === 'zh' ? 0 : 1];
}

// authorized 的小字：已授权，设备正在本机核对。
export function statusSub(status, lang) {
  if (status !== 'authorized') return '';
  return lang === 'zh' ? '已授权，正在本机核对' : 'Signed in, checking on the machine';
}

export function statusColor(status) {
  if (status === 'success') return 'success';
  if (isActive(status)) return 'processing';
  if (status === 'cancelled') return 'default';
  return status === 'failed' ? 'error' : 'warning';
}

// 当前状态还剩几秒（不小于 0）；没有截止返回 null。deadline 是 RFC 3339 字符串。
export function leftSecs(view, nowMs = Date.now()) {
  if (!view || !view.deadline) return null;
  return Math.max(0, Math.ceil((Date.parse(view.deadline) - nowMs) / 1000));
}

const WHY = {
  revoked: ['已吊销', 'Revoked'],
  old_client: ['这台设备没有在 Linux 上以新版本运行 sk watch，不能在本机登录', 'This device is not running a new sk watch on Linux, so it cannot sign in locally'],
  offline: ['2 小时内没有联系号池', 'No contact with the pool in the last 2 hours'],
  busy: ['这台设备上已有一个登录在进行', 'A sign-in is already in progress on this device'],
};

export function whyText(why, lang) {
  const w = WHY[why];
  return w ? w[lang === 'zh' ? 0 : 1] : '';
}

// 设备下拉：不可选的禁用并写原因。
export function targetOptions(targets, lang) {
  return (targets || []).map((d) => ({
    value: d.device_id,
    label: (d.person_name ? d.person_name + ' · ' : '') + (d.name || d.device_id) + (d.ready ? '' : '（' + whyText(d.why, lang) + '）'),
    disabled: !d.ready,
  }));
}

// 账号下拉：只列生效模式为 device、没移出的号；「新号」在全局不是 device 时禁用并说明。
export function accountOptions(accounts, globalMode, lang) {
  const zh = lang === 'zh';
  const fresh = { value: '', label: zh ? '新号' : 'New account', disabled: globalMode !== 'device' };
  if (fresh.disabled) fresh.label += zh ? '（全局默认是 device 时才能登新号）' : ' (needs the global default set to device)';
  const own = (accounts || []).filter((a) => !a.removed && a.token_mode_effective === 'device')
    .map((a) => ({ value: a.account_id, label: a.alias, disabled: !!a.login_busy }));
  return [fresh, ...own];
}

// 进行中每 2 秒查一次；终态不再查。
export const pollDelay = (status) => (isActive(status) ? 2000 : null);
