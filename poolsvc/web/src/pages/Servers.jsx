import React, { useState } from 'react';
import { Card, Steps, Form, Input, Checkbox, Select, Button, Table, Tag, Space, Alert, Typography, Statistic, Popconfirm, Modal, Empty, Badge, Tooltip, App as AntApp } from 'antd';
import { PlusOutlined, CheckOutlined, CloseOutlined, SettingOutlined, SwapOutlined, StopOutlined, LaptopOutlined } from '@ant-design/icons';
import { api, fetchAll } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { DeviceDrawer } from '../components/DeviceSettings.jsx';
import { ago } from '../lib/format.js';
import { whyText } from '../lib/deviceLogin.js';
import { DeviceLoginStart, DeviceLoginPanel, DeviceLoginTag } from '../components/DeviceLogin.jsx';
import { usePoolAccounts } from '../components/DeviceSettings.jsx';

const ADMIN = '/api/v1/admin/servers';

export default function Servers() {
  const { t, lang, isAdmin } = useApp();
  const { message } = AntApp.useApp();
  const [form] = Form.useForm();
  const data = useLoad(async () => {
    const list = await api(ADMIN);
    if (!isAdmin) return { list: list.items, pending: [], owners: [] };
    const [pend, people] = await Promise.all([api(ADMIN + '/pending'), fetchAll('/api/v1/web/people', 100)]);
    return { list: list.items, pending: pend.items, owners: people.filter((p) => p.status === 'active' && p.person_id !== 'server-pool') };
  }, [isAdmin]);
  const d = data.data || { list: [], pending: [], owners: [] };
  const [cmd, setCmd] = useState(null);
  const [busy, setBusy] = useState(false);
  const [drawer, setDrawer] = useState(null);
  const [revoke, setRevoke] = useState(null);
  const [loginDev, setLoginDev] = useState(null);
  const [loginId, setLoginId] = useState(null);
  const accounts = usePoolAccounts();
  const [owner, setOwner] = useState({});
  const ownerOpts = d.owners.map((p) => ({ value: p.person_id, label: p.name }));

  // 吊销的服务器拿过设备令牌模式的完整包时，号池的提示（列出这些号）原样带上
  const act = async (fn, ok) => { try { const d = await fn(); message.success(ok + (d && d.full_token_accounts && d.notice ? '。' + d.notice : '')); data.reload(); } catch (e) { message.error(e.message); } };
  const gen = async (v) => {
    setBusy(true);
    try {
      const r = await api(ADMIN + '/codes', { method: 'POST', body: { name: v.name, owner_person_id: v.owner, needs_approval: !!v.needs } });
      setCmd({ text: r.command, deadline: Date.parse(r.expires_at) });
    } catch (e) { message.error(e.message); } finally { setBusy(false); }
  };
  const STATUS = { active: [t('正常', 'Active'), 'success'], pending_transfer: [t('待转交', 'Pending transfer'), 'warning'] };

  const pendingCols = [
    { title: t('名称', 'Name'), dataIndex: 'name' },
    { title: t('负责人', 'Owner'), dataIndex: 'owner_name' },
    { title: t('设备自报（仅供参考）', 'Self-reported (hint only)'), key: 'r', responsive: ['md'], render: (_, r) => `${r.reported_name}（${r.reported_os}）` },
    { title: t('申请时间', 'Requested'), dataIndex: 'requested_at', render: (v) => ago(v, lang) },
    { title: '', key: 'op', render: (_, r) => (
      <Space>
        <Button type="primary" size="small" icon={<CheckOutlined />} data-testid={'servers-approve-' + r.request_id}
          onClick={() => act(() => api(ADMIN + '/requests/' + r.request_id + '/approve', { method: 'POST' }), t(`已批准 ${r.name}`, `Approved ${r.name}`))}>{t('批准', 'Approve')}</Button>
        <Popconfirm title={t('拒绝这台服务器？', 'Reject this server?')} okText={t('拒绝', 'Reject')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true }}
          onConfirm={() => act(() => api(ADMIN + '/requests/' + r.request_id + '/reject', { method: 'POST' }), t('已拒绝', 'Rejected'))}>
          <Button size="small" danger icon={<CloseOutlined />} data-testid={'servers-reject-' + r.request_id}>{t('拒绝', 'Reject')}</Button>
        </Popconfirm>
      </Space>) },
  ];
  const cols = [
    { title: t('名称', 'Name'), dataIndex: 'name', sorter: (a, b) => a.name.localeCompare(b.name), render: (v, s) => <span><b>{v}</b><DeviceLoginTag d={s} onOpen={setLoginId} /></span> },
    { title: t('系统', 'OS'), dataIndex: 'os', responsive: ['md'] },
    { title: t('负责人', 'Owner'), dataIndex: 'owner_name' },
    { title: t('状态', 'Status'), key: 's', render: (_, s) => { if (s.revoked) return <Tag color="error">{t('已吊销', 'Revoked')}</Tag>; const st = STATUS[s.status] || [s.status, 'default']; return <Tag color={st[1]}>{st[0]}</Tag>; } },
    { title: t('最后上报', 'Last report'), dataIndex: 'last_renew_at', sorter: (a, b) => Date.parse(a.last_renew_at || 0) - Date.parse(b.last_renew_at || 0), render: (v) => ago(v, lang, t('没有上报', 'Never')) },
    ...(isAdmin ? [{ title: '', key: 'op', render: (_, s) => !s.revoked && (
      <Space wrap>
        <Popconfirm icon={<SwapOutlined />} title={t('转交给', 'Transfer to')} description={<Select style={{ width: 160 }} value={owner[s.device_id] ?? s.owner_person_id} onChange={(v) => setOwner({ ...owner, [s.device_id]: v })} options={ownerOpts} data-testid={'servers-transfer-select-' + s.device_id} />}
          okText={t('转交', 'Transfer')} cancelText={t('取消', 'Cancel')}
          onConfirm={() => act(() => api(ADMIN + '/' + encodeURIComponent(s.device_id) + '/transfer', { method: 'POST', body: { owner_person_id: owner[s.device_id] ?? s.owner_person_id } }), t('已转交', 'Transferred'))}>
          <Button size="small" icon={<SwapOutlined />} data-testid={'servers-transfer-' + s.device_id}>{t('转交', 'Transfer')}</Button></Popconfirm>
        {'device_login_ready' in s && (<Tooltip title={s.device_login_ready ? '' : whyText(s.device_login_why, lang)}>
          <Button size="small" icon={<LaptopOutlined />} disabled={!s.device_login_ready} onClick={() => setLoginDev(s)} data-testid={'servers-device-login-' + s.device_id}>{t('在这台机器上登录', 'Sign in on this machine')}</Button></Tooltip>)}
        <Button size="small" icon={<SettingOutlined />} onClick={() => setDrawer(s)} data-testid={'servers-settings-' + s.device_id}>{t('设置', 'Settings')}</Button>
        <Button size="small" danger icon={<StopOutlined />} onClick={() => setRevoke(s)} data-testid={'servers-revoke-' + s.device_id}>{t('吊销', 'Revoke')}</Button>
      </Space>) }] : []),
  ];

  return (
    <Page title={t('服务器', 'Servers')} desc={t('没有浏览器的机器（比如远程开发机）加入号池', 'Machines without a browser (e.g. remote dev boxes) join the pool')}
      loading={data.loading && !data.data} error={data.error} onRetry={data.reload}>
      {isAdmin && (<>
        <Card title={t('添加服务器', 'Add a server')} style={{ marginBottom: 16 }}>
          <Steps size="small" responsive current={cmd ? 1 : 0} items={[{ title: t('生成命令', 'Generate command'), description: t('填名称、选负责人', 'Name and owner') }, { title: t('在服务器上粘贴', 'Paste on the server'), description: t('10 分钟内有效，只能用一次', 'Valid 10 min, one use') }, { title: t('自动加入', 'Joins by itself'), description: t('默认已批准；勾了「还要批准」才到下面「待批准」点批准', 'Pre-approved; tick "also approve" to approve below') }]} />
          <Form form={form} layout="inline" onFinish={gen} style={{ marginTop: 20, rowGap: 12 }}>
            <Form.Item name="name" rules={[{ required: true, message: t('请填服务器名称', 'Enter a name') }, { max: 64, message: t('最长 64 个字符', 'At most 64 characters') }]}>
              <Input placeholder={t('服务器名称，如 dev-server-03', 'Server name, e.g. dev-server-03')} style={{ width: 260 }} maxLength={64} data-testid="servers-name-input" />
            </Form.Item>
            <Form.Item name="owner" rules={[{ required: true, message: t('请选负责人', 'Choose an owner') }]}><Select placeholder={t('负责人', 'Owner')} style={{ width: 160 }} options={ownerOpts} data-testid="servers-owner-select" /></Form.Item>
            <Form.Item name="needs" valuePropName="checked"><Checkbox data-testid="servers-needs-approval">{t('粘贴后还要我在这里批准', 'I also want to approve it here after pasting')}</Checkbox></Form.Item>
            <Form.Item><Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={busy} data-testid="servers-add-button">{t('生成命令', 'Generate')}</Button></Form.Item>
          </Form>
          {cmd && (
            <div style={{ marginTop: 16 }}>
              <Typography.Text type="secondary">{t('在服务器上运行：', 'Run on the server:')} </Typography.Text>
              <Statistic.Countdown value={cmd.deadline} format="mm:ss" valueStyle={{ fontSize: 14, display: 'inline' }} onFinish={() => setCmd(null)} />
              <Typography.Paragraph code copyable style={{ marginTop: 8, wordBreak: 'break-all' }} data-testid="servers-command">{cmd.text}</Typography.Paragraph>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('用完后请清掉 shell 历史里的这一行。', 'Clear this line from your shell history afterwards.')}</Typography.Text>
            </div>)}
        </Card>
        <Card title={<Space>{t('待批准', 'Pending approval')}{d.pending.length > 0 && <Badge count={d.pending.length} color="#faad14" />}</Space>} style={{ marginBottom: 16 }} data-testid="servers-pending-card">
          <Table rowKey="request_id" size="middle" dataSource={d.pending} columns={pendingCols} pagination={false} scroll={{ x: 520 }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('没有待批准的设备', 'Nothing pending')} /> }} />
        </Card>
      </>)}
      <Card title={t('服务器', 'Servers')}>
        <Table rowKey="device_id" size="middle" dataSource={d.list} columns={cols} scroll={{ x: 640 }} pagination={{ pageSize: 6, hideOnSinglePage: true }} data-testid="servers-table"
          onRow={(s) => ({ 'data-testid': 'servers-row-' + s.device_id })}
          locale={{ emptyText: <Empty description={t('还没有服务器。在上面填名称、点「生成命令」。', 'No servers yet. Fill in a name and generate a command above.')} /> }} />
      </Card>
      <DeviceDrawer dev={drawer} onClose={() => setDrawer(null)} onSaved={data.reload} />
      <DeviceLoginStart open={!!loginDev} device={loginDev} accounts={accounts} onClose={() => setLoginDev(null)} onStarted={setLoginId} />
      <DeviceLoginPanel loginId={loginId} onClose={() => { setLoginId(null); data.reload(); }} />
      <Modal open={!!revoke} title={t('吊销 ', 'Revoke ') + (revoke ? revoke.name : '') + '？'} okText={t('确认吊销', 'Revoke')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true, 'data-testid': 'servers-revoke-confirm' }} onCancel={() => setRevoke(null)}
        onOk={async () => { const s = revoke; setRevoke(null); await act(() => api('/api/v1/admin/devices/' + encodeURIComponent(s.device_id) + '/revoke', { method: 'POST' }), t('已吊销', 'Revoked')); }}>
        <Alert type="error" showIcon message={t('租约立刻收回；在线设备 1 分钟内收回，关机的设备最晚 1 小时。', 'The lease ends now. Online devices are cut off within 1 minute; devices that are off, within 1 hour at most.')} />
      </Modal>
    </Page>
  );
}
