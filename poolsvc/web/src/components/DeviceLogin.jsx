import React, { useEffect, useMemo, useState } from 'react';
import { Modal, Select, Alert, Space, Button, Tag, Typography, App as AntApp } from 'antd';
import { LoadingOutlined } from '@ant-design/icons';
import { api } from '../api.js';
import { useApp } from '../ctx.jsx';
import LoginPanel from './LoginPanel.jsx';
import { remainText } from '../lib/loginCode.js';
import { isActive, statusText, statusSub, statusColor, leftSecs, targetOptions, accountOptions, pollDelay } from '../lib/deviceLogin.js';

const BASE = '/api/v1/admin/device-logins';

// 发起「在这台机器上登录」。从设备入口进来给 device（选号），从账号入口进来给 account（选设备）。
export function DeviceLoginStart({ open, device, account, accounts, onClose, onStarted }) {
  const { t, lang } = useApp();
  const { message } = AntApp.useApp();
  const [targets, setTargets] = useState(null);
  const [dev, setDev] = useState(null);
  const [acct, setAcct] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setDev(device ? device.device_id : null);
    setAcct(account ? account.account_id : '');
    api(BASE + '/targets').then(setTargets).catch((e) => message.error(e.message));
  }, [open, device, account]);   // eslint-disable-line react-hooks/exhaustive-deps
  const globalMode = targets ? targets.global_mode : 'central';
  const acctOpts = useMemo(() => accountOptions(accounts, globalMode, lang), [accounts, globalMode, lang]);
  const go = async () => {
    setBusy(true);
    try {
      const v = await api(BASE, { method: 'POST', body: { device_id: dev, account_id: acct || null } });
      onStarted(v.login_id); onClose();
    } catch (e) { message.error(e.message); }
    setBusy(false);
  };
  const acctOk = account || acctOpts.some((o) => o.value === acct && !o.disabled);
  return (
    <Modal open={open} title={t('在这台机器上登录', 'Sign in on this machine')} onCancel={onClose} onOk={go} confirmLoading={busy}
      okText={t('在这台机器上登录', 'Sign in on this machine')} cancelText={t('取消', 'Cancel')} okButtonProps={{ disabled: !dev || !acctOk, 'data-testid': 'device-login-go' }} data-testid="device-login-start">
      <Space direction="vertical" style={{ width: '100%' }}>
        <Typography.Text>{t('设备', 'Machine')}</Typography.Text>
        {device ? <Typography.Text strong>{device.name}</Typography.Text> : (
          <Select style={{ width: '100%' }} value={dev} onChange={setDev} loading={!targets} options={targetOptions(targets && targets.items, lang)} data-testid="device-login-device" />)}
        <Typography.Text>{t('账号', 'Account')}</Typography.Text>
        {account ? <Typography.Text strong>{account.alias}</Typography.Text> : (
          <Select style={{ width: '100%' }} value={acct} onChange={setAcct} options={acctOpts} data-testid="device-login-account" />)}
        <Alert type="info" showIcon message={t('号池让这台机器在本机走一次 Kiro 设备码登录。网址和码会显示在这里，只有你这次的网页登录看得到。登录成功后号入池（设备令牌模式），这台机器直接用上它。', 'The pool asks the machine to run a Kiro device-code sign-in locally. The link and code show up here, visible only to this browser session. On success the account joins the pool in device token mode and the machine starts using it.')} />
      </Space>
    </Modal>
  );
}

// 一条登录待办的进度：轮询、网址和码（只有发起人看得到）、倒计时、取消、结果。
export function DeviceLoginPanel({ loginId, onClose, onDone }) {
  const { t, lang } = useApp();
  const { message } = AntApp.useApp();
  const [view, setView] = useState(null);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!loginId) return undefined;
    let stop = false;
    let timer = null;
    const load = async () => {
      try {
        const v = await api(BASE + '/' + encodeURIComponent(loginId));
        if (stop) return;
        setView(v);
        const d = pollDelay(v.status);
        if (d) timer = setTimeout(load, d); else if (onDone) onDone();
      } catch (e) { if (!stop) message.error(e.message); }
    };
    setView(null);
    load();
    return () => { stop = true; clearTimeout(timer); };
  }, [loginId]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id); }, []);
  const info = useMemo(() => (view && view.url ? { url: view.url, code: view.code, expires_in: Math.max(1, leftSecs({ deadline: view.code_expires_at }) || 1) } : null),
    [view && view.url, view && view.code, view && view.code_expires_at]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!loginId) return null;
  const cancel = async () => {
    try { setView(await api(BASE + '/' + encodeURIComponent(loginId) + '/cancel', { method: 'POST' })); } catch (e) { message.error(e.message); }
  };
  const left = leftSecs(view, now);
  const active = view && isActive(view.status);
  return (
    <Modal open title={t('在这台机器上登录', 'Sign in on this machine') + (view ? ' · ' + view.device_name : '')} onCancel={onClose} footer={[
      active && <Button key="c" danger onClick={cancel} data-testid="device-login-cancel">{t('取消登录', 'Cancel sign-in')}</Button>,
      <Button key="x" onClick={onClose}>{t('关闭', 'Close')}</Button>]} data-testid="device-login-panel">
      {!view ? <LoadingOutlined /> : (
        <Space direction="vertical" style={{ width: '100%' }}>
          <Space wrap>
            <Tag color={statusColor(view.status)} data-testid="device-login-status">{statusText(view.status, lang)}</Tag>
            {statusSub(view.status, lang) && <Typography.Text type="secondary">{statusSub(view.status, lang)}</Typography.Text>}
            {active && left !== null && <Typography.Text type="secondary">{remainText(left, lang)}</Typography.Text>}
            {view.alias && <Typography.Text>{view.alias}</Typography.Text>}
          </Space>
          {view.status === 'waiting' && info && <LoginPanel info={info} outcome={null} onRestart={onClose} />}
          {active && !view.mine && <Typography.Text type="secondary">{t(`由 ${view.created_by_name} 发起，网址和码只有发起人看得到`, `Started by ${view.created_by_name}; only they can see the link and code`)}</Typography.Text>}
          {view.status === 'queued' && <Typography.Text type="secondary">{t('设备每分钟查一次待办，最长 10 分钟。', 'The machine checks for tasks every minute, for up to 10 minutes.')}</Typography.Text>}
          {view.status === 'success' && <Alert type="success" showIcon message={t('登录成功，号已入池（设备令牌模式）', 'Signed in; the account is in the pool in device token mode')} />}
          {!active && view.status !== 'success' && view.reason && <Alert type="warning" showIcon message={view.reason} />}
        </Space>)}
    </Modal>
  );
}

// 设备行上的状态 Tag：有进行中的待办时显示，点开看进度。
export function DeviceLoginTag({ d, onOpen }) {
  const { lang } = useApp();
  if (!d.device_login) return null;
  return <Tag color={statusColor(d.device_login.status)} style={{ marginLeft: 6, cursor: 'pointer' }} onClick={() => onOpen(d.device_login.login_id)} data-testid={'device-login-tag-' + d.device_id}>{statusText(d.device_login.status, lang)}</Tag>;
}
