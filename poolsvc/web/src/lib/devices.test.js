import test from 'node:test';
import assert from 'node:assert/strict';
import { pinText, installPausedText, DEFAULT_VIEW, viewMatch, filterDevices, canDelete, deviceLabel, revokedText, replacedTip, joinedText, clientText, probeText, monthCreditText } from './devices.js';

const person = { name: '张三', person_id: 'p1' };
const live = { device_id: 'a', name: 'ip-1', revoked: false, lease: { alias: 'x' }, person };
const idle = { device_id: 'b', name: 'ip-2', revoked: false, lease: null, person };
const dead = { device_id: 'c', name: 'ip-1', revoked: true, lease: null, person };
const all = [live, idle, dead];

test('默认只显示使用中的，已吊销的不混进来', () => {
  assert.equal(DEFAULT_VIEW, 'use');
  assert.deepEqual(filterDevices(all, DEFAULT_VIEW, '').map((d) => d.device_id), ['a', 'b']);
});

test('已吊销视图只有已吊销的', () => {
  assert.deepEqual(filterDevices(all, 'revoked', '').map((d) => d.device_id), ['c']);
});

test('在借号、没借号都不含已吊销的', () => {
  assert.deepEqual(filterDevices(all, 'lease', '').map((d) => d.device_id), ['a']);
  assert.deepEqual(filterDevices(all, 'none', '').map((d) => d.device_id), ['b']);
  assert.equal(viewMatch(dead, 'none'), false);
});

test('搜索按设备名和人名，边界：空白、无匹配', () => {
  assert.deepEqual(filterDevices(all, 'use', '  IP-2 ').map((d) => d.device_id), ['b']);
  assert.deepEqual(filterDevices(all, 'use', '张三').length, 2);
  assert.deepEqual(filterDevices(all, 'use', 'zzz'), []);
});

test('删除记录：只给管理员、已吊销、非服务器设备', () => {
  assert.equal(canDelete(dead, true), true);
  assert.equal(canDelete(dead, false), false);
  assert.equal(canDelete(live, true), false);
  assert.equal(canDelete({ ...dead, person: { name: 's', person_id: 'server-pool' } }, true), false);
});

test('报告页设备名：已删除的写原名', () => {
  assert.equal(deviceLabel({ deleted: true, name: 'ip-10-0-0-1', device_id: 'x' }, 'zh'), '已删除设备（原名 ip-10-0-0-1）');
  assert.equal(deviceLabel({ deleted: true, name: 'ip-1', device_id: 'x' }, 'en'), 'Deleted device (was ip-1)');
  assert.equal(deviceLabel({ deleted: false, name: 'ip-1', device_id: 'x' }, 'zh'), 'ip-1');
  assert.equal(deviceLabel({ deleted: true, name: '', device_id: 'x9' }, 'zh'), '已删除设备（原名 x9）');
});

test('吊销时间和人；老数据没有时间', () => {
  assert.equal(revokedText({ revoked_at: '2026-12-20T08:30:00Z', revoked_by: '管理员' }, 'zh'), '2026-12-20 08:30 UTC · 管理员');
  assert.equal(revokedText({ revoked_at: null, revoked_by: null }, 'zh'), '吊销时间未知');
});

test('替换标签的悬停提示', () => {
  assert.equal(replacedTip({ replaced_revoked_at: '2026-12-20T08:30:00Z' }, 'zh'), '旧设备吊销于 2026-12-20 08:30 UTC');
  assert.equal(replacedTip({ replaced_revoked_at: null }, 'zh'), '旧设备吊销时间未知');
});

test('装号失败暂停：带原因；没暂停或没有字段时不显示', () => {
  assert.equal(installPausedText({ install_paused: true, install_fail_reason: '写入失败' }, 'zh'), '暂停借号（装号失败）：写入失败');
  assert.equal(installPausedText({ install_paused: true, install_fail_reason: '' }, 'en'), 'Paused (install failed)');
  assert.equal(installPausedText({ install_paused: false, install_fail_count: 1 }, 'zh'), null);
  assert.equal(installPausedText({}, 'zh'), null);
});

test('接入时间按本地时区显示成 月-日 时:分，没有就是横线', () => {
  const d = new Date(2026, 11, 21, 15, 53);
  assert.equal(joinedText(d.toISOString()), '12-21 15:53');
  assert.equal(joinedText(null), '—');
  assert.equal(joinedText('坏的'), '—');
});

test('客户端版本：主文字只有版本号，最新/可升级标签，指纹进悬停，老客户端提示重跑，没带字段或已吊销不显示', () => {
  const none = { text: '', tag: null, tip: '' };
  const old = clientText({ client_build: '1.9.3+aaaaaaaaaaaa', client_outdated: true, client_latest_build: '1.9.4+bbbbbbbbbbbb' }, 'zh');
  assert.equal(old.text, '1.9.3');
  assert.equal(old.tag, 'upgrade');
  assert.ok(old.tip.includes('1.9.3+aaaaaaaaaaaa') && old.tip.includes('1.9.4+bbbbbbbbbbbb'));
  assert.deepEqual(clientText({ client_build: '1.9.3+bbbbbbbbbbbb', client_outdated: false }, 'zh').tag, 'latest');
  assert.equal(clientText({ client_build: '1.9.3+bbbbbbbbbbbb', client_outdated: false }, 'zh').text, '1.9.3');
  assert.equal(clientText({ client_build: '', client_outdated: true }, 'zh').text, '旧版，需重跑接入命令');
  assert.equal(clientText({ client_build: '', client_outdated: true }, 'zh').tag, null);
  assert.equal(clientText({ client_build: '', client_outdated: true }, 'en').text, 'Old: rerun the connect command');
  assert.deepEqual(clientText({ revoked: true, client_build: 'x', client_outdated: true }, 'zh'), none);
  assert.deepEqual(clientText({ client_build: 'x' }, 'zh'), none);
});

test('用量读取：五种情况和老客户端', () => {
  const at = new Date(2026, 11, 23, 10, 2).toISOString();
  const base = { v: 1, home: '/root', v2_db: false, v3_dir: true, sessions: 3, rows: 5, v2_turns: 0, dropped: 0, last_turn_at: at, error: '' };
  const z = (p, extra = {}) => probeText({ usage_probe: p, ...extra }, 'zh');
  assert.equal(z(base).text, '读到 3 个会话，最近一轮 10:02');
  assert.equal(z(base).level, 'ok');
  assert.equal(z({ ...base, v3_dir: false, sessions: 0, rows: 0 }).text, '没找到 /root/.kiro/sessions');
  assert.equal(z({ ...base, sessions: 0, rows: 0 }).text, '/root/.kiro/sessions 里没有会话');
  assert.equal(z({ ...base, rows: 0 }).text, '读到 3 个会话，但没有用量记录');
  assert.equal(z({ ...base, dropped: 5 }).text, '读到会话但都归不到号（5 轮）');
  assert.equal(z({ ...base, dropped: 2 }).text, '读到 3 个会话，最近一轮 10:02，2 轮归不到号');
  assert.equal(z({ ...base, error: 'PermissionError' }).text, '读取出错（PermissionError）');
  assert.deepEqual(z(null, { client_outdated: true }), { text: '客户端太旧，不报读取情况', level: 'old' });
  assert.equal(probeText({ usage_probe: null, client_outdated: true }, 'en').text, 'Client too old: no read report');
  // 客户端已是最新（或服务端没说能不能升级）：只是还没收到，不能说「太旧」
  assert.deepEqual(z(null, { client_outdated: false }), { text: '还没收到读取情况', level: 'old' });
  assert.equal(z(null).text, '还没收到读取情况');
  assert.equal(probeText({ usage_probe: null, client_outdated: false }, 'en').text, 'No read report received yet');
  assert.equal(probeText({ usage_probe: base }, 'en').text, 'Read 3 session(s), last turn 10:02');
  assert.equal(probeText({ usage_probe: { ...base, dropped: 5 } }, 'en').text, 'Read sessions but none belong to an account (5 turns)');
  assert.equal(z(null, { revoked: true }).text, '');
});

test('用量读取：归不到号的轮次都早于第一次借号，说清是借号前的对话', () => {
  const first = '2026-12-23T08:00:00Z';
  const old = { v: 1, home: '/root', v2_db: false, v3_dir: true, sessions: 3, rows: 26, v2_turns: 0, dropped: 26, last_turn_at: '2026-12-22T08:00:00Z', error: '' };
  const z = (p, extra = {}) => probeText({ usage_probe: p, first_lease_at: first, ...extra }, 'zh');
  assert.equal(z(old).text, '26 轮都是借号前的对话，不算');
  assert.equal(z(old).level, 'ok');
  assert.equal(probeText({ usage_probe: old, first_lease_at: first }, 'en').text, 'All 26 turns are from before borrowing; not counted');
  // 从没借过号：也是借号前的对话
  assert.equal(z(old, { first_lease_at: null }).text, '26 轮都是借号前的对话，不算');
  // 老服务端没带 first_lease_at：保留原提示
  assert.equal(probeText({ usage_probe: old }, 'zh').text, '读到会话但都归不到号（26 轮）');
  // 借号期间的对话也归不到号：保留原提示
  assert.equal(z({ ...old, last_turn_at: '2026-12-23T09:00:00Z' }).text, '读到会话但都归不到号（26 轮）');
});

test('本月用量：这台设备自己的数；没有上报写 --', () => {
  assert.equal(monthCreditText({ month_credit: 0.126543 }), '0.13');
  assert.equal(monthCreditText({ month_credit: null }), '--');
  assert.equal(monthCreditText({}), '--');
});

test('用量读取：Loop 等其他目录的读取情况', () => {
  const at = new Date(2026, 11, 23, 10, 2).toISOString();
  const base = { v: 1, home: '/root', v2_db: false, v3_dir: true, sessions: 0, rows: 0, v2_turns: 0, dropped: 0, last_turn_at: at, error: '' };
  const extra = { homes: 243, homes_read: 40, sessions: 90, rows: 120, by_fp: 100, by_segment: 15, dropped: 5, roots: [] };
  const r = probeText({ usage_probe: { ...base, extra } }, 'zh');
  assert.equal(r.text, '/root/.kiro/sessions 里没有会话；另有 243 个目录（Loop 等），近 24 小时读到 120 轮：按令牌 100、按时间 15，5 轮归不到号');
  assert.equal(r.level, 'ok');
  assert.equal(probeText({ usage_probe: { ...base, extra: { ...extra, rows: 0 } } }, 'zh').level, 'warn');
  assert.equal(probeText({ usage_probe: { ...base, extra: { homes: 3, error: 'OSError' } } }, 'en').text,
    "No sessions in /root/.kiro/sessions; other roots failed (OSError)");
  assert.equal(probeText({ usage_probe: base }, 'zh').text, '/root/.kiro/sessions 里没有会话');
});

test('客户端版本：磁盘已换好、进程没重启标「待重启」；上次升级失败的原因进悬停提示', () => {
  const d = { client_build: '1.9.3+aaaaaaaaaaaa', client_outdated: true, client_latest_build: '1.9.3+bbbbbbbbbbbb', client_restart_pending: true, client_pending_build: '1.9.3+bbbbbbbbbbbb' };
  const z = clientText(d, 'zh');
  assert.equal(z.tag, 'restart');
  assert.ok(z.tip.includes('程序文件已是号池的版本，sk watch 还没重启'), z.tip);
  const e = clientText(d, 'en');
  assert.ok(e.tip.includes('program files already match the pool, but sk watch has not restarted'), e.tip);
  const f = clientText({ client_build: '1.9.3+aaaaaaaaaaaa', client_outdated: true, upgrade_fail_reason: 'selfcheck: boom' }, 'zh');
  assert.equal(f.tag, 'upgrade');
  assert.ok(f.tip.includes('上次自动升级失败：selfcheck: boom'), f.tip);
  assert.ok(clientText({ client_build: '1.9.3+aaaaaaaaaaaa', client_outdated: true, upgrade_fail_reason: 'x' }, 'en').tip.includes('Last auto-upgrade failed: x'));
});

test('指定账号：中英文写号名和模式；没指定是 null', () => {
  assert.equal(pinText({ account_id: 'a2', alias: 'kiro-01', mode: 'prefer' }, 'zh'), '指定 kiro-01（优先）');
  assert.equal(pinText({ account_id: 'a2', alias: 'kiro-01', mode: 'only' }, 'zh'), '指定 kiro-01（只借这个）');
  assert.equal(pinText({ account_id: 'a2', alias: null, mode: 'prefer' }, 'en'), 'Pinned a2 (preferred)');
  assert.equal(pinText({ account_id: 'a2', alias: 'kiro-01', mode: 'only' }, 'en'), 'Pinned kiro-01 (only this)');
  assert.equal(pinText(null, 'zh'), null);
});
