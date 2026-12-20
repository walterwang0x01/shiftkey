// 全是假数据。字段名和真接口一致（/api/v1/web/* 与 /api/v1/admin/*），见 README。
import dayjs from 'dayjs';

export const ago = (min) => dayjs().subtract(min, 'minute').toISOString();
export const REGIONS = { 'us-east-1': ['美东', 'US East'], 'eu-central-1': ['欧洲', 'Europe'] };

const slot = (region, used, limit, extra = {}) => ({
  region, used, limit, overage: 0, reset_at: '2026-12-31', reading_at: ago(12), reading_stale: false, ...extra,
});

// 账号：slots 里每个区域各算一份额度
export const accounts0 = [
  { account_id: 'a01', alias: 'dev-pool-01', labels: ['团队', '稳定'], status: 'available', allow_overage: false, last_borrowed: ago(300), slots: [slot('us-east-1', 120, 1000)] },
  { account_id: 'a02', alias: 'dev-pool-02', labels: ['团队'], status: 'available', allow_overage: false, last_borrowed: ago(4), slots: [slot('us-east-1', 640, 1000), slot('eu-central-1', 0, 1000, { reading_at: null })] },
  { account_id: 'a03', alias: 'dev-pool-03', labels: ['团队', '热门'], status: 'available', allow_overage: false, last_borrowed: ago(2), slots: [slot('us-east-1', 910, 1000)] },
  { account_id: 'a04', alias: 'dev-pool-04', labels: ['备用'], status: 'needs_relogin', allow_overage: false, last_borrowed: ago(2900), slots: [slot('us-east-1', 300, 1000, { reading_at: ago(190), reading_stale: true })] },
  { account_id: 'a05', alias: 'dev-pool-05', labels: ['团队'], status: 'available', allow_overage: true, last_borrowed: ago(95), slots: [slot('us-east-1', 1000, 800, { overage: 200 })] },
  { account_id: 'a06', alias: 'dev-pool-06', labels: ['实习生'], status: 'available', allow_overage: false, last_borrowed: ago(18), slots: [slot('us-east-1', 450, 1000)] },
  { account_id: 'a07', alias: 'dev-pool-07', labels: [], status: 'available', allow_overage: false, last_borrowed: null, slots: [slot('us-east-1', 210, 1000)] },
  { account_id: 'a08', alias: 'dev-pool-08', labels: ['服务器'], status: 'available', allow_overage: false, last_borrowed: ago(8), slots: [slot('eu-central-1', 720, 1000)] },
  { account_id: 'a09', alias: 'dev-pool-09', labels: ['备用'], status: 'disabled', allow_overage: false, last_borrowed: ago(20000), slots: [slot('us-east-1', 80, 1000)] },
  { account_id: 'a10', alias: 'dev-pool-10', labels: ['团队'], status: 'available', allow_overage: false, last_borrowed: ago(41), slots: [slot('us-east-1', 530, 1000)] },
  { account_id: 'a11', alias: 'dev-pool-11', labels: ['实习生'], status: 'available', allow_overage: false, last_borrowed: ago(700), slots: [slot('us-east-1', 380, 1000)] },
  { account_id: 'a12', alias: 'dev-pool-12', labels: [], status: 'available', allow_overage: false, last_borrowed: ago(5000), slots: [slot('us-east-1', 260, 1000)] },
];

const dset = (auto = true, threshold = 90, amount = null, gate = false) => ({ auto_switch: auto, threshold, amount, manual_gate: gate });

export const people0 = [
  { person_id: 'p1', name: '林晓', status: 'active', month_usage: 1900 },
  { person_id: 'p2', name: '陈思远', status: 'active', month_usage: 1500 },
  { person_id: 'p3', name: '王磊', status: 'active', month_usage: 1300 },
  { person_id: 'p4', name: '周婷', status: 'active', month_usage: 900 },
  { person_id: 'server-pool', name: '服务器池', status: 'active', month_usage: 0 },
];

// lease = 这台设备现在借着哪个号、哪个区域
export const devices0 = [
  { device_id: 'd1', person_id: 'p1', name: 'MacBook-Pro', os: 'macOS 15', revoked: false, last_report_at: ago(3), lease: { account_id: 'a02', region: 'us-east-1' }, mode: 'default', settings: dset(), pending: false, applied_at: ago(30) },
  { device_id: 'd2', person_id: 'p1', name: 'Win-Desktop', os: 'Windows 11', revoked: false, last_report_at: ago(6), lease: { account_id: 'a03', region: 'us-east-1' }, mode: 'own', settings: dset(true, 85, null, true), pending: true, applied_at: null },
  { device_id: 'd3', person_id: 'p2', name: 'ThinkPad-X1', os: 'Ubuntu 24.04', revoked: false, last_report_at: ago(9), lease: { account_id: 'a03', region: 'us-east-1' }, mode: 'default', settings: dset(), pending: false, applied_at: ago(55) },
  { device_id: 'd4', person_id: 'p2', name: 'old-laptop', os: 'Windows 10', revoked: true, last_report_at: ago(20000), lease: null, mode: 'default', settings: null, pending: false, applied_at: null },
  { device_id: 'd5', person_id: 'p3', name: 'Mac-mini', os: 'macOS 14', revoked: false, last_report_at: ago(2), lease: { account_id: 'a06', region: 'us-east-1' }, mode: 'own', settings: dset(true, 95, 9000), pending: false, applied_at: ago(120) },
  { device_id: 'd6', person_id: 'p4', name: 'Surface-Laptop', os: 'Windows 11', revoked: false, last_report_at: ago(260), lease: null, mode: 'default', settings: dset(), pending: false, applied_at: ago(400) },
  { device_id: 'd7', person_id: 'p1', name: 'dev-server-01', os: 'Ubuntu 22.04', revoked: false, last_report_at: ago(5), lease: { account_id: 'a08', region: 'eu-central-1' }, mode: 'default', settings: dset(), pending: false, applied_at: ago(70), server: true, status: 'active' },
  { device_id: 'd8', person_id: 'p3', name: 'build-02', os: 'Debian 12', revoked: false, last_report_at: ago(40), lease: { account_id: 'a05', region: 'us-east-1' }, mode: 'default', settings: dset(), pending: false, applied_at: ago(90), server: true, status: 'pending_transfer' },
];

export const pendingServers0 = [
  { request_id: 'r1', name: 'dev-server-02', owner_person_id: 'p2', reported_name: 'ip-10-0-3-44', reported_os: 'Ubuntu 22.04', requested_at: ago(14) },
];

export const alerts0 = [
  { id: 'al1', type: 'token_invalid', target: 'dev-pool-04', triggered_at: ago(190) },
  { id: 'al2', type: 'account_stopped', target: 'dev-pool-05', triggered_at: ago(95) },
  { id: 'al3', type: 'device_offline', target: 'Surface-Laptop', triggered_at: ago(240) },
];

export const audit0 = [
  { audit_id: 'u1', ts: ago(30), actor: 'admin', actor_name: '管理员', action: 'device.settings.update', target: 'Win-Desktop', before: { mode: 'default' }, after: { mode: 'own', threshold: 85, manual_gate: true } },
  { audit_id: 'u2', ts: ago(180), actor: 'p1', actor_name: '林晓', action: 'account.labels.update', target: 'dev-pool-03', before: { labels: ['团队'] }, after: { labels: ['团队', '热门'] } },
  { audit_id: 'u3', ts: ago(600), actor: 'admin', actor_name: '管理员', action: 'account.overage.set', target: 'dev-pool-05', before: { allow_overage: false }, after: { allow_overage: true } },
  { audit_id: 'u4', ts: ago(1500), actor: 'admin', actor_name: '管理员', action: 'device.revoke', target: 'old-laptop', before: { revoked: false }, after: { revoked: true } },
  { audit_id: 'u5', ts: ago(2900), actor: 'admin', actor_name: '管理员', action: 'sensitive.update', target: 'alert_webhook', before: null, after: { alert_webhook: '已设置' } },
  { audit_id: 'u6', ts: ago(4400), actor: 'p2', actor_name: '陈思远', action: 'server.request', target: 'dev-server-02', before: null, after: { status: 'pending' } },
  { audit_id: 'u7', ts: ago(7200), actor: 'admin', actor_name: '管理员', action: 'account.remove', target: 'dev-pool-00', before: { status: 'disabled' }, after: null },
  { audit_id: 'u8', ts: ago(9800), actor: 'admin', actor_name: '管理员', action: 'device-settings.default.update', target: '池默认值', before: { threshold: 80 }, after: { threshold: 90 } },
];

export const sensitive0 = [
  { key: 'public_url', secret: false, source: 'page', value: 'https://pool.example.com', updated_at: ago(8000) },
  { key: 'feishu_app_id', secret: false, source: 'startup', value: 'cli_a1b2c3d4e5', updated_at: null },
  { key: 'feishu_app_secret', secret: true, source: 'startup', set: true, updated_at: null },
  { key: 'feishu_admin_group', secret: false, source: 'page', value: 'oc_admin_demo_001', updated_at: ago(6000) },
  { key: 'feishu_viewer_group', secret: false, source: 'none', value: '', updated_at: null },
  { key: 'alert_webhook', secret: true, source: 'page', set: true, updated_at: ago(2900) },
];

export const poolDefault0 = dset(true, 90, null, false);

// 30 天每日用量（点数）。最后一天凑够全池本月总用量，保证图和表对得上。
export function dailyUsage(total, days = 30) {
  const raw = Array.from({ length: days }, (_, i) => 60 + 70 * Math.abs(Math.sin(i * 0.7 + 1)) + (i % 7 < 5 ? 40 : 0));
  const sum = raw.reduce((a, b) => a + b, 0);
  const vals = raw.map((v) => Math.round((v / sum) * total));
  vals[days - 1] += total - vals.reduce((a, b) => a + b, 0);
  return vals.map((v, i) => ({ day: dayjs().subtract(days - 1 - i, 'day').format('MM-DD'), used: v }));
}

export const recon0 = [
  { account_id: 'a03', used_delta: 910, reported_sum: 840 },
  { account_id: 'a05', used_delta: 1000, reported_sum: 640 },
  { account_id: 'a02', used_delta: 640, reported_sum: 620 },
  { account_id: 'a06', used_delta: 450, reported_sum: 430 },
];

export const sum = (a, f) => a.reduce((t, x) => t + f(x), 0);

