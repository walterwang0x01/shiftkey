import React, { useMemo, useState } from 'react';
import { Table, Tag, Button, Input, Space, Card, Modal, Alert, Typography, Empty, Dropdown, Segmented, Tooltip, Select, Radio, App as AntApp } from 'antd';
import { SearchOutlined, MoreOutlined, SettingOutlined, EditOutlined, StopOutlined, RollbackOutlined, DownloadOutlined, DeleteOutlined, PlayCircleOutlined, PushpinOutlined, LaptopOutlined } from '@ant-design/icons';
import { api, fetchAll } from '../api.js';
import { useLoad } from '../useLoad.js';
import { useMinWidth } from '../useMinWidth.js';
import { Page, Pending, SHOW_PENDING } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { SettingsTags, DeviceDrawer, usePoolAccounts } from '../components/DeviceSettings.jsx';
import { regionName, ago } from '../lib/format.js';
import { neverConnected, neverConnectedText, neverConnectedTip } from '../lib/lease.js';
import { pinText, DEFAULT_VIEW, filterDevices, canDelete, revokedText, replacedTip, installPausedText, joinedText, clientText, probeText, monthCreditText, personLabel } from '../lib/devices.js';
import { setFocus } from '../lib/focus.js';
import { whyText } from '../lib/deviceLogin.js';
import { DeviceLoginStart, DeviceLoginPanel, DeviceLoginTag } from '../components/DeviceLogin.jsx';

export default function People() {
  const { t, lang, mobile, isAdmin, go } = useApp();
  const wide = useMinWidth(1024);      // 1024 以下人员表是卡片（base.css 的 .tablet-card），不给横向滚动
  const { message } = AntApp.useApp();
  const list = useLoad(() => fetchAll('/api/v1/web/people', 100), []);
  const people = list.data || [];
  const accounts = usePoolAccounts();
  const [q, setQ] = useState('');
  const [view, setView] = useState(DEFAULT_VIEW);
  const [drawer, setDrawer] = useState(null);
  const [revokeDev, setRevokeDev] = useState(null);
  const [deleteDev, setDeleteDev] = useState(null);
  const [unpauseDev, setUnpauseDev] = useState(null);
  const [pinDev, setPinDev] = useState(null);
  const [pinAcct, setPinAcct] = useState(null);
  const [pinMode, setPinMode] = useState('prefer');
  const [revokeP, setRevokeP] = useState(null);
  const [renameDev, setRenameDev] = useState(null);
  const [newName, setNewName] = useState('');
  const [typed, setTyped] = useState('');
  const [loginDev, setLoginDev] = useState(null);
  const [loginId, setLoginId] = useState(null);

  // 一行一台设备；没有设备的人单独列在下面
  const all = useMemo(() => people.flatMap((p) => p.devices.map((d) => ({ ...d, person: p }))), [people]);
  const rows = useMemo(() => filterDevices(all, view, q), [all, q, view]);
  const noDevice = people.filter((p) => p.person_id !== 'server-pool' && p.devices.length === 0);

  // 吊销：服务端还会再查一遍（管理员、CSRF、不能吊销自己、至少保留 2 个管理员），错误原话弹出来
  const revoke = async (path, okText, close) => {
    try {
      const d = await api(path, { method: 'POST' });
      message.success(okText + (d && d.notice ? '。' + d.notice : ''));
      close(); setTyped(''); list.reload();
    } catch (e) { message.error(e.message); }
  };

  const columns = [
    { title: t('人员', 'Person'), key: 'p', sorter: (a, b) => a.person.name.localeCompare(b.person.name), render: (_, d) => (
      <Space direction="vertical" size={0}><b>{personLabel(d.person.name, lang)}</b><Tag bordered={false} color={d.person.status === 'active' ? 'success' : 'error'} style={{ width: 'fit-content' }}>{d.person.status === 'active' ? t('正常', 'Active') : t('已停用', 'Disabled')}</Tag></Space>) },
    { title: t('设备', 'Device'), dataIndex: 'name', sorter: (a, b) => a.name.localeCompare(b.name), render: (v, d) => (
      <span>{v} <Typography.Text type="secondary" style={{ fontSize: 12 }}>({d.os})</Typography.Text>{d.revoked && <Tag color="error" bordered={false} style={{ marginLeft: 6 }}>{t('已吊销', 'Revoked')}</Tag>}
        {neverConnected(d) && <Tooltip title={neverConnectedTip(lang)}><Tag color="warning" bordered={false} style={{ marginLeft: 6 }} data-testid={'people-never-' + d.device_id}>{neverConnectedText(lang)}</Tag></Tooltip>}
        {installPausedText(d, lang) && <Tooltip title={installPausedText(d, lang)}><Tag color="error" bordered={false} style={{ marginLeft: 6 }} data-testid={'people-paused-' + d.device_id}>{installPausedText(d, lang)}</Tag></Tooltip>}
        <DeviceLoginTag d={d} onOpen={setLoginId} />
        {pinText(d.pin, lang) && <Tag color="purple" bordered={false} style={{ marginLeft: 6 }} data-testid={'people-pin-' + d.device_id}>{pinText(d.pin, lang)}</Tag>}
        {d.replaced_revoked && <Tooltip title={replacedTip(d, lang)}><Tag color="processing" bordered={false} style={{ marginLeft: 6 }} data-testid={'people-replaced-' + d.device_id}>{t('替换了已吊销的旧设备', 'Replaced a revoked device')}</Tag></Tooltip>}</span>) },
    ...(view === 'revoked' ? [{ title: t('吊销时间和吊销人', 'Revoked at / by'), key: 'rv', sorter: (a, b) => Date.parse(a.revoked_at || 0) - Date.parse(b.revoked_at || 0), render: (_, d) => <span data-testid={'people-revoked-' + d.device_id}>{revokedText(d, lang)}</span> }] : []),
    { title: t('客户端版本', 'Client version'), key: 'cv', responsive: ['lg'], render: (_, d) => {
      const c = clientText(d, lang);
      if (!c.text) return null;
      return (<Tooltip title={c.tip}><span data-testid={'people-client-' + d.device_id}><Typography.Text type="secondary" style={{ fontSize: 12 }}>{c.text}</Typography.Text>
        {c.tag && <Tag color={c.tag === 'latest' ? 'success' : c.tag === 'restart' ? 'processing' : 'warning'} bordered={false} style={{ marginLeft: 6 }} data-testid={'people-client-' + c.tag + '-' + d.device_id}>{c.tag === 'latest' ? t('最新', 'Latest') : c.tag === 'restart' ? t('已更新，待重启', 'Updated, restart pending') : t('可升级', 'Upgradable')}</Tag>}</span></Tooltip>); } },
    { title: t('接入时间', 'Joined at'), dataIndex: 'joined_at', key: 'joined', sorter: (a, b) => Date.parse(a.joined_at || 0) - Date.parse(b.joined_at || 0), render: (v) => <span data-testid="people-joined">{joinedText(v)}</span> },
    { title: t('现在借的号（区域）', 'Borrowing (region)'), key: 'l', render: (_, d) => {
      if (d.revoked) return null;
      if (!d.lease) return <Typography.Text type="secondary">{t('没借号', 'No lease')}</Typography.Text>;
      return (<Tooltip title={t('点一下，去账号页看这个号', 'Click to see this account on the Accounts page')}>
        <Tag color="processing" bordered={false} style={{ cursor: 'pointer' }} role="link" tabIndex={0} data-testid={'people-lease-' + d.device_id}
          onClick={() => { setFocus(d.lease.alias); go('accounts'); }} onKeyDown={(e) => { if (e.key === 'Enter') { setFocus(d.lease.alias); go('accounts'); } }}>
          {d.lease.alias} · {regionName(d.lease.region, lang)}</Tag></Tooltip>); } },
    { title: t('最后续借', 'Last renewal'), dataIndex: 'last_renew_at', sorter: (a, b) => Date.parse(a.last_renew_at || 0) - Date.parse(b.last_renew_at || 0), render: (v, d) => <span data-testid={'people-renew-' + d.device_id}>{ago(v, lang, t('从没接上', 'Never'))}</span> },
    { title: t('最后上报', 'Last report'), dataIndex: 'last_report_at', sorter: (a, b) => Date.parse(a.last_report_at || 0) - Date.parse(b.last_report_at || 0), render: (v) => ago(v, lang, t('没有上报', 'Never')) },
    { title: t('用量读取', 'Usage read'), key: 'pr', render: (_, d) => {
      const x = probeText(d, lang);
      if (!x.text) return null;
      return <Typography.Text type={x.level === 'ok' ? 'secondary' : 'warning'} style={{ fontSize: 12 }} data-testid={'people-probe-' + d.device_id}>{x.text}</Typography.Text>; } },
    { title: t('自动切换', 'Auto-switch'), key: 's', responsive: ['lg'], render: (_, d) => (d.revoked ? null : <SettingsTags s={d.settings} own={d.settings.mode === 'own'} accounts={accounts} />) },
    { title: t('本月用量', 'Month usage'), key: 'u', responsive: ['md'], sorter: (a, b) => (a.month_credit ?? -1) - (b.month_credit ?? -1), render: (_, d) => monthCreditText(d) },
    ...(isAdmin ? [{ title: '', key: 'op', width: 64, render: (_, d) => (!d.revoked ? (
      <Dropdown trigger={['click']} menu={{ items: [
        { key: 'set', icon: <SettingOutlined />, label: t('设置', 'Settings') },
        { key: 'ren', icon: <EditOutlined />, label: t('改名', 'Rename') },
        { key: 'pin', icon: <PushpinOutlined />, label: t('指定账号', 'Pin account') },
        'device_login_ready' in d && { key: 'devlogin', icon: <LaptopOutlined />, disabled: !d.device_login_ready, label: d.device_login_ready ? t('在这台机器上登录', 'Sign in on this machine') : <Tooltip title={whyText(d.device_login_why, lang)}>{t('在这台机器上登录', 'Sign in on this machine')}</Tooltip> },
        d.install_paused && { key: 'unpause', icon: <PlayCircleOutlined />, label: t('解除暂停借号', 'Resume borrowing') },
        SHOW_PENDING && { key: 'rec', icon: <RollbackOutlined />, disabled: true, label: t('强制收回借的号（待后端）', 'Force reclaim lease (needs backend)') },
        { type: 'divider' },
        { key: 'rev', icon: <StopOutlined />, danger: true, label: t('吊销设备', 'Revoke device') },
        d.person.person_id !== 'server-pool' && d.person.status === 'active' && { key: 'revp', danger: true, icon: <StopOutlined />, label: t('吊销此人', 'Revoke person') },
      ].filter(Boolean), onClick: ({ key }) => {
        if (key === 'set') setDrawer(d);
        if (key === 'ren') { setRenameDev(d); setNewName(d.name); }
        if (key === 'unpause') setUnpauseDev(d);
        if (key === 'pin') { setPinDev(d); setPinAcct(d.pin ? d.pin.account_id : null); setPinMode(d.pin ? d.pin.mode : 'prefer'); }
        if (key === 'devlogin') setLoginDev(d);
        if (key === 'rev') setRevokeDev(d);
        if (key === 'revp') setRevokeP(d.person);
      } }}><Button type="text" icon={<MoreOutlined />} aria-label="more" data-testid={'people-menu-' + d.device_id} /></Dropdown>) : (canDelete(d, isAdmin) && (
      <Button type="text" danger icon={<DeleteOutlined />} onClick={() => setDeleteDev(d)} data-testid={'people-delete-' + d.device_id}>{t('删除记录', 'Delete record')}</Button>))) }] : []),
  ];

  return (
    <Page title={t('人员和设备', 'People & devices')} desc={t('谁有哪些设备，现在借着哪个号，本月用了多少', 'Who has which devices, what they borrow now, and monthly usage')}
      loading={list.loading && !list.data} error={list.error} onRetry={list.reload}
      extra={<Pending icon={<DownloadOutlined />} need={t('导出 CSV 的接口', 'a CSV export endpoint')}>{t('导出 CSV', 'Export CSV')}</Pending>}>
      <Card styles={{ body: { padding: mobile ? 12 : 16 } }}>
        <Space wrap style={{ marginBottom: 16 }}>
          <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索人员或设备', 'Search person or device')} style={{ width: 240 }} value={q} onChange={(e) => setQ(e.target.value)} data-testid="people-search" />
          <Segmented value={view} onChange={setView} options={[{ value: 'use', label: t('使用中', 'In use') }, { value: 'lease', label: t('在借号', 'Borrowing') }, { value: 'none', label: t('没借号', 'Idle') }, { value: 'revoked', label: t('已吊销', 'Revoked') }]} />
          <Pending need={t('批量吊销、收回、设置的接口', 'bulk revoke / reclaim / settings endpoints')}>{t('批量操作', 'Bulk actions')}</Pending>
        </Space>
        <Table className="tablet-card" rowKey="device_id" size="middle" dataSource={rows} columns={columns} scroll={wide ? { x: 760 } : undefined} data-testid="people-table"
          onRow={(d) => ({ 'data-testid': 'people-row-' + d.device_id, style: d.revoked ? { opacity: 0.55 } : undefined })}
          pagination={{ pageSize: 8, showSizeChanger: true, showTotal: (n) => t(`共 ${n} 台`, `${n} total`), size: mobile ? 'small' : 'default' }}
          summary={() => (noDevice.length > 0 ? (
            <Table.Summary><Table.Summary.Row data-testid="people-no-device"><Table.Summary.Cell index={0} colSpan={columns.length}>
              <Typography.Text type="secondary">{noDevice.map((p) => personLabel(p.name, lang)).join(lang === 'zh' ? '、' : ', ')}{t('：暂无设备', ': no device yet')}</Typography.Text>
            </Table.Summary.Cell></Table.Summary.Row></Table.Summary>) : null)}
          locale={{ emptyText: <Empty description={all.length === 0 ? t('还没有人带设备进来。成员到「接入」页复制一条命令；服务器用「服务器」页的一次性命令。', 'Nobody has joined yet. Members copy the command on the Connect page; servers use the one-time command on the Servers page.') : t('没有符合条件的设备', 'No matching devices')} /> }} />
      </Card>
      <DeviceLoginStart open={!!loginDev} device={loginDev} accounts={accounts} onClose={() => setLoginDev(null)} onStarted={setLoginId} />
      <DeviceLoginPanel loginId={loginId} onClose={() => { setLoginId(null); list.reload(); }} />
      <DeviceDrawer dev={drawer} onClose={() => setDrawer(null)} onSaved={list.reload} />
      <Modal open={!!renameDev} title={t('改设备名 ', 'Rename device ') + (renameDev ? renameDev.name : '')} onCancel={() => setRenameDev(null)} okText={t('保存', 'Save')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ disabled: !newName.trim() || newName.trim().length > 64, 'data-testid': 'people-rename-confirm' }}
        onOk={async () => {
          try {
            await api('/api/v1/admin/devices/' + encodeURIComponent(renameDev.device_id) + '/rename', { method: 'POST', body: { name: newName.trim() } });
            message.success(t('已改名', 'Renamed')); setRenameDev(null); list.reload();
          } catch (e) { message.error(e.message); }
        }}>
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message={t('手动改名后，设备名不再跟着主机名变。', 'After a manual rename the device name no longer follows the hostname.')} />
        <Input value={newName} maxLength={64} onChange={(e) => setNewName(e.target.value)} data-testid="people-rename-input" />
      </Modal>
      <Modal open={!!revokeDev} title={t('吊销设备 ', 'Revoke device ') + (revokeDev ? revokeDev.name : '')} onCancel={() => { setRevokeDev(null); setTyped(''); }} okText={t('确认吊销', 'Revoke')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ danger: true, disabled: !revokeDev || typed !== revokeDev.name, 'data-testid': 'people-revoke-confirm' }}
        onOk={() => revoke('/api/v1/admin/devices/' + encodeURIComponent(revokeDev.device_id) + '/revoke', t(`已吊销 ${revokeDev.name}`, `Revoked ${revokeDev.name}`), () => setRevokeDev(null))}>
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t('这台设备的租约立刻收回，号池不再给它发令牌；在线设备 1 分钟内收回；关机的设备最晚 1 小时。号不用重新登录。', 'The lease ends now and the pool issues no more tokens. Online devices are cut off within 1 minute; devices that are off, within 1 hour at most. Accounts need no re-login.')} />
        <Typography.Paragraph>{t('请输入设备名确认：', 'Type the device name to confirm: ')}<Typography.Text code>{revokeDev && revokeDev.name}</Typography.Text></Typography.Paragraph>
        <Input value={typed} onChange={(e) => setTyped(e.target.value)} data-testid="people-revoke-input" />
      </Modal>
      <Modal open={!!pinDev} title={t('指定账号 ', 'Pin account for ') + (pinDev ? pinDev.name : '')} onCancel={() => setPinDev(null)} okText={t('保存', 'Save')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ 'data-testid': 'people-pin-confirm' }}
        onOk={async () => {
          try {
            await api('/api/v1/admin/devices/' + encodeURIComponent(pinDev.device_id) + '/pin', { method: 'PUT', body: { account_id: pinAcct, mode: pinMode } });
            message.success(pinAcct ? t('已指定账号', 'Account pinned') : t('已取消指定', 'Pin removed')); setPinDev(null); list.reload();
          } catch (e) { message.error(e.message); }
        }}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <Select allowClear style={{ width: '100%' }} value={pinAcct} onChange={(v) => setPinAcct(v ?? null)} placeholder={t('不指定（照常从号池挑）', 'None (pick from the pool as usual)')} data-testid="people-pin-account"
            options={accounts.filter((a) => !a.removed).map((a) => ({ value: a.account_id, label: a.alias + (a.dedicated ? t('（专用）', ' (dedicated)') : '') }))} />
          <Radio.Group value={pinMode} onChange={(e) => setPinMode(e.target.value)} disabled={!pinAcct} data-testid="people-pin-mode">
            <Radio value="prefer">{t('优先：能借就借它，借不了照常挑别的号', 'Preferred: use it when it can lend, otherwise pick another account')}</Radio>
            <Radio value="only">{t('只借这个：它借不了就不借', 'Only this: borrow nothing when it cannot lend')}</Radio>
          </Radio.Group>
          <Alert type="info" showIcon message={t('停借线、每个号最多几台设备、需重新登录这些规则照旧。设备下一次续租时换到指定的号。', 'Stop lines, the per-account device limit and re-login still apply. The device moves to the pinned account at its next renewal.')} />
        </Space>
      </Modal>
      <Modal open={!!unpauseDev} title={t('解除暂停借号 ', 'Resume borrowing for ') + (unpauseDev ? unpauseDev.name : '')} onCancel={() => setUnpauseDev(null)} okText={t('解除暂停借号', 'Resume borrowing')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ 'data-testid': 'people-unpause-confirm' }}
        onOk={() => revoke('/api/v1/admin/devices/' + encodeURIComponent(unpauseDev.device_id) + '/unpause', t(`${unpauseDev.name} 已恢复借号`, `${unpauseDev.name} can borrow again`), () => setUnpauseDev(null))}>
        <Alert type="info" showIcon message={t('清零这台设备的装号失败次数，下一轮就能借号，装号失败告警一起关掉。如果再连续装号失败 2 次，还会自动暂停 1 小时。', 'Clears this device\'s install-failure count so it can borrow on its next round, and closes the install-failure alert. If it fails to install twice in a row again, it is paused for 1 hour again.')} />
      </Modal>
      <Modal open={!!deleteDev} title={t('删除记录 ', 'Delete record ') + (deleteDev ? deleteDev.name : '')} onCancel={() => setDeleteDev(null)} okText={t('确认删除', 'Delete')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ danger: true, 'data-testid': 'people-delete-confirm' }}
        onOk={() => revoke('/api/v1/admin/devices/' + encodeURIComponent(deleteDev.device_id) + '/delete', t(`已删除 ${deleteDev.name} 的记录`, `Deleted the record of ${deleteDev.name}`), () => setDeleteDev(null))}>
        <Alert type="warning" showIcon data-testid="people-delete-note" message={t('删除后列表里看不到这台设备，审计和用量记录保留', 'After deletion this device no longer shows in the list; audit and usage records are kept')} />
      </Modal>
      <Modal open={!!revokeP} title={t('吊销 ', 'Revoke ') + (revokeP ? revokeP.name : '')} onCancel={() => { setRevokeP(null); setTyped(''); }} okText={t('确认吊销', 'Revoke')} cancelText={t('取消', 'Cancel')}
        okButtonProps={{ danger: true, disabled: !revokeP || typed !== revokeP.name, 'data-testid': 'people-revoke-person-confirm' }}
        onOk={() => revoke('/api/v1/admin/people/' + encodeURIComponent(revokeP.person_id) + '/revoke', t(`已吊销 ${revokeP.name}`, `Revoked ${revokeP.name}`), () => setRevokeP(null))}>
        <Alert type="error" showIcon style={{ marginBottom: 12 }} message={t('他的全部设备和租约立刻失效，人标为停用。号池不再给他的设备发令牌，在线设备 1 分钟内收回；关机的设备最晚 1 小时；他用过的号不用重新登录。', 'All their devices and leases end now and the person is disabled. Online devices are cut off within 1 minute; devices that are off, within 1 hour at most. Accounts they used need no re-login.')} />
        <Typography.Paragraph>{t('请输入姓名确认：', 'Type the name to confirm: ')}<Typography.Text code>{revokeP && revokeP.name}</Typography.Text></Typography.Paragraph>
        <Input value={typed} onChange={(e) => setTyped(e.target.value)} data-testid="people-revoke-person-input" />
      </Modal>
    </Page>
  );
}
