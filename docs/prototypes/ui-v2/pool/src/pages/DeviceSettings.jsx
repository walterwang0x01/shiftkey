import React, { useState } from 'react';
import { Card, Row, Col, Button, Table, Tag, Space, Alert, Input, Typography, Empty, Modal } from 'antd';
import { SearchOutlined, SaveOutlined } from '@ant-design/icons';
import { Page } from '../ui.jsx';
import { SettingsFields, SettingsTags, DeviceDrawer } from '../devset.jsx';
import { useLang, useDB, useWhen } from '../store.jsx';

export default function DeviceSettings({ mobile }) {
  const { t } = useLang();
  const when = useWhen();
  const db = useDB();
  const [val, setVal] = useState(db.poolDefault);
  const [q, setQ] = useState('');
  const [sel, setSel] = useState([]);
  const [drawer, setDrawer] = useState(null);
  const live = db.devices.filter((d) => !d.revoked && d.name.toLowerCase().includes(q.toLowerCase()));
  const dirty = JSON.stringify(val) !== JSON.stringify(db.poolDefault);

  const save = () => {
    if (val.amount != null && val.amount < 1) { db.notify.error(t('保存失败：固定用量线要大于 0', 'Save failed: fixed line must be above 0')); return; }
    Modal.confirm({ title: t('保存池默认值？', 'Save pool default?'), content: t(`所有「跟随默认」的设备（${db.devices.filter((d) => d.mode === 'default' && !d.revoked).length} 台）下次续租生效。`, `${db.devices.filter((d) => d.mode === 'default' && !d.revoked).length} follow-default devices get it at next renewal.`), okText: t('保存', 'Save'), cancelText: t('取消', 'Cancel'),
      onOk: () => { db.saveDefault(val); db.notify.success(t('池默认值已保存', 'Pool default saved')); } });
  };
  const state = (d) => {
    if (!d.settings) return <Typography.Text type="secondary">{t('未下发', 'Not sent')}</Typography.Text>;
    const base = d.mode === 'default' ? t('跟随默认', 'Default') : t('单独设置', 'Custom');
    return d.pending ? <Tag color="warning" bordered={false}>{base} · {t('待设备拿到', 'waiting for device')}</Tag> : <Tag color="success" bordered={false}>{base} · {t('设备已拿到', 'applied')} {when(d.applied_at)}</Tag>;
  };
  const cols = [
    { title: t('设备', 'Device'), dataIndex: 'name', sorter: (a, b) => a.name.localeCompare(b.name), render: (v, d) => <span><b>{v}</b> <Typography.Text type="secondary" style={{ fontSize: 12 }}>({d.os})</Typography.Text></span> },
    { title: t('负责人', 'Owner'), dataIndex: 'person_id', responsive: ['md'], render: (v) => db.personName(v) },
    { title: t('下发的设置', 'Sent settings'), key: 's', render: (_, d) => <SettingsTags s={d.settings} own={d.mode === 'own'} /> },
    { title: t('下发状态', 'Delivery'), key: 'st', render: (_, d) => state(d) },
    { title: '', key: 'op', render: (_, d) => (
      <Space><Button size="small" onClick={() => setDrawer([d])}>{t('修改', 'Edit')}</Button>
        {d.mode === 'own' && <Button size="small" type="link" onClick={() => { db.saveDeviceSettings([d.device_id], 'default'); db.notify.success(t('已改回跟随默认', 'Back to default')); }}>{t('改回默认', 'Use default')}</Button>}</Space>) },
  ];

  return (
    <Page title={t('自动切换设置', 'Auto-switch settings')} desc={t('池默认值 + 每台设备单独设置。设备下次续租（约 10 分钟内）会拿到新设置', 'Pool default plus per-device overrides. Devices pick changes up within ~10 minutes')}>
      <Row gutter={[16, 16]}>
        <Col xs={24} lg={10}>
          <Card title={t('池默认值', 'Pool default')} extra={<Typography.Text type="secondary">{t('新设备和没单独设置的设备都用它', 'Used by new and non-custom devices')}</Typography.Text>}>
            <SettingsFields value={val} onChange={setVal} />
            <Button type="primary" icon={<SaveOutlined />} disabled={!dirty} onClick={save}>{t('保存池默认值', 'Save pool default')}</Button>
            {dirty && <Button type="link" onClick={() => setVal(db.poolDefault)}>{t('还原', 'Reset')}</Button>}
          </Card>
          <Alert style={{ marginTop: 16 }} type="info" showIcon message={t('「阈值 %」按已用占上限的百分比切换；「固定用量线」按已用点数切换，两者都开时先到哪个按哪个。', 'Threshold switches by % of limit; the fixed line by credits used. If both are set, whichever comes first wins.')} />
        </Col>
        <Col xs={24} lg={14}>
          <Card title={t('各设备', 'Devices')} styles={{ body: { padding: mobile ? 12 : 16 } }}>
            <Input allowClear prefix={<SearchOutlined />} placeholder={t('搜索设备', 'Search devices')} style={{ width: 220, marginBottom: 12 }} value={q} onChange={(e) => setQ(e.target.value)} />
            {sel.length > 0 && <Alert style={{ marginBottom: 12 }} type="info" message={<Space wrap>{t(`已选 ${sel.length} 台`, `${sel.length} selected`)}
              <Button size="small" onClick={() => setDrawer(db.devices.filter((d) => sel.includes(d.device_id)))}>{t('批量修改', 'Bulk edit')}</Button>
              <Button size="small" onClick={() => { db.saveDeviceSettings(sel, 'default'); db.notify.success(t('已改回跟随默认', 'Back to default')); setSel([]); }}>{t('改回跟随默认', 'Use default')}</Button></Space>} />}
            <Table rowKey="device_id" size="middle" dataSource={live} columns={cols} scroll={{ x: 640 }} rowSelection={{ selectedRowKeys: sel, onChange: setSel }}
              pagination={{ pageSize: 6, hideOnSinglePage: true }} locale={{ emptyText: <Empty description={t('还没有设备', 'No devices yet')} /> }} />
          </Card>
        </Col>
      </Row>
      <DeviceDrawer devices={drawer} onClose={() => setDrawer(null)} />
    </Page>
  );
}
