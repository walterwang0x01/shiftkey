import React, { useMemo, useState } from 'react';
import { Table, Tag, Button, Input, Select, Space, Card, Modal, Alert, Typography, Empty, Dropdown, Popconfirm, Segmented } from 'antd';
import { SearchOutlined, DownloadOutlined, MoreOutlined, SettingOutlined, StopOutlined, RollbackOutlined } from '@ant-design/icons';
import { Page } from '../ui.jsx';
import { SettingsTags, DeviceDrawer } from '../devset.jsx';
import { useLang, useDB, useWhen, fmt, regionName, downloadCsv } from '../store.jsx';

export default function People({ go, mobile }) {
  const { t, lang } = useLang();
  const when = useWhen();
  const db = useDB();
  const [q, setQ] = useState('');
  const [view, setView] = useState('all');
  const [sel, setSel] = useState([]);
  const [drawer, setDrawer] = useState(null);
  const [revokeDev, setRevokeDev] = useState(null);
  const [revokeP, setRevokeP] = useState(null);
  const [typed, setTyped] = useState('');

  const rows = useMemo(() => db.devices
    .filter((d) => {
      const p = db.people.find((x) => x.person_id === d.person_id);
      const hit = (d.name + p?.name).toLowerCase().includes(q.trim().toLowerCase());
      const v = view === 'all' || (view === 'lease' && d.lease && !d.revoked) || (view === 'none' && !d.lease && !d.revoked) || (view === 'revoked' && d.revoked);
      return hit && v;
    }).sort((a, b) => a.person_id.localeCompare(b.person_id)), [db.devices, db.people, q, view]);
  const peopleNoDev = db.people.filter((p) => p.person_id !== 'server-pool' && !db.devices.some((d) => d.person_id === p.person_id));

  const personOf = (id) => db.people.find((p) => p.person_id === id);
  const reclaim = (d) => { db.reclaim([d.device_id]); db.notify.success(t(`已收回 ${d.name} 借的号`, `Reclaimed from ${d.name}`)); };

  const columns = [
    { title: t('人员', 'Person'), key: 'p', sorter: (a, b) => personOf(a.person_id).name.localeCompare(personOf(b.person_id).name), render: (_, d) => {
      const p = personOf(d.person_id); return <Space direction="vertical" size={0}><b>{p.name}</b><Tag bordered={false} color={p.status === 'active' ? 'success' : 'error'} style={{ width: 'fit-content' }}>{p.status === 'active' ? t('正常', 'Active') : t('已停用', 'Revoked')}</Tag></Space>; } },
    { title: t('设备', 'Device'), dataIndex: 'name', sorter: (a, b) => a.name.localeCompare(b.name), render: (v, d) => <span>{v} <Typography.Text type="secondary" style={{ fontSize: 12 }}>({d.os})</Typography.Text>{d.revoked && <Tag color="error" bordered={false} style={{ marginLeft: 6 }}>{t('已吊销', 'Revoked')}</Tag>}</span> },
    { title: t('现在借的号（区域）', 'Borrowing (region)'), key: 'l', render: (_, d) => {
      if (d.revoked) return null;
      if (!d.lease) return <Typography.Text type="secondary">{t('没借号', 'No lease')}</Typography.Text>;
      return <Tag color="processing" bordered={false}>{db.acc(d.lease.account_id)?.alias} · {regionName(d.lease.region, lang)}</Tag>; } },
    { title: t('最后上报', 'Last report'), dataIndex: 'last_report_at', sorter: (a, b) => Date.parse(a.last_report_at || 0) - Date.parse(b.last_report_at || 0), render: (v) => when(v, t('没有上报', 'Never')) },
    { title: t('自动切换', 'Auto-switch'), key: 's', responsive: ['lg'], render: (_, d) => (d.revoked ? null : <SettingsTags s={d.settings} own={d.mode === 'own'} />) },
    { title: t('本月用量', 'Month usage'), key: 'u', responsive: ['md'], sorter: (a, b) => personOf(a.person_id).month_usage - personOf(b.person_id).month_usage, render: (_, d) => fmt(personOf(d.person_id).month_usage) },
    { title: '', key: 'op', width: 64, render: (_, d) => !d.revoked && (
      <Dropdown trigger={['click']} menu={{ items: [
        { key: 'set', icon: <SettingOutlined />, label: t('设置', 'Settings') },
        d.lease && { key: 'rec', icon: <RollbackOutlined />, label: t('强制收回借的号', 'Force reclaim lease') },
        { type: 'divider' },
        { key: 'rev', icon: <StopOutlined />, danger: true, label: t('吊销设备', 'Revoke device') },
        d.person_id !== 'server-pool' && personOf(d.person_id).status === 'active' && { key: 'revp', danger: true, icon: <StopOutlined />, label: t('吊销此人', 'Revoke person') },
      ].filter(Boolean), onClick: ({ key }) => {
        if (key === 'set') setDrawer([d]);
        if (key === 'rec') Modal.confirm({ title: t(`强制收回 ${d.name} 借的号？`, `Force-reclaim ${d.name}'s account?`), content: t('这台设备下次续租时会换号，不影响其他设备。', 'It switches account at its next renewal; other devices are not affected.'), okText: t('收回', 'Reclaim'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true }, onOk: () => reclaim(d) });
        if (key === 'rev') setRevokeDev(d);
        if (key === 'revp') setRevokeP(personOf(d.person_id));
      } }}><Button type="text" icon={<MoreOutlined />} aria-label="more" /></Dropdown>) },
  ];

  const picked = db.devices.filter((d) => sel.includes(d.device_id));
  const exportCsv = () => { downloadCsv('devices.csv', ['person', 'device', 'os', 'account', 'region', 'last_report'], rows.map((d) => [personOf(d.person_id).name, d.name, d.os, d.lease ? db.acc(d.lease.account_id)?.alias : '', d.lease?.region || '', d.last_report_at || ''])); db.notify.success(t('已导出', 'Exported')); };

  return (
    <Page title={t('人员和设备', 'People & devices')} desc={t('谁有哪些设备，现在借着哪个号，本月用了多少', 'Who has which devices, what they borrow now, and monthly usage')}
      extra={<Button icon={<DownloadOutlined />} onClick={exportCsv}>{t('导出 CSV', 'Export CSV')}</Button>}>
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索人员或设备', 'Search person or device')} style={{ width: 240 }} value={q} onChange={(e) => setQ(e.target.value)} />
          <Segmented value={view} onChange={setView} options={[{ value: 'all', label: t('全部', 'All') }, { value: 'lease', label: t('在借号', 'Borrowing') }, { value: 'none', label: t('没借号', 'Idle') }, { value: 'revoked', label: t('已吊销', 'Revoked') }]} />
        </Space>
        {sel.length > 0 && <Alert style={{ marginBottom: 12 }} type="info" message={
          <Space wrap><span>{t(`已选 ${sel.length} 台`, `${sel.length} selected`)}</span>
            <Button size="small" onClick={() => setDrawer(picked.filter((d) => !d.revoked))}>{t('批量设置', 'Bulk settings')}</Button>
            <Button size="small" onClick={() => Modal.confirm({ title: t('收回所选设备借的号？', 'Reclaim leases of selected devices?'), okText: t('收回', 'Reclaim'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true }, onOk: () => { db.reclaim(sel); db.notify.success(t('已收回', 'Reclaimed')); setSel([]); } })}>{t('收回借的号', 'Reclaim leases')}</Button>
            <Button size="small" danger onClick={() => Modal.confirm({ title: t(`吊销所选 ${sel.length} 台设备？`, `Revoke ${sel.length} devices?`), content: t('租约立刻收回，令牌最晚 60 分钟后失效。', 'Leases end now; tokens expire within 60 minutes.'), okText: t('确认吊销', 'Revoke'), cancelText: t('取消', 'Cancel'), okButtonProps: { danger: true }, onOk: () => { db.revokeDevices(sel); db.notify.success(t('已吊销', 'Revoked')); setSel([]); } })}>{t('吊销', 'Revoke')}</Button>
            <Button size="small" type="link" onClick={() => setSel([])}>{t('取消选择', 'Clear')}</Button></Space>} />}
        <Table rowKey="device_id" size="middle" dataSource={rows} columns={columns} scroll={{ x: 760 }}
          rowSelection={{ selectedRowKeys: sel, onChange: setSel, getCheckboxProps: (d) => ({ disabled: d.revoked }) }}
          rowClassName={(d) => (d.revoked ? 'row-dim' : '')}
          pagination={{ pageSize: 8, showSizeChanger: true, showTotal: (n) => t(`共 ${n} 台`, `${n} total`), size: mobile ? 'small' : 'default' }}
          locale={{ emptyText: <Empty description={t('没有符合条件的设备', 'No matching devices')} /> }} />
        {peopleNoDev.length > 0 && <Alert style={{ marginTop: 12 }} type="info" showIcon message={t(`${peopleNoDev.map((p) => p.name).join('、')} 还没有设备。让 TA 在自己电脑上运行 sk pool join。`, `${peopleNoDev.map((p) => p.name).join(', ')} have no device yet. Ask them to run sk pool join.`)} />}
      </Card>
      <DeviceDrawer devices={drawer} onClose={() => setDrawer(null)} />
      <Modal open={!!revokeDev} title={t('吊销设备 ', 'Revoke device ') + (revokeDev?.name || '')} onCancel={() => { setRevokeDev(null); setTyped(''); }} okText={t('确认吊销', 'Revoke')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true, disabled: typed !== revokeDev?.name }}
        onOk={() => { db.revokeDevices([revokeDev.device_id]); db.notify.success(t(`已吊销 ${revokeDev.name}`, `Revoked ${revokeDev.name}`)); setRevokeDev(null); setTyped(''); }}>
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t('这台设备的租约立刻收回，号池不再给它发令牌；设备手里的令牌最晚 60 分钟后失效。号不用重新登录。', 'The lease ends now and the pool issues no more tokens; the token on the device expires within 60 minutes. Accounts need no re-login.')} />
        <Typography.Paragraph>{t('请输入设备名确认：', 'Type the device name to confirm: ')}<Typography.Text code>{revokeDev?.name}</Typography.Text></Typography.Paragraph>
        <Input value={typed} onChange={(e) => setTyped(e.target.value)} />
      </Modal>
      <Modal open={!!revokeP} title={t('吊销 ', 'Revoke ') + (revokeP?.name || '')} onCancel={() => { setRevokeP(null); setTyped(''); }} okText={t('确认吊销', 'Revoke')} cancelText={t('取消', 'Cancel')} okButtonProps={{ danger: true, disabled: typed !== revokeP?.name }}
        onOk={() => { db.revokePerson(revokeP.person_id); db.notify.success(t(`已吊销 ${revokeP.name}`, `Revoked ${revokeP.name}`)); setRevokeP(null); setTyped(''); }}>
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t('他的全部设备和租约立刻失效，人标为停用。他用过的号不用重新登录。', 'All their devices and leases end now and the person is disabled. Accounts they used need no re-login.')} />
        <Typography.Paragraph>{t('请输入姓名确认：', 'Type the name to confirm: ')}<Typography.Text code>{revokeP?.name}</Typography.Text></Typography.Paragraph>
        <Input value={typed} onChange={(e) => setTyped(e.target.value)} />
      </Modal>
      <style>{'.row-dim td{opacity:.55}'}</style>
    </Page>
  );
}

