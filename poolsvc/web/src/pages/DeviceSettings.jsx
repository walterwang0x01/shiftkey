import React, { useEffect, useState } from 'react';
import { Card, Row, Col, Button, Table, Tag, Space, Alert, Input, Typography, Empty, Modal, Tooltip, App as AntApp } from 'antd';
import { SearchOutlined, SaveOutlined } from '@ant-design/icons';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page, Pending } from '../ui.jsx';
import { useApp } from '../ctx.jsx';
import { SettingsFields, SettingsTags, DeviceDrawer, usePoolAccounts } from '../components/DeviceSettings.jsx';
import { ago } from '../lib/format.js';
import { mismatchKeys, mismatchNames, confirmedAt } from '../lib/deviceSettings.js';

const YELLOW = { background: '#fffbe6' };

const pick = (s) => ({ auto_switch: !!s.auto_switch, threshold: s.threshold, amount: s.amount == null ? null : s.amount, manual_gate: !!s.manual_gate });

export default function DeviceSettings() {
  const { t, lang, mobile, isAdmin } = useApp();
  const { message, modal } = AntApp.useApp();
  const data = useLoad(() => api('/api/v1/admin/device-settings'), []);
  const d = data.data;
  const accounts = usePoolAccounts();
  const [val, setVal] = useState(null);
  const [q, setQ] = useState('');
  const [drawer, setDrawer] = useState(null);
  useEffect(() => { if (d) setVal(pick(d.pool_default)); }, [d]);
  const live = d ? d.items.filter((x) => !x.revoked && x.name.toLowerCase().includes(q.toLowerCase())) : [];
  const dirty = d && val && JSON.stringify(val) !== JSON.stringify(pick(d.pool_default));
  const followers = d ? d.items.filter((x) => !x.revoked && x.mode === 'default').length : 0;

  const save = () => modal.confirm({
    title: t('保存池默认值？', 'Save pool default?'),
    content: t(`所有「跟随默认」的设备（${followers} 台）下次续租生效。`, `${followers} follow-default device(s) get it at their next renewal.`),
    okText: t('保存', 'Save'), cancelText: t('取消', 'Cancel'),
    onOk: async () => {
      try { await api('/api/v1/admin/device-settings/default', { method: 'PUT', body: val }); message.success(t('池默认值已保存', 'Pool default saved')); data.reload(); } catch (e) { message.error(e.message); }
    } });
  const toDefault = async (x) => {
    try { await api('/api/v1/admin/devices/' + encodeURIComponent(x.device_id) + '/settings', { method: 'PUT', body: { mode: 'default' } }); message.success(t('已改回跟随默认', 'Back to default')); data.reload(); } catch (e) { message.error(e.message); }
  };
  const state = (x) => {
    if (!x.settings) return <Typography.Text type="secondary">{t('未下发', 'Not sent')}</Typography.Text>;
    const base = x.mode === 'default' ? t('跟随默认', 'Default') : t('单独设置', 'Custom');
    const tag = x.pending ? <Tag color="warning" bordered={false}>{base} · {t('待设备拿到', 'waiting for device')}</Tag> : <Tag color="success" bordered={false}>{base} · {t('设备已拿到', 'applied')} {ago(x.applied_at, lang, '')}</Tag>;
    const at = confirmedAt(x);
    const diff = mismatchKeys(x.settings, x.reported);
    return (
      <Space direction="vertical" size={2}>
        {tag}
        <Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid={'devset-confirmed-' + x.device_id}>
          {at ? t('设备上次确认：', 'Device last confirmed: ') + ago(at, lang, '') : t('设备还没确认过', 'Device has not confirmed yet')}
        </Typography.Text>
        {diff.length > 0 && <Tooltip title={t('下发的和设备自己报的不一样：', 'Sent and reported differ: ') + mismatchNames(diff, lang)}><Tag color="gold" bordered={false} data-testid={'devset-diff-' + x.device_id}>{t('和设备上报不一致', 'Differs from device')}</Tag></Tooltip>}
      </Space>);
  };
  const differs = (x) => mismatchKeys(x.settings, x.reported).length > 0;
  const cols = [
    { title: t('设备', 'Device'), dataIndex: 'name', width: 200, ellipsis: { showTitle: false }, sorter: (a, b) => a.name.localeCompare(b.name),
      render: (v, x) => <Tooltip title={v + ' (' + x.os + ')'}><span data-testid={'devset-name-' + x.device_id}><b>{v}</b> <Typography.Text type="secondary" style={{ fontSize: 12 }}>({x.os})</Typography.Text></span></Tooltip> },
    { title: t('负责人', 'Owner'), dataIndex: 'person_name', responsive: ['md'], width: 96, onCell: () => ({ style: { whiteSpace: 'nowrap', minWidth: 96 } }) },
    { title: t('下发的设置', 'Sent settings'), key: 's', onCell: (x) => ({ style: differs(x) ? YELLOW : {} }), render: (_, x) => <SettingsTags s={x.settings} own={x.mode === 'own'} accounts={accounts} showFixed /> },
    { title: t('设备自己报的', 'Reported by device'), key: 'r', responsive: ['xl'], onCell: (x) => ({ style: differs(x) ? YELLOW : {} }), render: (_, x) => (x.reported ? <SettingsTags s={x.reported} own accounts={accounts} showFixed /> : <Typography.Text type="secondary">{t('还没报过', 'Not yet')}</Typography.Text>) },
    { title: t('下发状态', 'Delivery'), key: 'st', render: (_, x) => state(x) },
    ...(isAdmin ? [{ title: '', key: 'op', render: (_, x) => (
      <Space><Button size="small" data-testid={'devset-edit-' + x.device_id} onClick={() => setDrawer({ device_id: x.device_id, name: x.name, os: x.os, settings: x.settings ? { mode: x.mode, ...x.settings, reported: x.reported } : null })}>{t('修改', 'Edit')}</Button>
        {x.mode === 'own' && <Button size="small" type="link" data-testid={'devset-reset-' + x.device_id} onClick={() => toDefault(x)}>{t('改回默认', 'Use default')}</Button>}</Space>) }] : []),
  ];

  return (
    <Page title={t('自动切换设置', 'Auto-switch settings')} desc={t('池默认值 + 每台设备单独设置。设备下次续租（约 10 分钟内）会拿到新设置', 'Pool default plus per-device overrides. Devices pick changes up within ~10 minutes')}
      loading={data.loading && !d} error={data.error} onRetry={data.reload}>
      {d && val && (
        <Row gutter={[16, 16]}>
          <Col xs={24} lg={10}>
            <Card title={t('池默认值', 'Pool default')} extra={<Typography.Text type="secondary">{t('新设备和没单独设置的设备都用它', 'Used by new and non-custom devices')}</Typography.Text>} data-testid="devset-default-card">
              {!d.pool_default_set && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={t('还没设过池默认值：现在设备用自己本机的设置，保存后才会下发。', 'No pool default yet: devices use their own settings until you save one.')} />}
              <SettingsFields value={val} onChange={setVal} disabled={!isAdmin} />
              {isAdmin && <Button type="primary" icon={<SaveOutlined />} disabled={!dirty && d.pool_default_set} onClick={save} data-testid="devset-default-save">{t('保存池默认值', 'Save pool default')}</Button>}
              {dirty && <Button type="link" onClick={() => setVal(pick(d.pool_default))}>{t('还原', 'Reset')}</Button>}
            </Card>
            <Alert style={{ marginTop: 16 }} type="info" showIcon message={t('「阈值 %」按已用占上限的百分比切换；「固定用量线」按已用点数切换，两者都开时先到哪个按哪个。「手动切换门禁」开着时，设备上手动切号要先确认。', 'Threshold switches by % of limit; the fixed line by credits used. If both are set, whichever comes first wins. With the manual gate on, switching by hand on a device needs confirmation.')} />
          </Col>
          <Col xs={24} lg={14}>
            <Card title={t('各设备', 'Devices')} styles={{ body: { padding: mobile ? 12 : 16 } }}>
              <Space wrap style={{ marginBottom: 12 }}>
                <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索设备', 'Search devices')} style={{ width: 220 }} value={q} onChange={(e) => setQ(e.target.value)} />
                <Pending need={t('批量改设备设置、批量改回跟随默认的接口', 'bulk device-settings endpoints')}>{t('批量修改', 'Bulk edit')}</Pending>
              </Space>
              <Table rowKey="device_id" size="middle" dataSource={live} columns={cols} scroll={{ x: 640 }} pagination={{ pageSize: 6, hideOnSinglePage: true }} data-testid="devset-table"
                onRow={(x) => ({ 'data-testid': 'devset-row-' + x.device_id })}
                locale={{ emptyText: <Empty description={t('还没有设备。先到「服务器」页添加服务器，或让成员运行 sk pool join。', 'No devices yet. Add a server, or ask members to run sk pool join.')} /> }} />
            </Card>
          </Col>
        </Row>)}
      <DeviceDrawer dev={drawer} onClose={() => setDrawer(null)} onSaved={data.reload} />
    </Page>
  );
}
