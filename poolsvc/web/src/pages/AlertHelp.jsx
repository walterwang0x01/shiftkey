import React, { useEffect, useState } from 'react';
import { Card, Table, Tag, Space, Button, InputNumber, Typography, Alert, App as AntApp } from 'antd';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { accountStoppedText } from '../lib/alertRules.js';

// 10 类告警的说明。阈值列从 /api/v1/admin/config 读真实值，不写死。
const ROWS = [
  { type: 'pool_low', color: 'warning', zh: '池快空', en: 'Pool nearly empty', when: (c, t) => t(`可借的号少于 ${c.alert_pool_low_threshold} 个`, `Fewer than ${c.alert_pool_low_threshold} lendable accounts`), once: 'open', fixZh: '到账号页加入新号', fixEn: 'Add accounts' },
  { type: 'account_stopped', color: 'error', zh: '号到线停借', en: 'Account at stop line', when: (c, t, x) => accountStoppedText(c, x.pd, x.isSet, x.lang), once: 'day', fixZh: '等额度重置，或加入新号', fixEn: 'Wait for the reset or add accounts' },
  { type: 'device_offline', color: 'error', zh: '设备掉线', en: 'Device offline', when: (c, t) => t(`持有租约的设备超过 ${Math.round(c.alert_offline_secs / 60)} 分钟没续租`, `A device holding a lease did not renew for ${Math.round(c.alert_offline_secs / 60)} min`), once: 'open', fixZh: '到人员和设备页看这台设备，确认机器在线', fixEn: 'Check the device is online' },
  { type: 'token_invalid', color: 'error', zh: '号令牌失效', en: 'Account token invalid', when: (c, t) => t('号的状态变成需要重新登录；号刚恢复后的 6 小时内再次失效不会新发告警', 'An account needs re-login; a recurrence within 6 hours after recovery does not create another alert'), once: 'day', fixZh: '到账号页重新登录这个号', fixEn: 'Re-login the account in Accounts' },
  { type: 'recon_diff_high', color: 'warning', zh: '对账差额过大', en: 'Reconciliation gap', when: (c, t) => t(`近 7 天差额超过已用增量的 ${Math.round(c.alert_recon_ratio * 100)}%`, `7-day gap is over ${Math.round(c.alert_recon_ratio * 100)}% of usage growth`), once: 'day', fixZh: '到报告页看这个号每天的差额', fixEn: 'See the daily gap in Reports' },
  { type: 'device_install_failed', color: 'error', zh: '设备装号失败', en: 'Device install failed', when: (c, t) => t('一台设备连续 2 次装号失败，暂停借新号 1 小时', 'A device failed to install an account twice in a row; paused for 1 hour'), once: 'open', fixZh: '到人员和设备页看这台设备和失败原因；1 小时后自动恢复', fixEn: 'Check the device and the reason in People; it resumes after 1 hour' },
  { type: 'quota_forecast', color: 'warning', zh: '月底前额度会用完', en: 'Quota runs out before month end', when: (c, t) => t('按本月到现在的日均速度直线估，号池总额度在月底前会用完（本月过了 3 天后才判断）', 'A straight-line estimate from this month\'s daily average says the pool quota runs out before month end (judged after day 3)'), once: 'day', fixZh: '到报告页看每日用量和预测，必要时到账号页加入新号', fixEn: 'See daily usage and the forecast in Reports; add accounts if needed' },
  { type: 'login_locked', color: 'error', zh: '登录被锁定', en: 'Login locked', when: (c, t) => t('同一用户名连续输错 5 次，或同一 IP 10 分钟内输错 20 次，锁 15 分钟', 'Same username wrong 5 times in a row, or same IP wrong 20 times in 10 minutes; locked for 15 minutes'), once: 'hour', fixZh: '确认是不是本人在试；不是的话改密码', fixEn: 'Check whether it was the owner; if not, change the password' },
  { type: 'feishu_sync_failed', color: 'error', zh: '飞书同步出错', en: 'Feishu sync failed', when: (c, t) => t('飞书同步时有人员或群查询失败', 'A person or group lookup failed during sync'), once: 'sync', fixZh: '到敏感参数页检查飞书应用 ID 和密钥', fixEn: 'Check the Feishu app ID and secret' },
  { type: 'admin_group_small', color: 'warning', zh: '管理员太少', en: 'Too few admins', when: (c, t) => t('同步后管理员会少于 2 人', 'Admins would drop below 2 after sync'), once: 'sync', fixZh: '到敏感参数页检查管理员飞书群 ID', fixEn: 'Check the admin Feishu group ID' },
  { type: 'key_low', color: 'warning', zh: '可借 Key 不足', en: 'Few lendable keys', when: (c, t) => t('Key 功能开启后，可借 Key 少于 Key 页设置的阈值', 'Key pool enabled and lendable keys drop below the Keys page threshold'), once: 'open', fixZh: '到 Key 账号页补充 Key 或等冷却/额度恢复', fixEn: 'Add keys or wait for recovery on the Keys page' },
  { type: 'key_stop', color: 'error', zh: 'Key 到线停借', en: 'Key at stop line', when: (c, t) => t('Key 到停借线转为停借状态时', 'A key reaches the stop line and becomes exhausted'), once: 'open', fixZh: '等订阅额度重置，或到 Key 账号页校准/补充 Key', fixEn: 'Wait for reset or calibrate on the Keys page' },
  { type: 'key_spike', color: 'warning', zh: 'Key 小时用量突增', en: 'Key hourly usage spike', when: (c, t) => t('单 Key 最近 1 小时自报用量达到小时限流阈值', 'A key reaches the hourly usage cap within a rolling hour'), once: 'open', fixZh: '检查是否有死循环任务；限流冷却到期自动恢复', fixEn: 'Check for runaway loops; resumes after cooldown' },
  { type: 'key_stale', color: 'warning', zh: 'Key 额度待校准', en: 'Key quota needs calibration', when: (c, t) => t('额度依赖自报账本时，超过 24 小时未人工校准', 'In ledger mode, not manually calibrated for over 24 hours'), once: 'open', fixZh: '在 Key 账号页核对后台真实用量后点校准', fixEn: 'Calibrate from real usage on the Keys page' },
  { type: 'key_overage', color: 'error', zh: 'Key 疑似进入超额', en: 'Key overage suspected', when: (c, t) => t('账本估算用量超过订阅月度额度上限', 'Estimated ledger usage exceeds the monthly plan quota'), once: 'open', fixZh: '确认 Kiro 侧超额已关闭，并在 Key 账号页暂停该 Key', fixEn: 'Verify overage is off in Kiro and pause the key' },
  { type: 'key_ip_anomaly', color: 'warning', zh: 'Key 出口 IP 异常', en: 'Key egress IP anomaly', when: (c, t) => t('同一把 Key 在窗口内被超过上限的多个出口 IP 租用', 'A key is leased from more distinct egress IPs than the configured limit within the window'), once: 'open', fixZh: '检查是否多台机器/多个出口共用同一把 Key，必要时暂停该 Key', fixEn: 'Check whether too many hosts/egress IPs share the key; pause it if unexpected' },
  { type: 'key_time_anomaly', color: 'warning', zh: 'Key 调用时段异常', en: 'Key usage time anomaly', when: (c, t) => t('最近 24 小时租约落在安静时段的比例超过阈值', 'Share of leases in quiet hours over the last 24 hours exceeds the threshold'), once: 'open', fixZh: '检查异常时段的批量任务，必要时调整调度或暂停该 Key', fixEn: 'Check batch tasks in quiet hours; adjust scheduling or pause the key' },
];
const ONCE = {
  open: ['没处理完之前只报一次；恢复后再出现才再报', 'Once until it clears; reported again only if it comes back'],
  day: ['同一对象同一天只报一次', 'Once per object per day'],
  hour: ['同一用户名或 IP 一小时最多一条', 'At most one per username or IP per hour'],
  sync: ['每次同步发现时记一条，同一天只报一次', 'Once per day when sync finds it'],
};

export default function AlertHelp() {
  const { t, lang, isAdmin } = useApp();
  const { message } = AntApp.useApp();
  const data = useLoad(() => api('/api/v1/admin/config'), []);
  const dset = useLoad(() => api('/api/v1/admin/device-settings'), []);
  const cfg = {};
  if (data.data) data.data.items.forEach((i) => { cfg[i.key] = i.value; });
  const [edit, setEdit] = useState(null);
  const [busy, setBusy] = useState(false);
  const [keep, setKeep] = useState(90);
  useEffect(() => {
    if (data.data && cfg.revoked_device_keep_days != null) setKeep(cfg.revoked_device_keep_days);
    if (data.data) setEdit({ low: cfg.alert_pool_low_threshold, mins: Math.round(cfg.alert_offline_secs / 60), pct: Math.round(cfg.alert_recon_ratio * 100) });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data.data]);
  const save = async () => {
    setBusy(true);
    try {
      await api('/api/v1/admin/config', { method: 'PUT', body: { changes: { alert_pool_low_threshold: edit.low, alert_offline_secs: edit.mins * 60, alert_recon_ratio: edit.pct / 100 } } });
      message.success(t('阈值已保存，下一轮检查生效', 'Saved. Applies from the next check'));
      data.reload();
    } catch (e) { message.error(e.message); } finally { setBusy(false); }
  };
  const saveKeep = async () => {
    setBusy(true);
    try {
      await api('/api/v1/admin/config', { method: 'PUT', body: { changes: { revoked_device_keep_days: keep } } });
      message.success(t('已保存，下次每日清理生效', 'Saved. Applies from the next daily cleanup'));
      data.reload();
    } catch (e) { message.error(e.message); } finally { setBusy(false); }
  };
  const ok = (v) => Number.isInteger(v);
  const cols = [
    { title: t('名字', 'Name'), key: 'n', width: 150, render: (_, r) => <Tag color={r.color} bordered={false}>{lang === 'zh' ? r.zh : r.en}</Tag> },
    { title: t('什么时候报（当前阈值）', 'When (current threshold)'), key: 'w', render: (_, r) => r.when(cfg, t, { pd: dset.data ? dset.data.pool_default : null, isSet: !!(dset.data && dset.data.pool_default_set), lang }) },
    { title: t('多久查一次', 'Checked'), key: 'c', width: 110, render: () => t('每 5 分钟', 'Every 5 min') },
    { title: t('多久报一次', 'Repeat rule'), key: 'o', render: (_, r) => ONCE[r.once][lang === 'zh' ? 0 : 1] },
    { title: t('发到哪', 'Sent to'), key: 'to', responsive: ['md'], render: () => t('告警群机器人（飞书卡片）；恢复时再发一张绿色卡片', 'Alert group bot (Feishu card); a green card on recovery') },
    { title: t('怎么处理', 'What to do'), key: 'f', render: (_, r) => (lang === 'zh' ? r.fixZh : r.fixEn) },
  ];
  return (
    <Page title={t('告警说明', 'Alert guide')} desc={t('10 类告警什么时候报、怎么处理', 'When each of the 10 alerts fires and what to do')}
      loading={data.loading && !data.data} error={data.error} onRetry={data.reload}>
      {data.data && (<>
        <Card data-testid="alerts-table"><Table size="middle" rowKey="type" dataSource={ROWS} columns={cols} pagination={false} scroll={{ x: 900 }} /></Card>
        <Card title={t('三个阈值', 'Three thresholds')} style={{ marginTop: 16 }} data-testid="alerts-thresholds">
          {!isAdmin && <Alert type="info" showIcon style={{ marginBottom: 12 }} message={t('只有管理员能改阈值', 'Only admins can change thresholds')} />}
          {edit && (
            <Space wrap size="large" align="end">
              <span>{t('可借号少于', 'Lendable below')} <InputNumber min={0} precision={0} value={edit.low} disabled={!isAdmin} onChange={(v) => setEdit({ ...edit, low: v })} data-testid="alert-low" /> {t('个', '')}</span>
              <span>{t('设备没续租超过', 'No renewal for')} <InputNumber min={1} precision={0} value={edit.mins} disabled={!isAdmin} onChange={(v) => setEdit({ ...edit, mins: v })} data-testid="alert-offline" /> {t('分钟', 'min')}</span>
              <span>{t('对账差额超过', 'Gap over')} <InputNumber min={1} max={100} precision={0} value={edit.pct} disabled={!isAdmin} onChange={(v) => setEdit({ ...edit, pct: v })} data-testid="alert-recon" /> %</span>
              {isAdmin && <Button type="primary" loading={busy} disabled={!ok(edit.low) || !ok(edit.mins) || !ok(edit.pct)} onClick={save} data-testid="alert-save">{t('保存', 'Save')}</Button>}
            </Space>
          )}
          <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('改动会记进审计。', 'Changes are written to the audit log.')}</Typography.Text></div>
        </Card>
        <Card title={t('已吊销设备的记录', 'Records of revoked devices')} style={{ marginTop: 16 }} data-testid="alerts-keep-days">
          <Space wrap size="large" align="end">
            <span>{t('设备吊销满', 'Delete a device record')} <InputNumber min={1} precision={0} value={keep} disabled={!isAdmin} onChange={setKeep} data-testid="keep-days" /> {t('天，每天自动删除记录（审计和用量保留）', 'days after it is revoked, checked daily (audit and usage are kept)')}</span>
            {isAdmin && <Button type="primary" loading={busy} disabled={!ok(keep)} onClick={saveKeep} data-testid="keep-days-save">{t('保存', 'Save')}</Button>}
          </Space>
        </Card>
      </>)}
    </Page>
  );
}
