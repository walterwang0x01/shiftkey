import React, { useEffect, useRef, useState } from 'react';
import { Modal, Tabs, Steps, Button, Space, Alert, Typography, Upload, Input, Select, Form, App as AntApp } from 'antd';
import { InboxOutlined, CheckCircleFilled } from '@ant-design/icons';
import { api } from '../api.js';
import { useApp } from '../ctx.jsx';
import LoginPanel from './LoginPanel.jsx';
import { addressHint, failKind } from '../lib/loginCode.js';

const LOGIN = '/api/v1/admin/accounts/login/';
// 服务端对「已在池里」的号返回这句开头的错误，用户确认后带 confirm_overwrite 再发一次
const OVERWRITE_PREFIX = '这些号已在池里，继续会覆盖它们的令牌：';

const BUILDER = { url: 'https://view.awsapps.com/start', region: 'us-east-1' };
const OTHER = '__other__';
const BUILDER_KEY = '__builder__';
const hint = (text) => <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>{text}</Typography.Text>;

const toBase64 = (file) => new Promise((resolve, reject) => {
  const r = new FileReader();
  r.onload = () => resolve(String(r.result).split(',', 2)[1] || '');
  r.onerror = () => reject(new Error('读不了这个文件'));
  r.readAsDataURL(file);
});

// 入池新账号（也用于「重新登录」）：页面登录 / 上传 .skex / 命令行
export default function AddAccountModal({ open, onClose, onDone, relogin, restore }) {
  const target = restore || relogin;      // 恢复 / 重新登录：只认登回这个号
  const { t } = useApp();
  const { message, modal } = AntApp.useApp();
  const [err, setErr] = useState('');
  const [phase, setPhase] = useState('idle');          // idle | waiting | ready
  const [info, setInfo] = useState(null);              // start 的返回：url、code、expires_in、interval
  const [ready, setReady] = useState(null);            // poll 返回 ready 时的账号信息
  const [outcome, setOutcome] = useState(null);        // 轮询结束但没成功：{kind: denied|expired|error, text}
  const [alias, setAlias] = useState('');
  const [pick, setPick] = useState(BUILDER_KEY);     // 登录地址下拉：池里用过的 | 个人 Builder ID | 其他
  const [pool, setPool] = useState([]);                // 池里用过的 {start_url, region, count}
  const [startUrl, setStartUrl] = useState(BUILDER.url);
  const [region, setRegion] = useState(BUILDER.region);
  const [busy, setBusy] = useState(false);
  const [file, setFile] = useState(null);
  const [pass, setPass] = useState('');
  const timer = useRef(null);
  const stop = () => { clearInterval(timer.current); timer.current = null; };

  const reset = () => { stop(); setPhase('idle'); setInfo(null); setReady(null); setOutcome(null); setErr(''); setFile(null); setPass(''); setBusy(false); };
  const close = () => {
    if (phase !== 'idle') api(LOGIN + 'cancel', { method: 'POST', body: {} }).catch(() => {});
    reset();
    onClose();
  };
  useEffect(() => () => stop(), []);
  useEffect(() => { if (!open) reset(); }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps
  // 打开时取池里用过的登录地址，默认选用得最多的；池里没号就用 Builder ID。取不到也不影响手填。
  useEffect(() => {
    if (!open) return;
    api(LOGIN + 'options').then((r) => {
      const list = r.items.filter((x) => x.start_url !== BUILDER.url);
      setPool(list);
      const top = r.items[0];
      if (top && top.start_url !== BUILDER.url) choose('pool:' + top.start_url + '|' + top.region, list);
      else choose(BUILDER_KEY, list);
    }).catch(() => setPool([]));
  }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps
  const choose = (key, list = pool) => {
    setPick(key);
    if (key === BUILDER_KEY) { setStartUrl(BUILDER.url); setRegion(BUILDER.region); }
    else if (key === OTHER) { setStartUrl(''); }
    else { const [u, r] = key.slice(5).split('|'); setStartUrl(u); setRegion(r || BUILDER.region); }
  };

  const done = (text) => { reset(); message.success(text); onClose(); if (onDone) onDone(); };
  const askOverwrite = (msg, again) => modal.confirm({ title: t('覆盖已有账号？', 'Overwrite existing accounts?'), content: msg, okText: t('覆盖', 'Overwrite'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true }, onOk: again });

  const start = async () => {
    setErr('');
    try {
      const body = {};
      if (startUrl.trim()) body.start_url = startUrl.trim();
      if (region.trim()) body.region = region.trim();
      const r = await api(LOGIN + 'start', { method: 'POST', body });
      setInfo(r); setPhase('waiting');
      timer.current = setInterval(async () => {
        try {
          const p = await api(LOGIN + 'poll', { method: 'POST', body: {} });
          if (p.status === 'ready') { stop(); setReady(p); setAlias(p.alias); setPhase('ready'); }
        } catch (e) { stop(); setOutcome({ kind: failKind(e), text: e.message }); }
      }, Math.max(2, r.interval) * 1000);
    } catch (e) { setErr(e.message); }
  };
  // 重新获取验证码：先作废旧的，再按同一个登录地址开新的
  const restart = async () => {
    stop();
    await api(LOGIN + 'cancel', { method: 'POST', body: {} }).catch(() => {});
    setInfo(null); setOutcome(null); setPhase('idle');
    await start();
  };
  const confirmLogin = async (overwrite) => {
    setBusy(true);
    try {
      await api(LOGIN + 'confirm', { method: 'POST', body: { alias, confirm_overwrite: overwrite, expect_account_id: target ? target.account_id : undefined } });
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
      title={restore ? t('恢复 ', 'Restore ') + restore.alias : relogin ? t('重新登录 ', 'Re-login ') + relogin.alias : t('入池新账号', 'Add account to pool')}>
      {restore && <Alert type="info" showIcon style={{ marginBottom: 12 }} data-testid="add-account-restore-note" message={t('移出时令牌已删掉，要用这个号重新登录一次。登录后回到可借，标签和历史用量都还在；登录的不是这个号不会入池。', 'Its token was deleted on removal, so sign in with this account once more. It becomes lendable again with its labels and usage history; signing in with a different account adds nothing.')} />}
      {err && <Alert type="error" showIcon style={{ marginBottom: 12 }} message={err} data-testid="add-account-message" />}
      <Tabs items={[
        { key: 'web', label: t('页面登录', 'Sign in here'), children: (
          <div>
            <Alert type="info" showIcon style={{ marginBottom: 12 }} message={t('怎么加：号池给你一个验证码，点按钮在浏览器里用要加的号登录，回来点「确认入池」。', 'How: the pool gives you a code, you sign in with the account in your browser, then come back and click "Add to pool".')} />
            <Steps size="small" current={step} items={[{ title: t('获取验证码', 'Get code') }, { title: t('在浏览器授权', 'Authorize') }, { title: t('确认入池', 'Confirm') }]} style={{ margin: '8px 0 20px' }} />
            {phase === 'idle' && (
              <div>
                <Select value={pick} onChange={(k) => choose(k)} style={{ width: '100%' }} data-testid="add-account-start-pick"
                  options={[
                    ...pool.map((x) => ({ value: 'pool:' + x.start_url + '|' + x.region, label: `${x.start_url}（${t('池里 ' + x.count + ' 个号在用', x.count + ' in pool')}）` })),
                    { value: BUILDER_KEY, label: t('个人 Builder ID（个人账号）', 'Personal Builder ID') },
                    { value: OTHER, label: t('其他地址（手填）', 'Other address (type it)') }]} />
                {hint(t('这个号是从哪里登录的。公司统一登录的选上面的公司地址；自己注册的个人号选 Builder ID。', 'Where this account signs in. Pick your company address, or Builder ID for a personal account.'))}
                {(() => {
                  const h = addressHint(startUrl, pool);
                  if (!h) return null;
                  if (h === 'not-pool' && pick === BUILDER_KEY) return null;   // 选个人 Builder ID 是有意的
                  return <Alert type="warning" showIcon style={{ marginTop: 8 }} data-testid="add-account-address-hint"
                    message={h === 'format'
                      ? t('这个地址看起来不是 AWS 登录门户（应是 https://xxx.awsapps.com/start）。', 'This does not look like an AWS sign-in portal (expected https://xxx.awsapps.com/start).')
                      : t('池里的号不是从这个地址登录的。选错的话，登录后会找不到 Kiro 配置。', 'Accounts in the pool do not sign in here. If this is wrong, the account will have no Kiro profile.')} />;
                })()}
                {pick === OTHER && <div style={{ marginTop: 8 }}>
                  <Input value={startUrl} onChange={(e) => setStartUrl(e.target.value)} placeholder="https://xxx.awsapps.com/start" data-testid="add-account-start-url" />
                  {hint(t('管理员给你的登录网址，以 https:// 开头。', 'The sign-in URL your admin gave you, starting with https://.'))}
                </div>}
                <div style={{ marginTop: 12 }}>
                  <Input value={region} onChange={(e) => setRegion(e.target.value)} placeholder="us-east-1" data-testid="add-account-region" />
                  {hint(t('登录服务所在的区域，选了地址会自动带出，不确定就别改。', 'Region of the sign-in service. Filled in for you; leave it if unsure.'))}
                </div>
                <Button type="primary" onClick={start} style={{ marginTop: 16 }} disabled={!startUrl.trim() || !region.trim()} data-testid="add-account-login-start">{t('获取验证码', 'Get code')}</Button>
              </div>)}
            {phase === 'waiting' && info && <LoginPanel key={info.code} info={info} outcome={outcome} onRestart={restart} onExpire={() => { stop(); api(LOGIN + 'cancel', { method: 'POST', body: {} }).catch(() => {}); }} />}
            {phase === 'ready' && ready && (
              <Space direction="vertical" style={{ width: '100%' }}>
                <Typography.Text strong data-testid="login-success"><CheckCircleFilled style={{ color: '#52c41a', marginInlineEnd: 6 }} />{t('登录成功：', 'Signed in: ')}{ready.email_masked}</Typography.Text>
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
            <Typography.Text type="secondary">{t('文件从哪来：在装了 ShiftKey、已登录这些号的电脑上，打开 ShiftKey 界面，点按钮行里的「导出」（没看到就点「更多」），设一个密码，会得到一个 .skex 文件。文件里是那台电脑上的所有账号。', 'Where the file comes from: on a computer with ShiftKey signed in to these accounts, open the ShiftKey page and click "Export" in the button row (under "More" if you do not see it). Set a password and you get a .skex file with all accounts on that computer.')}</Typography.Text>
            <Upload.Dragger accept=".skex" maxCount={1} beforeUpload={(f) => { setFile(f); return false; }} onRemove={() => setFile(null)}>
              <p className="ant-upload-drag-icon"><InboxOutlined /></p>
              <p>{t('点击或拖拽 .skex 文件到这里', 'Click or drop a .skex file here')}</p>
            </Upload.Dragger>
            <Input.Password autoComplete="off" value={pass} onChange={(e) => setPass(e.target.value)} placeholder={t('导出时设的密码', 'Password set at export')} data-testid="add-account-skex-passphrase" />
            {hint(t('就是导出时填的那个「密码」，只用这一次，服务器不保存。', 'The password you typed when exporting. Used once and not stored.'))}
            <Button type="primary" loading={busy} onClick={() => upload(false)} data-testid="add-account-skex-submit">{t('入池', 'Add')}</Button>
            {hint(t('池里已有的号会先问你要不要覆盖。', 'Accounts already in the pool ask before being overwritten.'))}
          </Space>) },
        { key: 'cli', label: t('命令行（高级）', 'Command line (advanced)'), children: (
          <div>
            <Typography.Paragraph type="secondary">{t('在已登录该账号的机器上运行（网页不收账号令牌）：', 'Run on a machine that is already signed in (the web page never sees tokens):')}</Typography.Paragraph>
            <Typography.Paragraph code copyable>sk pool push</Typography.Paragraph>
            <Typography.Paragraph type="secondary">{t('批量：', 'Bulk:')} <Typography.Text code copyable>sk pool import</Typography.Text></Typography.Paragraph>
          </div>) },
      ]} />
    </Modal>
  );
}
