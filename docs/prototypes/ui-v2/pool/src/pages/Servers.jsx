import React, { useState } from 'react';
import { Card, Steps, Form, Input, Select, Button, Table, Tag, Space, Alert, Typography, Statistic, Popconfirm, Modal, Empty, Badge } from 'antd';
import { PlusOutlined, CheckOutlined, CloseOutlined, SettingOutlined, SwapOutlined, StopOutlined } from '@ant-design/icons';
import { Page } from '../ui.jsx';
import { DeviceDrawer } from '../devset.jsx';
import { useLang, useDB, useWhen } from '../store.jsx';

export default function Servers({ mobile }) {
  const { t } = useLang();
  const when = useWhen();
  const db = useDB();
  const [form] = Form.useForm();
  const [cmd, setCmd] = useState(null);
  const [busy, setBusy] = useState(false);
  const [drawer, setDrawer] = useState(null);
  const [revoke, setRevoke] = useState(null);
  const [owner, setOwner] = useState({});
  const owners = db.people.filter((p) => p.status === 'active' && p.person_id !== 'server-pool');
  const ownerOpts = owners.map((p) => ({ value: p.person_id, label: p.name }));
  const servers = db.devices.filter((d) => d.server);

  const gen = (v) => {
    setBusy(true);
    setTimeout(() => {
      setBusy(false);
      setCmd({ text: `curl -fsSL https://pool.example.com/join.sh | sh -s -- --code SK-${Math.random().toString(36).slice(2, 6).toUpperCase()}-${Math.random().toString(36).slice(2, 8).toUpperCase()} --name ${v.name}`, deadline: Date.now() + 600000 });
      db.notify.success(t('命令已生成（演示）', 'Command generated (demo)'));
    }, 600);
  };
  const STATUS = { active: [t('正常', 'Active'), 'success'], pending_transfer: [t('待转交', 'Pending transfer'), 'warning'] };

  const pendingCols = [
    { title: t('名称', 'Name'), dataIndex: 'name' },
    { title: t('负责人', 'Owner'), dataIndex: 'owner_person_id', render: (v) => db.personName(v) },
    { title: t('设备自报（仅供参考）', 'Self-reported (hint only)'), key: 'r', responsive: ['md'], render: (_, r) => `${r.reported_name}（${r.reported_os}）` },
    { title: t('申请时间', 'Requested'), dataIndex: 'requested_at', render: (v) => when(v) },
    { title: '', key: 'op', render: (_, r) => (
      <Space>
        <Button type="primary" size="small" icon={<CheckOutlined />} onClick={() => { db.approve(r.request_id); db.notify.success(t(`已批准 ${r.name}`, `Approved ${r.name}`)); }}>{t('批准', 'Approve')}</Button>
        <Popconfirm title={t('拒绝这台服务器？', 'Reject this server?')} okText={t('拒绝', 'Reject')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true }} onConfirm={() => { db.reject(r.request_id); db.notify.success(t('已拒绝', 'Rejected')); }}>
          <Button size="small" danger icon={<CloseOutlined />}>{t('拒绝', 'Reject')}</Button>
        </Popconfirm>
      </Space>) },
  ];
  const cols = [
    { title: t('名称', 'Name'), dataIndex: 'name', sorter: (a, b) => a.name.localeCompare(b.name), render: (v, d) => <b>{v}</b> },
    { title: t('系统', 'OS'), dataIndex: 'os', responsive: ['md'] },
    { title: t('负责人', 'Owner'), dataIndex: 'person_id', render: (v) => db.personName(v) },
    { title: t('状态', 'Status'), key: 's', render: (_, d) => (d.revoked ? <Tag color="error">{t('已吊销', 'Revoked')}</Tag> : <Tag color={STATUS[d.status][1]}>{STATUS[d.status][0]}</Tag>) },
    { title: t('最后上报', 'Last report'), dataIndex: 'last_report_at', sorter: (a, b) => Date.parse(a.last_report_at) - Date.parse(b.last_report_at), render: (v) => when(v, t('没有上报', 'Never')) },
    { title: '', key: 'op', render: (_, d) => !d.revoked && (
      <Space wrap>
        <Popconfirm icon={<SwapOutlined />} title={t('转交给', 'Transfer to')} description={<Select style={{ width: 160 }} value={owner[d.device_id] ?? d.person_id} onChange={(v) => setOwner({ ...owner, [d.device_id]: v })} options={ownerOpts} />}
          okText={t('转交', 'Transfer')} cancelText={t('取消', 'Cancel')}
          onConfirm={() => {
            const to = owner[d.device_id] ?? d.person_id;
            if (to === d.person_id && d.status === 'active') { db.notify.error(t('转交失败：已经是该负责人', 'Transfer failed: already the owner')); return; }
            db.transfer(d.device_id, to); db.notify.success(t('已转交', 'Transferred'));
          }}><Button size="small">{t('转交', 'Transfer')}</Button></Popconfirm>
        <Button size="small" icon={<SettingOutlined />} onClick={() => setDrawer([d])}>{t('设置', 'Settings')}</Button>
        <Button size="small" danger icon={<StopOutlined />} onClick={() => setRevoke(d)}>{t('吊销', 'Revoke')}</Button>
      </Space>) },
  ];

  return (
    <Page title={t('服务器', 'Servers')} desc={t('没有浏览器的机器（比如远程开发机）加入号池', 'Machines without a browser (e.g. remote dev boxes) join the pool')}>
      <Card title={t('添加服务器', 'Add a server')} style={{ marginBottom: 16 }}>
        <Steps size="small" responsive current={cmd ? 1 : 0} items={[{ title: t('生成命令', 'Generate command'), description: t('填名称、选负责人', 'Name and owner') }, { title: t('在服务器上粘贴', 'Paste on the server'), description: t('10 分钟内有效，只能用一次', 'Valid 10 min, one use') }, { title: t('回到这里批准', 'Approve here'), description: t('在下面「待批准」', 'In "Pending" below') }]} />
        <Form form={form} layout="inline" onFinish={gen} style={{ marginTop: 20, rowGap: 12 }} initialValues={{ owner: 'p1' }}>
          <Form.Item name="name" rules={[{ required: true, message: t('请填服务器名称', 'Enter a name') }, { pattern: /^[a-zA-Z0-9-_]{3,64}$/, message: t('只能用字母、数字、-、_（3 到 64 位）', 'Letters, digits, - and _ (3 to 64)') }]}>
            <Input placeholder={t('服务器名称，如 dev-server-03', 'Server name, e.g. dev-server-03')} style={{ width: 260 }} />
          </Form.Item>
          <Form.Item name="owner"><Select style={{ width: 160 }} options={ownerOpts} /></Form.Item>
          <Form.Item><Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={busy}>{t('生成命令', 'Generate')}</Button></Form.Item>
        </Form>
        {cmd && (
          <div style={{ marginTop: 16 }}>
            <Typography.Text type="secondary">{t('在服务器上运行：', 'Run on the server:')} </Typography.Text>
            <Statistic.Countdown value={cmd.deadline} format="mm:ss" valueStyle={{ fontSize: 14, display: 'inline' }} onFinish={() => setCmd(null)} />
            <Typography.Paragraph code copyable style={{ marginTop: 8, wordBreak: 'break-all' }}>{cmd.text}</Typography.Paragraph>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('用完后请清掉 shell 历史里的这一行。', 'Clear this line from your shell history afterwards.')}</Typography.Text>
          </div>)}
      </Card>
      <Card title={<Space>{t('待批准', 'Pending approval')}{db.pending.length > 0 && <Badge count={db.pending.length} color="#faad14" />}</Space>} style={{ marginBottom: 16 }}>
        <Table rowKey="request_id" size="middle" dataSource={db.pending} columns={pendingCols} pagination={false} scroll={{ x: 520 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('没有待批准的设备', 'Nothing pending')} /> }} />
      </Card>
      <Card title={t('服务器', 'Servers')}>
        <Table rowKey="device_id" size="middle" dataSource={servers} columns={cols} scroll={{ x: 640 }} pagination={{ pageSize: 6, hideOnSinglePage: true }}
          locale={{ emptyText: <Empty description={t('还没有服务器。在上面填名称、点「生成命令」。', 'No servers yet. Fill in a name and generate a command above.')} /> }} />
      </Card>
      <DeviceDrawer devices={drawer} onClose={() => setDrawer(null)} />
      <Modal open={!!revoke} title={t('吊销 ', 'Revoke ') + (revoke?.name || '') + '？'} okText={t('确认吊销', 'Revoke')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true }} onCancel={() => setRevoke(null)}
        onOk={() => { db.revokeDevices([revoke.device_id]); db.notify.success(t('已吊销', 'Revoked')); setRevoke(null); }}>
        <Alert type="error" showIcon message={t('租约立刻收回，令牌最晚 60 分钟后失效。', 'The lease ends now; the token expires within 60 minutes.')} />
      </Modal>
    </Page>
  );
}
