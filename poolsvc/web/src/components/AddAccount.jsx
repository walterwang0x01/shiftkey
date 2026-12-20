import React, { useEffect, useRef, useState } from 'react';
import { Modal, Tabs, Steps, Button, Space, Alert, Typography, Upload, Input, Form, App as AntApp } from 'antd';
import { InboxOutlined } from '@ant-design/icons';
import { api } from '../api.js';
import { useApp } from '../ctx.jsx';

const LOGIN = '/api/v1/admin/accounts/login/';
// 服务端对「已在池里」的号返回这句开头的错误，用户确认后带 confirm_overwrite 再发一次
const OVERWRITE_PREFIX = '这些号已在池里，继续会覆盖它们的令牌：';

const toBase64 = (file) => new Promise((resolve, reject) => {
  const r = new FileReader();
  r.onload = () => resolve(String(r.result).split(',', 2)[1] || '');
  r.onerror = () => reject(new Error('读不了这个文件'));
  r.readAsDataURL(file);
});

// 入池新账号（也用于「重新登录」）：页面登录 / 上传 .skex / 命令行
export default function AddAccountModal({ open, onClose, onDone, relogin }) {
  const { t } = useApp();
  const { message, modal } = AntApp.useApp();
  const [err, setErr] = useState('');
  const [phase, setPhase] = useState('idle');          // idle | waiting | ready
  const [info, setInfo] = useState(null);              // start 的返回：url、code、expires_in、interval
  const [ready, setReady] = useState(null);            // poll 返回 ready 时的账号信息
  const [alias, setAlias] = useState('');
  const [startUrl, setStartUrl] = useState('');
  const [region, setRegion] = useState('');
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState(null);
  const [pass, setPass] = useState('');
  const timer = useRef(null);
  const stop = () => { clearInterval(timer.current); timer.current = null; };

  const reset = () => { stop(); setPhase('idle'); setInfo(null); setReady(null); setErr(''); setFile(null); setPass(''); setBusy(false); };
  const close = () => {
    if (phase !== 'idle') api(LOGIN + 'cancel', { method: 'POST', body: {} }).catch(() => {});
    reset();
    onClose();
  };
  useEffect(() => () => stop(), []);
  useEffect(() => { if (!open) reset(); }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps

  const done = (text) => { reset(); message.success(text); onClose(); if (onDone) onDone(); };
  const askOverwrite = (msg, again) => modal.confirm({ title: t('覆盖已有账号？', 'Overwrite existing accounts?'), content: msg, okText: t('覆盖', 'Overwrite'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true }, onOk: again });

  const start = async () => {
    setErr('');
    try {
      const body = {};
      if (startUrl) body.start_url = startUrl;
      if (region) body.region = region;
      const r = await api(LOGIN + 'start', { method: 'POST', body });
      setInfo(r); setPhase('waiting');
      timer.current = setInterval(async () => {
        try {
          const p = await api(LOGIN + 'poll', { method: 'POST', body: {} });
          if (p.status === 'ready') { stop(); setReady(p); setAlias(p.alias); setPhase('ready'); }
        } catch (e) { stop(); setErr(e.message); setPhase('idle'); }
      }, Math.max(2, r.interval) * 1000);
    } catch (e) { setErr(e.message); }
  };
  const confirmLogin = async (overwrite) => {
    setBusy(true);
    try {
      await api(LOGIN + 'confirm', { method: 'POST', body: { alias, confirm_overwrite: overwrite } });
      done(t('已入池 ', 'Added ') + alias);
    } catch (e) {
      if (!overwrite && e.message.startsWith(OVERWRITE_PREFIX)) askOverwrite(e.message, () => confirmLogin(true));
      else setErr(e.message);
    } finally { setBusy(false); }
  };
  const upload = async (overwrite) => {
    setErr('');
    if (!file || !pass) { setErr(t('先选文件、填口令', 'Choose a file and enter the passphrase first')); return; }
    setBusy(true);
    try {
      const r = await api('/api/v1/admin/accounts/skex', { method: 'POST', body: { file_b64: await toBase64(file), passphrase: pass, confirm_overwrite: overwrite } });
      done(t(`已入池 ${r.results.length} 个号`, `Added ${r.results.length} account(s)`));
    } catch (e) {
      if (!overwrite && e.message.startsWith(OVERWRITE_PREFIX)) askOverwrite(e.message, () => upload(true));
      else setErr(e.message);
    } finally { setBusy(false); setPass(''); }
  };

  const step = phase === 'idle' ? 0 : phase === 'waiting' ? 1 : 2;
  return (
    <Modal open={open} onCancel={close} footer={null} width={580} destroyOnClose data-testid="add-account-dialog"
      title={relogin ? t('重新登录 ', 'Re-login ') + relogin.alias : t('入池新账号', 'Add account to pool')}>
      {err && <Alert type="error" showIcon style={{ marginBottom: 12 }} message={err} data-testid="add-account-message" />}
      <Tabs items={[
        { key: 'web', label: t('页面登录', 'Sign in here'), children: (
          <div>
            <Steps size="small" current={step} items={[{ title: t('获取验证码', 'Get code') }, { title: t('在浏览器授权', 'Authorize') }, { title: t('确认入池', 'Confirm') }]} style={{ margin: '8px 0 20px' }} />
            {phase === 'idle' && (
              <Space direction="vertical" style={{ width: '100%' }}>
                <Input value={startUrl} onChange={(e) => setStartUrl(e.target.value)} placeholder={t('登录地址，留空用 Builder ID', 'Start URL, empty = Builder ID')} data-testid="add-account-start-url" />
                <Input value={region} onChange={(e) => setRegion(e.target.value)} placeholder={t('登录区域，留空用 us-east-1', 'Region, empty = us-east-1')} data-testid="add-account-region" />
                <Button type="primary" onClick={start} data-testid="add-account-login-start">{t('开始登录', 'Start')}</Button>
              </Space>)}
            {phase === 'waiting' && info && (
              <Space direction="vertical" style={{ width: '100%' }}>
                <Typography.Text>{t(`在浏览器打开下面的网址，用要加入的号登录（${Math.floor(info.expires_in / 60)} 分钟内有效）：`, `Open this address in a browser and sign in with the account (valid ${Math.floor(info.expires_in / 60)} min):`)}</Typography.Text>
                <a href={info.url} target="_blank" rel="noopener noreferrer" data-testid="add-account-login-url">{info.url}</a>
                <Alert type="info" showIcon message={t('验证码', 'Code')} description={<Typography.Text copyable strong style={{ fontSize: 22, letterSpacing: 3 }} data-testid="add-account-login-code">{info.code}</Typography.Text>} />
                <Typography.Text type="secondary">{t('等待登录完成……', 'Waiting for sign-in…')}</Typography.Text>
              </Space>)}
            {phase === 'ready' && ready && (
              <Space direction="vertical" style={{ width: '100%' }}>
                <Typography.Text>{t('登录成功：', 'Signed in: ')}{ready.email_masked}</Typography.Text>
                <ul style={{ margin: 0, paddingInlineStart: 20 }}>
                  {ready.regions.map((x) => (
                    <li key={x.region}>{x.region}{x.name ? '（' + x.name + '）' : ''}：{x.used == null ? t('读不到额度', 'no reading') : `${x.used} / ${x.limit}` + (x.overage ? t('，超额 ', ', overage ') + x.overage : '')}</li>))}
                </ul>
                <Form layout="vertical"><Form.Item label={t('账号别名', 'Alias')} style={{ margin: 0 }}><Input value={alias} maxLength={64} onChange={(e) => setAlias(e.target.value)} data-testid="add-account-alias" /></Form.Item></Form>
                <Button type="primary" loading={busy} onClick={() => confirmLogin(false)} data-testid="add-account-login-confirm">{t('确认入池', 'Add to pool')}</Button>
              </Space>)}
          </div>) },
        { key: 'skex', label: t('上传 .skex 文件', 'Upload .skex'), children: (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Typography.Text type="secondary">{t('在已登录的电脑上用「导出」得到 .skex 文件，口令只用于这一次上传，服务器不保存。', 'Export a .skex file on a signed-in computer. The passphrase is only used for this upload and is not stored.')}</Typography.Text>
            <Upload.Dragger accept=".skex" maxCount={1} beforeUpload={(f) => { setFile(f); return false; }} onRemove={() => setFile(null)}>
              <p className="ant-upload-drag-icon"><InboxOutlined /></p>
              <p>{t('点击或拖拽 .skex 文件到这里', 'Click or drop a .skex file here')}</p>
            </Upload.Dragger>
            <Input.Password autoComplete="off" value={pass} onChange={(e) => setPass(e.target.value)} placeholder={t('导出时设的口令', 'Passphrase set at export')} data-testid="add-account-skex-passphrase" />
            <Button type="primary" loading={busy} onClick={() => upload(false)} data-testid="add-account-skex-submit">{t('入池', 'Add')}</Button>
          </Space>) },
        { key: 'cli', label: t('命令行', 'Command line'), children: (
          <div>
            <Typography.Paragraph type="secondary">{t('在已登录该账号的机器上运行（网页不收账号令牌）：', 'Run on a machine that is already signed in (the web page never sees tokens):')}</Typography.Paragraph>
            <Typography.Paragraph code copyable>sk pool push</Typography.Paragraph>
            <Typography.Paragraph type="secondary">{t('批量：', 'Bulk:')} <Typography.Text code copyable>sk pool import</Typography.Text></Typography.Paragraph>
          </div>) },
      ]} />
      <Alert type="warning" showIcon message={t('已在池里的号会提示「继续会覆盖它们的令牌」，要再确认一次。', 'Accounts already in the pool ask for a second confirmation before their tokens are overwritten.')} />
    </Modal>
  );
}
