// 纯函数：账号页「最近一次租约怎么结束的」和设备「从没接上」的文字。不碰 DOM，node --test 能直接跑。
// 状态来自接口 last_lease.state；数据里没有的原因写「不知道」，不猜。

const TEXT = {
  none: ['还没借出过', 'Never lent'],
  active: ['还在借', 'Still lent'],
  released: ['已释放', 'Released'],
  switched: ['换号', 'Switched to another account'],
  revoked: ['被吊销收回', 'Revoked and reclaimed'],
  account_removed: ['号被移出，已收回', 'Account removed and reclaimed'],
  account_paused: ['号被暂停，已换号', 'Account paused; device switched'],
  install_failed: ['装号失败被收回', 'Reclaimed after install failures'],
  expired: ['过期', 'Expired'],
  unknown: ['不知道', 'Unknown'],
};

export function leaseEndText(last, lang) {
  const i = lang === 'zh' ? 0 : 1;
  const s = last && TEXT[last.state] ? last.state : 'unknown';
  return TEXT[s][i];
}

// 设备状态：加入后一次都没续租成功 = 从没接上；接上过的照常显示
export const neverConnected = (d) => !d.revoked && d.ever_connected === false;
export const neverConnectedText = (lang) => (lang === 'zh' ? '从没接上' : 'Never connected');
export const neverConnectedTip = (lang) => (lang === 'zh'
  ? '加入后一次都没续租成功：本机没装好、没跑常驻服务，或一直借不到号'
  : 'No lease renewal has ever succeeded since it joined: not installed properly, the service is not running, or no account could be lent');
