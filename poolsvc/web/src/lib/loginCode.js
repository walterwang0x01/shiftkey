// 纯函数：「页面登录」弹窗用的验证码分组、倒计时、登录地址提示、出错分类。不碰 DOM，node --test 能直接跑。

// 验证码按短横线分组显示；没有短横线就每 4 个字符一组。
export function groupCode(code) {
  const s = String(code || '').trim();
  if (!s) return [];
  if (s.includes('-')) return s.split('-').filter(Boolean);
  return s.match(/.{1,4}/g) || [];
}

// 还剩几秒（不小于 0）。expiresAt 是毫秒时间戳。
export const remainingSecs = (expiresAt, now = Date.now()) => Math.max(0, Math.ceil((expiresAt - now) / 1000));

// 倒计时文字：大于 1 分钟说「X 分钟」（向上取整），否则说「X 秒」。
export function remainText(secs, lang) {
  const zh = lang === 'zh';
  if (secs <= 0) return zh ? '已过期' : 'Expired';
  if (secs > 60) { const m = Math.ceil(secs / 60); return zh ? `还剩 ${m} 分钟有效` : `${m} min left`; }
  return zh ? `还剩 ${secs} 秒有效` : `${secs} s left`;
}

const PORTAL = /^https:\/\/[a-z0-9-]+\.awsapps\.com\/start\/?$/i;
const norm = (u) => String(u || '').trim().replace(/\/+$/, '').toLowerCase();

// 选错登录地址的提示。返回 null（没问题）或 'format'（不像 AWS 登录门户地址）或 'not-pool'（池里已有号用别的地址）。
// pool：池里用过的 [{start_url}]。
export function addressHint(url, pool = []) {
  const u = String(url || '').trim();
  if (!u) return null;
  if (!PORTAL.test(u)) return 'format';
  if (pool.length && !pool.some((x) => norm(x.start_url) === norm(u))) return 'not-pool';
  return null;
}

// 轮询出错的分类：denied 拒绝 / expired 过期 / error 其他。code 是服务端 login_denied、login_expired。
export function failKind(e) {
  const c = e && e.code;
  if (c === 'login_denied') return 'denied';
  if (c === 'login_expired') return 'expired';
  return 'error';
}
