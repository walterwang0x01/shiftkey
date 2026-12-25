// 纯函数：人员和设备页的筛选、已吊销设备的文字。不碰 DOM，node --test 能直接跑。

// 筛选项：use = 使用中（没吊销的），lease = 在借号，none = 没借号，revoked = 已吊销。默认 use：已吊销的不混在里面。
export const DEFAULT_VIEW = 'use';

export function viewMatch(d, view) {
  if (view === 'revoked') return !!d.revoked;
  if (d.revoked) return false;
  if (view === 'lease') return !!d.lease;
  if (view === 'none') return !d.lease;
  return true;
}

export const filterDevices = (all, view, q) => {
  const key = (q || '').trim().toLowerCase();
  return all.filter((d) => (d.name + d.person.name).toLowerCase().includes(key) && viewMatch(d, view));
};

// 「删除记录」只给管理员、只给已吊销的、不给服务器设备（服务器在「服务器」页管）
// 接入时间：设备第一次加入号池的时刻，按浏览器时区显示成 12-21 15:53；没有就返回 —
export function joinedText(iso) {
  const d = new Date(iso);
  if (!iso || Number.isNaN(d.getTime())) return '—';
  const p = (n) => String(n).padStart(2, '0');
  return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

export const canDelete = (d, isAdmin) => !!isAdmin && !!d.revoked && d.person.person_id !== 'server-pool';

// 报告页的设备名：已删除的写「已删除设备（原名 xxx）」
export const deviceLabel = (d, lang) => {
  if (!d.deleted) return d.name;
  const n = d.name || d.device_id;
  return lang === 'zh' ? '已删除设备（原名 ' + n + '）' : 'Deleted device (was ' + n + ')';
};

// 吊销时间和吊销人，一行字；老数据没记过时间
export const revokedText = (d, lang) => {
  const zh = lang === 'zh';
  const when = d.revoked_at ? d.revoked_at.replace('T', ' ').replace(/(:\d\d)?Z$/, ' UTC') : (zh ? '吊销时间未知' : 'revoked at unknown');
  return d.revoked_by ? when + ' · ' + d.revoked_by : when;
};

// 「暂停借号（装号失败）」：服务端算好 install_paused（连续 2 次失败且 1 小时内）；没带这个字段就不显示
// 管理员给设备指定的号：「指定 kiro-01（优先）」；没指定返回 null
export const pinText = (pin, lang) => {
  if (!pin) return null;
  const name = pin.alias || pin.account_id;
  if (lang === 'zh') return `指定 ${name}（${pin.mode === 'only' ? '只借这个' : '优先'}）`;
  return `Pinned ${name} (${pin.mode === 'only' ? 'only this' : 'preferred'})`;
};

export const installPausedText = (d, lang) => {
  if (!d.install_paused) return null;
  const head = lang === 'zh' ? '暂停借号（装号失败）' : 'Paused (install failed)';
  return d.install_fail_reason ? head + '：' + d.install_fail_reason : head;
};

// 客户端程序版本：服务端算好 client_outdated（和号池要求的版本不同、或老客户端没报版本）；没带这个字段（老服务端）什么都不显示。
// text 只放版本号（"1.9.3"，去掉 + 后面的指纹）；tag 是 'latest'（最新）、'upgrade'（可升级）、'restart'（已更新，待重启）或 null；
// 'restart'：设备报磁盘上已换成号池的版本，但 sk watch 进程还没重启（client_restart_pending）。上次自动升级失败的原因放进 tip。
// tip 是悬停提示：完整版本（含指纹）和号池现在提供的版本。老客户端没报版本：text 提示重跑接入命令，没有标签。
export const clientText = (d, lang) => {
  if (d.revoked || typeof d.client_outdated !== 'boolean') return { text: '', tag: null, tip: '' };
  const zh = lang === 'zh';
  if (!d.client_build) return { text: zh ? '旧版，需重跑接入命令' : 'Old: rerun the connect command', tag: null, tip: zh ? '这台设备没报版本，是老客户端' : 'This device reported no version (old client)' };
  let tip = (zh ? '完整版本：' : 'Full version: ') + d.client_build + (d.client_latest_build ? (zh ? '；号池现在提供：' : '; pool offers: ') + d.client_latest_build : '');
  if (d.client_restart_pending) tip += zh ? '。程序文件已是号池的版本，sk watch 还没重启：在这台机器上重启它（或重跑接入命令装成服务）就会变成最新'
    : '. The program files already match the pool, but sk watch has not restarted: restart it on this machine (or rerun the connect command to install it as a service)';
  if (d.client_outdated && d.upgrade_fail_reason) tip += (zh ? '。上次自动升级失败：' : '. Last auto-upgrade failed: ') + d.upgrade_fail_reason;
  const tag = !d.client_outdated ? 'latest' : d.client_restart_pending ? 'restart' : 'upgrade';
  return { text: d.client_build.split('+')[0], tag, tip };
};

// 「用量读取」：客户端每次续租带 usage_probe，说它读本机用量读到了什么。没带：客户端确实可升级（client_outdated）才写「客户端太旧」，否则写「还没收到读取情况」。
// level：ok 读到了，warn 读到但有问题或读不到，old 老客户端。已吊销的设备不显示。
const probeMain = (d, lang) => {
  if (d.revoked) return { text: '', level: null };
  const zh = lang === 'zh';
  const p = d.usage_probe;
  if (!p) return d.client_outdated === true
    ? { text: zh ? '客户端太旧，不报读取情况' : 'Client too old: no read report', level: 'old' }
    : { text: zh ? '还没收到读取情况' : 'No read report received yet', level: 'old' };
  const dir = (p.home || '~') + '/.kiro/sessions';
  const turns = (p.rows || 0) + (p.v2_turns || 0);
  if (p.error) return { text: zh ? `读取出错（${p.error}）` : `Read failed (${p.error})`, level: 'warn' };
  if (!p.v3_dir && !p.v2_db) return { text: zh ? `没找到 ${dir}` : `Not found: ${dir}`, level: 'warn' };
  if (!p.sessions && !p.v2_turns) return { text: zh ? `${dir} 里没有会话` : `No sessions in ${dir}`, level: 'warn' };
  if (!turns) return { text: zh ? `读到 ${p.sessions} 个会话，但没有用量记录` : `Read ${p.sessions} session(s), but no usage records`, level: 'warn' };
  // 归不到号的轮次全在第一次借号之前（或从没借过号）：是借号前的老对话，不算。服务端没带 first_lease_at（老服务端）就保留原提示。
  if (p.dropped >= turns && 'first_lease_at' in d && (!d.first_lease_at || (p.last_turn_at && p.last_turn_at < d.first_lease_at))) {
    return { text: zh ? `${p.dropped} 轮都是借号前的对话，不算` : `All ${p.dropped} turns are from before borrowing; not counted`, level: 'ok' };
  }
  if (p.dropped >= turns) return { text: zh ? `读到会话但都归不到号（${p.dropped} 轮）` : `Read sessions but none belong to an account (${p.dropped} turns)`, level: 'warn' };
  const at = joinedText(p.last_turn_at).slice(-5);
  const lost = p.dropped > 0 ? (zh ? `，${p.dropped} 轮归不到号` : `, ${p.dropped} turn(s) not matched`) : '';
  return { text: (zh ? `读到 ${p.sessions} 个会话，最近一轮 ${at}` : `Read ${p.sessions} session(s), last turn ${at}`) + lost, level: 'ok' };
};

// 「本月用量」：这台设备自己上报的合计；没有上报写 --（不是 0）
export const monthCreditText = (d) => (typeof d.month_credit === 'number' ? (Math.round(d.month_credit * 100) / 100).toLocaleString('en-US') : '--');

// 本机以外的会话目录（Loop 给每个 agent 单独的 HOME）：找到几个、读到几轮、按令牌还是按时间归的号
const extraText = (e, zh) => {
  if (!e || !e.homes) return '';
  if (e.error) return zh ? `；其他目录读取出错（${e.error}）` : `; other roots failed (${e.error})`;
  const lost = e.dropped > 0 ? (zh ? `，${e.dropped} 轮归不到号` : `, ${e.dropped} unmatched`) : '';
  return zh
    ? `；另有 ${e.homes} 个目录（Loop 等），近 24 小时读到 ${e.rows} 轮：按令牌 ${e.by_fp}、按时间 ${e.by_segment}${lost}`
    : `; ${e.homes} other home(s) (Loop etc.), ${e.rows} turn(s) in 24h: by token ${e.by_fp}, by time ${e.by_segment}${lost}`;
};

export const probeText = (d, lang) => {
  const r = probeMain(d, lang);
  const e = d.usage_probe && d.usage_probe.extra;
  if (d.revoked || !e || !e.homes) return r;
  const zh = lang === 'zh';
  const base = r.level === 'warn' && !d.usage_probe.error && e.rows > 0 ? { ...r, level: 'ok' } : r;
  return { ...base, text: base.text + extraText(e, zh) };
};


// 同一个人、同名设备重新接入：旧设备的吊销时间放在悬停提示里
export const replacedTip = (d, lang) => {
  const zh = lang === 'zh';
  if (!d.replaced_revoked_at) return zh ? '旧设备吊销时间未知' : 'Old device revoke time unknown';
  return (zh ? '旧设备吊销于 ' : 'Old device revoked at ') + revokedText({ revoked_at: d.replaced_revoked_at }, lang);
};

// 人名：本地账号的名字是「管理员（本地账号）」，英文版把人名和账号类型分开翻成 Admin (local account)
const NAME_EN = { 管理员: 'Admin' };
export function personLabel(name, lang) {
  if (lang === 'zh' || !name) return name;
  const m = /^(.*?)（本地账号）$/.exec(name);
  if (!m) return name;
  return (NAME_EN[m[1]] || m[1]) + ' (local account)';
}
