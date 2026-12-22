import React, { useState } from 'react';
import { Card, Table, Tag, Input, Button, Space, Alert, Typography, Result, Popconfirm, App as AntApp } from 'antd';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { ago } from '../lib/format.js';
import { clearConsequence } from '../lib/sensitive.js';

const LABELS = {
  public_url: ['服务公网地址', 'Public URL', 'https:// 开头，飞书登录回调用它拼地址', 'Starts with https://. Used for the Feishu login callback.'],
  feishu_app_id: ['飞书应用 ID', 'Feishu app ID', '飞书开放平台里应用的 App ID', 'App ID from the Feishu open platform'],
  feishu_app_secret: ['飞书应用密钥', 'Feishu app secret', '飞书开放平台里应用的 App Secret', 'App Secret from the Feishu open platform'],
  feishu_admin_group: ['管理员飞书群 ID', 'Admin Feishu group ID', '群里的人是管理员', 'People in this group are admins'],
  feishu_viewer_group: ['查看者飞书群 ID', 'Viewer Feishu group ID', '群里的人是查看者', 'People in this group are viewers'],
  alert_webhook: ['告警群机器人地址', 'Alert bot webhook', 'https:// 开头的群机器人 Webhook', 'Group-bot webhook starting with https://'],
};
const SOURCE = { page: ['已设置（本页）', 'Set (this page)', 'success'], startup: ['已设置（启动配置）', 'Set (startup config)', 'success'], none: ['未设置', 'Not set', 'warning'] };

export default function Sensitive() {
  const { t, lang, isAdmin } = useApp();
  const { message } = AntApp.useApp();
  const data = useLoad(() => (isAdmin ? api('/api/v1/admin/sensitive') : Promise.resolve(null)), [isAdmin]);
  const [vals, setVals] = useState({});
  const [busy, setBusy] = useState('');
  const L = (k) => LABELS[k] || [k, k, '', ''];
  const name = (k) => (lang === 'zh' ? L(k)[0] : L(k)[1]);

  if (!isAdmin) {
    return <Page title={t('敏感参数', 'Secrets')}><Result status="403" subTitle={<span data-testid="settings-admin-only">{t('只有管理员能查看和修改敏感参数。', 'Only admins can view or change these.')}</span>} /></Page>;
  }
  const send = async (payload, ok, key) => {
    setBusy(key);
    try {
      const d = await api('/api/v1/admin/sensitive', { method: 'PUT', body: payload });
      message.success(ok); setVals((v) => ({ ...v, [key]: '' })); data.reload(); return d;
    } catch (e) { message.error(e.message); } finally { setBusy(''); }
  };
  const cols = [
    { title: t('参数', 'Setting'), key: 'k', render: (_, it) => <div><b>{name(it.key)}</b><div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{lang === 'zh' ? L(it.key)[2] : L(it.key)[3]}</Typography.Text></div></div> },
    { title: t('状态', 'Status'), key: 's', width: 190, render: (_, it) => { const s = SOURCE[it.source] || [it.source, it.source, 'default']; return <div data-testid={'settings-state-' + it.key}><Tag color={s[2]} bordered={false}>{lang === 'zh' ? s[0] : s[1]}</Tag>{it.updated_at && <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{ago(it.updated_at, lang)}</Typography.Text></div>}</div>; } },
    { title: t('当前值', 'Current value'), key: 'v', responsive: ['md'], render: (_, it) => <span data-testid={'settings-value-' + it.key}>{it.secret ? (it.set ? t('（不显示）', '(hidden)') : '') : (it.value || '')}</span> },
    { title: t('修改', 'Change'), key: 'm', width: 480, render: (_, it) => {
      const Inp = it.secret ? Input.Password : Input;
      return (
        <div style={{ display: 'flex', alignItems: 'center', gap: 32 }}>
        <Space.Compact style={{ flex: 1, minWidth: 0 }}>
          <Inp autoComplete="off" value={vals[it.key] || ''} onChange={(e) => setVals({ ...vals, [it.key]: e.target.value })} data-testid={'settings-input-' + it.key}
            placeholder={it.secret ? (it.set ? t('输入新值替换，留空不改', 'New value; empty = keep') : t('输入值', 'Enter a value')) : (it.value || t('输入值', 'Enter a value'))} />
          <Button type="primary" loading={busy === it.key} data-testid={'settings-save-' + it.key}
            onClick={() => { const v = (vals[it.key] || '').trim(); if (!v) { message.warning(t('请先输入 ', 'Enter a value for ') + name(it.key)); return; } send({ changes: { [it.key]: vals[it.key] } }, t('已保存 ', 'Saved ') + name(it.key), it.key); }}>{t('保存', 'Save')}</Button>
        </Space.Compact>
          {it.source === 'page' && (
            <Popconfirm title={t(`清除本页设置的${name(it.key)}？`, `Clear ${name(it.key)} set on this page?`)} description={<div style={{ maxWidth: 300 }} data-testid={'settings-clear-note-' + it.key}>{clearConsequence(it.key, lang)}</div>} okText={t('清除', 'Clear')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true }}
              onConfirm={() => send({ clear: [it.key] }, t('已清除 ', 'Cleared ') + name(it.key), it.key)}>
              <Button danger data-testid={'settings-clear-' + it.key}>{t('清除', 'Clear')}</Button></Popconfirm>)}
        </div>); } },
  ];
  return (
    <Page title={t('敏感参数', 'Secrets')} desc={t('飞书应用、告警机器人等不进仓库的参数。只有管理员能看和改', 'Feishu app, alert bot and other settings kept out of the repo. Admins only')}
      loading={data.loading && !data.data} error={data.error} onRetry={data.reload}>
      <Alert type="warning" showIcon style={{ marginBottom: 16 }} data-testid="settings-notice"
        message={<b>{t('这里设的值加密存在服务器的数据库里，优先于启动配置，保存后马上生效。', 'Values set here are stored encrypted in the server database, override the startup config and apply at once.')}</b>}
        description={<span style={{ fontSize: 12 }}>{t('密钥类的项保存后不再显示原值，输入框留空就是不改。改飞书应用 ID、密钥或公网地址会影响飞书登录：已登录的会话不受影响，填错了可以在这里改回。如果没人能登录，在服务器上运行 python3 -m poolsvc.main clear-sensitive 后重启服务。',
          'Secret values are never shown again; an empty box means no change. Changing the Feishu app ID, secret or public URL affects Feishu login: signed-in sessions are not affected and you can change it back here. If nobody can sign in, run python3 -m poolsvc.main clear-sensitive on the server and restart.')}</span>} />
      <Card><Table rowKey="key" size="middle" dataSource={data.data ? data.data.items : []} columns={cols} pagination={false} scroll={{ x: 760 }} data-testid="settings-rows"
        onRow={(it) => ({ 'data-testid': 'settings-row-' + it.key })} /></Card>
    </Page>
  );
}
