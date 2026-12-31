// 纯函数：格式化、告警说明、区域名。不碰 DOM，node --test 能直接跑。
export const fmt = (n) => (n == null ? '—' : Number(n).toLocaleString('en-US'));

export const pctOf = (s) => (s && s.limit > 0 ? Math.round((s.used / s.limit) * 1000) / 10 : 0);

// 这个号一个区域的读数都没有（新放进池、还没读到额度）。有没有 slot 都算。
export const noReading = (a) => !(a && a.slots && a.slots.some((s) => s.reading_at));

const REGION_NAMES = { 'us-east-1': ['美国', 'US'], 'eu-central-1': ['欧洲', 'Europe'] };
export const regionName = (r, lang) => {
  if (!r) return lang === 'zh' ? '区域未读到' : 'Region unknown';
  const n = REGION_NAMES[r];
  return n ? r + '（' + n[lang === 'zh' ? 0 : 1] + '）' : r;
};

// 多久以前。服务端给的是 RFC3339 的 UTC 时间。
export function ago(iso, lang, none = '—', now = Date.now()) {
  if (!iso) return none;
  const ms = now - Date.parse(iso);
  if (Number.isNaN(ms)) return String(iso);
  const m = Math.floor(ms / 60000);
  const zh = lang === 'zh';
  if (m < 1) return zh ? '刚刚' : 'just now';
  if (m < 60) return zh ? m + ' 分钟前' : m + ' min ago';
  if (m < 1440) return zh ? Math.floor(m / 60) + ' 小时前' : Math.floor(m / 60) + ' h ago';
  return zh ? Math.floor(m / 1440) + ' 天前' : Math.floor(m / 1440) + ' d ago';
}

// 告警类型 -> [中文名, 英文名, 颜色, 中文下一步, 英文下一步, 去哪一页]
export const ALERTS = {
  token_invalid: ['号需重新登录', 'Needs re-login', 'error', '在「账号」页点它的「重新登录」', 'Open Accounts and re-login this account', 'accounts'],
  pool_low: ['可借号偏少', 'Few lendable accounts', 'warning', '到「账号」页入池新号', 'Add new accounts', 'accounts'],
  account_stopped: ['号到停借线', 'Account at stop line', 'warning', '等额度重置，或到「账号」页入池新号', 'Wait for the reset, or add accounts', 'accounts'],
  device_offline: ['设备长时间没续租', 'Device offline', 'warning', '到「服务器」或「人员和设备」页看这台机器', 'Check the machine in Servers or People', 'people'],
  recon_diff_high: ['对账差额偏高', 'Reconciliation gap', 'warning', '到「报告」页看每号差额', 'See the per-account gap in Reports', 'reports'],
  device_install_failed: ['设备装号失败，已暂停借号', 'Device install failed, paused', 'error', '到「人员和设备」页看这台设备和失败原因；1 小时后自动恢复', 'Check the device and the reason in People; it resumes after 1 hour', 'people'],
  quota_forecast: ['月底前额度会用完', 'Quota runs out before month end', 'warning', '到「报告」页看每日用量和预测，必要时到「账号」页入池新号', 'See daily usage and the forecast in Reports; add accounts if needed', 'reports'],
  login_locked: ['登录被锁定', 'Login locked', 'error', '确认是不是本人在试；不是的话改密码，锁 15 分钟后自动解开', 'Check whether it was the owner; if not, change the password. The lock lifts after 15 minutes', 'audit'],
  feishu_sync_failed: ['飞书同步失败', 'Feishu sync failed', 'error', '到「敏感参数」页检查飞书应用 ID 和密钥', 'Check the Feishu app ID and secret', 'sensitive'],
  admin_group_small: ['管理员群人数太少', 'Admin group too small', 'warning', '到「敏感参数」页检查管理员飞书群 ID', 'Check the admin Feishu group ID', 'sensitive'],
  key_low: ['可借 Key 不足', 'Few lendable keys', 'warning', '到「Key 账号」页补充或等恢复', 'Open Keys page', 'keys'],
  key_stop: ['Key 到线停借', 'Key at stop line', 'error', '等额度重置或校准', 'Wait for reset or calibrate', 'keys'],
  key_spike: ['Key 小时用量突增', 'Key usage spike', 'warning', '到「Key 账号」页检查限流冷却', 'Open Keys page', 'keys'],
  key_stale: ['Key 额度待校准', 'Key quota needs calibration', 'warning', '到「Key 账号」页校准', 'Calibrate on Keys page', 'keys'],
  key_overage: ['Key 疑似超额', 'Key overage suspected', 'error', '到「Key 账号」页检查并暂停', 'Pause on Keys page', 'keys'],
  key_ip_anomaly: ['Key 出口 IP 异常', 'Key egress IP anomaly', 'warning', '到「Key 账号」页检查是否多机共用', 'Check multi-host use on Keys page', 'keys'],
  key_time_anomaly: ['Key 调用时段异常', 'Key usage time anomaly', 'warning', '到「Key 账号」页检查异常时段任务', 'Check quiet-hour tasks on Keys page', 'keys'],
};
export const alertMeta = (type) => ALERTS[type] || [type, type, 'default', '', '', 'overview'];

// 标签规则和服务端一致（routes_accounts._check_labels）：字母、数字、下划线、短横线，1 到 32 个字符，最多 20 个
export const LABEL_RE = /^[A-Za-z0-9_-]{1,32}$/;
export const labelsValid = (list) => list.length <= 20 && list.every((x) => LABEL_RE.test(x));
