import React, { useEffect, useState } from 'react';
import { Form, Switch, Slider, InputNumber, Tag, Drawer, Select, Button, Space, Alert, Typography } from 'antd';
import { useLang, useDB, fmt } from './store.jsx';

// 设置摘要：和单机版 sk settings 的四项一一对应
export function SettingsTags({ s, own = true }) {
  const { t } = useLang();
  if (!s) return <Typography.Text type="secondary">{t('设备用自己的', 'Device uses its own')}</Typography.Text>;
  return (
    <Space size={[4, 4]} wrap>
      <Tag color={s.auto_switch ? 'success' : 'default'} bordered={false}>{t('自动切换', 'Auto')}{s.auto_switch ? t('开', ' on') : t('关', ' off')}</Tag>
      <Tag bordered={false}>{t('阈值', 'Threshold')} {s.threshold}%</Tag>
      {s.amount ? <Tag bordered={false}>{t('固定线', 'Fixed')} {fmt(s.amount)}</Tag> : null}
      {s.manual_gate ? <Tag color="warning" bordered={false}>{t('手动切换要确认', 'Manual gate')}</Tag> : null}
      {!own && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('（跟随默认）', '(default)')}</Typography.Text>}
    </Space>
  );
}

// 四项表单（受控）。value = {auto_switch, threshold, amount, manual_gate}
export function SettingsFields({ value, onChange, disabled }) {
  const { t } = useLang();
  const set = (k, v) => onChange({ ...value, [k]: v });
  return (
    <Form layout="vertical" disabled={disabled}>
      <Form.Item label={t('自动切换', 'Auto-switch')} extra={t('开：到线自动换号。关：到 100% 也不会自己换', 'On: switch account at the limit. Off: never switches by itself')}>
        <Switch checked={value.auto_switch} onChange={(v) => set('auto_switch', v)} />
      </Form.Item>
      <Form.Item label={t('阈值（已用百分比，10 到 99）', 'Threshold (% used, 10 to 99)')}>
        <Slider min={10} max={99} value={value.threshold} onChange={(v) => set('threshold', v)} marks={{ 10: '10', 50: '50', 90: '90', 99: '99' }} />
      </Form.Item>
      <Form.Item label={t('固定用量线（已用点数，留空 = 不用）', 'Fixed usage line (credits, empty = off)')} extra={t('例如 9000：已用到 9000 就切，不看百分比', 'e.g. 9000: switch at 9,000 used regardless of %')}>
        <InputNumber min={1} max={1000000} style={{ width: 200 }} value={value.amount} onChange={(v) => set('amount', v)} placeholder="9000" />
      </Form.Item>
      <Form.Item label={t('手动切换门禁', 'Manual-switch gate')} extra={t('开：在设备上手动切号要先确认', 'On: switching by hand on the device needs confirmation')}>
        <Switch checked={value.manual_gate} onChange={(v) => set('manual_gate', v)} />
      </Form.Item>
    </Form>
  );
}

// 抽屉：改一台或多台设备
export function DeviceDrawer({ devices, onClose }) {
  const { t } = useLang();
  const db = useDB();
  const open = devices && devices.length > 0;
  const first = open ? devices[0] : null;
  const [mode, setMode] = useState('default');
  const [val, setVal] = useState(db.poolDefault);
  useEffect(() => {
    if (open) { setMode(first.mode === 'own' ? 'own' : 'default'); setVal(first.settings ? { ...first.settings } : { ...db.poolDefault }); }
  }, [open, first?.device_id]);
  const save = () => {
    if (mode === 'own' && !val.auto_switch && val.manual_gate) { db.notify.error(t('保存失败：自动切换关着时不能开手动门禁（演示规则）', 'Save failed: manual gate needs auto-switch on (demo rule)')); return; }
    db.saveDeviceSettings(devices.map((d) => d.device_id), mode, val);
    db.notify.success(t(`已保存，${devices.length} 台设备下次续租（约 10 分钟内）拿到`, `Saved. ${devices.length} device(s) will get it at next renewal (~10 min)`));
    onClose();
  };
  return (
    <Drawer open={open} onClose={onClose} width={420} title={open ? (devices.length > 1 ? t(`批量设置 · ${devices.length} 台设备`, `Bulk settings · ${devices.length} devices`) : t('设备设置 · ', 'Device settings · ') + first.name) : ''}
      extra={<Space><Button onClick={onClose}>{t('取消', 'Cancel')}</Button><Button type="primary" onClick={save}>{t('保存', 'Save')}</Button></Space>}>
      <Alert type="info" showIcon style={{ marginBottom: 16 }} message={t('保存后，设备下次续租（约 10 分钟内）会拿到新设置。会写一条审计记录。', 'Devices pick this up at their next renewal (~10 min). An audit entry is written.')} />
      <Form layout="vertical">
        <Form.Item label={t('用哪份设置', 'Which settings')}>
          <Select value={mode} onChange={setMode} options={[{ value: 'default', label: t('跟随池默认值', 'Follow pool default') }, { value: 'own', label: t('这台设备单独设置', 'Custom for this device') }]} />
        </Form.Item>
      </Form>
      <SettingsFields value={mode === 'own' ? val : db.poolDefault} onChange={setVal} disabled={mode !== 'own'} />
    </Drawer>
  );
}
