import React, { useState } from 'react';
import { Card, Alert, Table, Tag, Input, Button, Space, Typography, Popconfirm } from 'antd';
import { Page } from '../ui.jsx';
import { useLang, useDB, useWhen } from '../store.jsx';

const LABELS = {
  public_url: ['服务公网地址', 'Public URL', 'https:// 开头，飞书登录回调用它拼地址', 'Starts with https://. Used for the Feishu login callback.'],
  feishu_app_id: ['飞书应用 ID', 'Feishu app ID', '飞书开放平台里应用的 App ID', 'App ID from the Feishu open platform'],
  feishu_app_secret: ['飞书应用密钥', 'Feishu app secret', '飞书开放平台里应用的 App Secret', 'App Secret from the Feishu open platform'],
  feishu_admin_group: ['管理员飞书群 ID', 'Admin group ID', '群里的人是管理员', 'Members are admins'],
  feishu_viewer_group: ['查看者飞书群 ID', 'Viewer group ID', '群里的人是查看者', 'Members are viewers'],
  alert_webhook: ['告警群机器人地址', 'Alert webhook', 'https:// 开头的群机器人 Webhook', 'A https:// group-bot webhook'],
};

export default function Sensitive({ mobile }) {
  const { t, lang } = useLang();
  const when = useWhen();
  const db = useDB();
  const [vals, setVals] = useState({});
  const SOURCE = { page: [t('已设置（本页）', 'Set (this page)'), 'success'], startup: [t('已设置（启动配置）', 'Set (startup config)'), 'success'], none: [t('未设置', 'Not set'), 'warning'] };
  const save = (r) => {
    const v = (vals[r.key] || '').trim();
    if (!v) { db.notify.warning(t('请先输入内容', 'Enter a value first')); return; }
    if ((r.key === 'public_url' || r.key === 'alert_webhook') && !/^https:\/\//.test(v)) { db.notify.error(t('保存失败：要以 https:// 开头', 'Save failed: must start with https://')); return; }
    db.saveSensitive(r.key, v); setVals({ ...vals, [r.key]: '' });
    db.notify.success(t('已保存：', 'Saved: ') + LABELS[r.key][lang === 'zh' ? 0 : 1]);
  };
  const cols = [
    { title: t('参数', 'Setting'), key: 'k', width: 240, render: (_, r) => <div><b>{LABELS[r.key][lang === 'zh' ? 0 : 1]}</b><div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{LABELS[r.key][lang === 'zh' ? 2 : 3]}</Typography.Text></div></div> },
    { title: t('状态', 'Status'), key: 's', width: 190, render: (_, r) => <div><Tag color={SOURCE[r.source][1]}>{SOURCE[r.source][0]}</Tag>{r.updated_at && <div><Typography.Text type="secondary" style={{ fontSize: 12 }}>{when(r.updated_at)}</Typography.Text></div>}</div> },
    { title: t('当前值', 'Current'), key: 'v', responsive: ['md'], render: (_, r) => (r.secret ? (r.set ? <Typography.Text type="secondary">{t('（不显示）', '(hidden)')}</Typography.Text> : '') : r.value) },
    { title: t('修改', 'Change'), key: 'op', width: 380, render: (_, r) => (
      <Space.Compact style={{ width: '100%' }}>
        <Input type={r.secret ? 'password' : 'text'} autoComplete="off" value={vals[r.key] || ''} onChange={(e) => setVals({ ...vals, [r.key]: e.target.value })} placeholder={r.secret ? (r.set ? t('输入新值替换，留空不改', 'New value; empty = keep') : t('输入值', 'Value')) : (r.value || t('输入值', 'Value'))} onPressEnter={() => save(r)} />
        <Button type="primary" onClick={() => save(r)}>{t('保存', 'Save')}</Button>
        {r.source === 'page' && <Popconfirm title={t('清除本页设置的值？', 'Clear the value set here?')} description={t('会回到启动配置的值。', 'Falls back to the startup config.')} okText={t('清除', 'Clear')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true }} onConfirm={() => { db.clearSensitive(r.key); db.notify.success(t('已清除', 'Cleared')); }}><Button danger>{t('清除', 'Clear')}</Button></Popconfirm>}
      </Space.Compact>) },
  ];
  return (
    <Page title={t('敏感参数', 'Secrets')} desc={t('飞书应用、告警机器人等不进仓库的参数。只有管理员能看和改', 'Feishu app, alert bot and other settings kept out of the repo. Admins only')}>
      <Alert type="warning" showIcon style={{ marginBottom: 16 }} message={t('这里设的值加密存在服务器数据库里，优先于启动配置，保存后马上生效。', 'Values are stored encrypted in the server database, override startup config and apply immediately.')}
        description={t('密钥类的项保存后不再显示原值，输入框留空就是不改。改飞书应用 ID、密钥或公网地址会影响飞书登录；如果没人能登录，在服务器上运行 python3 -m poolsvc.main clear-sensitive 后重启服务。', 'Secrets are never shown again; empty = unchanged. Changing the Feishu app ID/secret or public URL affects Feishu login. If nobody can log in, run python3 -m poolsvc.main clear-sensitive on the server and restart.')} />
      <Card styles={{ body: { padding: 0 } }}>
        <Table rowKey="key" dataSource={db.sensitive} columns={cols} pagination={false} scroll={{ x: 900 }} />
      </Card>
    </Page>
  );
}
