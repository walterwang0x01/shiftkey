import React, { useEffect, useState } from 'react';
import { Modal, Radio, Alert, Space, InputNumber, Table, Typography, Tag, App as AntApp } from 'antd';
import { api } from '../api.js';
import { useApp } from '../ctx.jsx';
import { modeText, riskText, followCount, globalChangeText } from '../lib/tokenMode.js';
import { ago } from '../lib/format.js';

// 账号的令牌模式弹窗：跟随全局 / 集中刷新 / 设备令牌。
export function AccountModeModal({ account, onClose, onDone }) {
  const { t, lang } = useApp();
  const { message } = AntApp.useApp();
  const [mode, setMode] = useState('follow');
  useEffect(() => { if (account) setMode(account.token_mode || 'follow'); }, [account]);
  if (!account) return null;
  const save = async () => {
    try {
      await api('/api/v1/admin/accounts/' + encodeURIComponent(account.account_id) + '/token-mode', { method: 'POST', body: { mode } });
      message.success(t('令牌模式已保存', 'Token mode saved')); onDone(); onClose();
    } catch (e) { message.error(e.message); }
  };
  return (
    <Modal open title={t('令牌模式 · ', 'Token mode · ') + account.alias} onCancel={onClose} onOk={save} okText={t('保存', 'Save')} cancelText={t('取消', 'Cancel')} data-testid="token-mode-dialog">
      <Space direction="vertical" style={{ width: '100%' }}>
        <Typography.Text type="secondary">{t('现在：', 'Now: ')}{modeText(account.token_mode, account.token_mode_effective, lang)}</Typography.Text>
        <Radio.Group value={mode} onChange={(e) => setMode(e.target.value)} data-testid="token-mode-radio">
          <Space direction="vertical">
            <Radio value="follow">{t('跟随全局', 'Follow global')}</Radio>
            <Radio value="central">{t('集中刷新（号池刷新，设备只拿短期令牌）', 'Central (the pool refreshes; devices get short-lived tokens)')}</Radio>
            <Radio value="device">{t('设备令牌（在目标机器上登录和刷新）', 'Device token (sign in and refresh on the target machines)')}</Radio>
          </Space>
        </Radio.Group>
        {mode === 'device' && <Alert type="warning" showIcon message={riskText(lang)} />}
      </Space>
    </Modal>
  );
}

// 全局设置弹窗：token_mode、N 台、W 秒。从 central 改成 device 要再确认一次。
export function GlobalModeModal({ open, onClose, onDone, accounts }) {
  const { t, lang } = useApp();
  const { message } = AntApp.useApp();
  const [cur, setCur] = useState(null);
  const [mode, setMode] = useState('central');
  const [n, setN] = useState(2);
  const [w, setW] = useState(3600);
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    if (!open) return;
    setConfirming(false);
    api('/api/v1/admin/config').then((d) => {
      const by = Object.fromEntries(d.items.map((i) => [i.key, i.value]));
      setCur(by); setMode(by.token_mode); setN(by.device_fail_devices); setW(by.device_fail_window_secs);
    }).catch((e) => message.error(e.message));
  }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps
  const warn = cur ? globalChangeText(cur.token_mode, mode, followCount(accounts), lang) : '';
  const save = async () => {
    if (warn && !confirming) { setConfirming(true); return; }
    const changes = {};
    if (mode !== cur.token_mode) changes.token_mode = mode;
    if (n !== cur.device_fail_devices) changes.device_fail_devices = n;
    if (w !== cur.device_fail_window_secs) changes.device_fail_window_secs = w;
    if (!Object.keys(changes).length) { onClose(); return; }
    try {
      await api('/api/v1/admin/config', { method: 'PUT', body: { changes } });
      message.success(t('已保存', 'Saved')); onDone(); onClose();
    } catch (e) { message.error(e.message); }
  };
  return (
    <Modal open={open} title={t('令牌模式设置（全局）', 'Token mode settings (global)')} onCancel={onClose} onOk={save} okButtonProps={{ disabled: !cur, danger: confirming }}
      okText={confirming ? t('确认', 'Confirm') : t('保存', 'Save')} cancelText={t('取消', 'Cancel')} data-testid="token-mode-global-dialog">
      <Space direction="vertical" style={{ width: '100%' }}>
        <Radio.Group value={mode} onChange={(e) => { setMode(e.target.value); setConfirming(false); }}>
          <Radio value="central">{t('集中刷新', 'Central')}</Radio>
          <Radio value="device">{t('设备令牌', 'Device token')}</Radio>
        </Radio.Group>
        <Typography.Text type="secondary">{t('只影响跟随全局的号；在账号页单独设过的号不变。登新号要先把全局设成设备令牌。', 'Only affects accounts that follow the global default. Signing in a new account on a machine needs the global default set to device token.')}</Typography.Text>
        <Space wrap>
          <span>{t('几台设备都报失效才标需重新登录', 'Devices that must report a failed sign-in')}</span>
          <InputNumber min={1} precision={0} value={n} onChange={(v) => setN(v || 1)} />
        </Space>
        <Space wrap>
          <span>{t('统计窗口（秒）', 'Window (seconds)')}</span>
          <InputNumber min={60} precision={0} value={w} onChange={(v) => setW(v || 60)} />
        </Space>
        {mode === 'device' && <Alert type="warning" showIcon message={riskText(lang)} />}
        {confirming && <Alert type="error" showIcon message={warn} data-testid="token-mode-global-warn" />}
      </Space>
    </Modal>
  );
}

// 哪些设备拿过这个号的完整令牌包。
export function HoldersModal({ account, onClose }) {
  const { t, lang } = useApp();
  const [items, setItems] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    if (!account) return;
    setItems(null); setErr('');
    api('/api/v1/admin/accounts/' + encodeURIComponent(account.account_id) + '/full-holders').then((d) => setItems(d.items)).catch((e) => setErr(e.message));
  }, [account]);
  if (!account) return null;
  const yes = (v) => (v ? <Tag color="warning" bordered={false}>{t('是', 'Yes')}</Tag> : <Tag bordered={false}>{t('否', 'No')}</Tag>);
  const columns = [
    { title: t('设备', 'Device'), key: 'd', render: (_, r) => (r.person_name ? r.person_name + ' · ' : '') + (r.device_name || r.device_id) },
    { title: t('首次下发', 'First given'), dataIndex: 'first_at', render: (v) => ago(v, lang) },
    { title: t('最近下发', 'Last given'), dataIndex: 'last_at', render: (v) => ago(v, lang) },
    { title: t('号池最后发给它的是完整包', 'Last bundle from the pool was full'), dataIndex: 'held', render: yes },
    { title: t('现在持有租约', 'Has a lease now'), dataIndex: 'has_lease', render: yes },
  ];
  return (
    <Modal open width={760} title={t('持有过完整令牌包的设备 · ', 'Machines that got the full token bundle · ') + account.alias} onCancel={onClose} footer={null} data-testid="token-holders-dialog">
      {err ? <Alert type="error" showIcon message={err} /> : (
        <Table rowKey="device_id" size="small" loading={items === null} dataSource={items || []} columns={columns} pagination={false}
          locale={{ emptyText: t('还没有设备拿过完整令牌包', 'No machine has received the full bundle yet') }} />)}
      <Typography.Paragraph type="secondary" style={{ marginTop: 12, fontSize: 12 }}>{t('拿过完整包的机器上可能还留着这个号的长期令牌；租约收回、号移出或设备吊销后，设备会删掉本机借来的号。', 'Machines that received the full bundle may still hold the long-lived token; devices delete the borrowed account once the lease ends, the account is removed or the device is revoked.')}</Typography.Paragraph>
    </Modal>
  );
}
