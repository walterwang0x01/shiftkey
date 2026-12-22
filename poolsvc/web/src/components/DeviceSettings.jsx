import React, { useEffect, useState } from 'react';
import { Form, Switch, Slider, InputNumber, Tag, Drawer, Select, Button, Space, Alert, Tooltip, Typography, App as AntApp } from 'antd';
import { api, fetchAll } from '../api.js';
import { useLoad } from '../useLoad.js';
import { useApp } from '../ctx.jsx';
import { fmt } from '../lib/format.js';
import { fixedLineWarning } from '../lib/fixedLine.js';

// 池里的号（含各区域上限），固定线提示用。读不到就当没有，不挡页面
export const usePoolAccounts = () => {
  const r = useLoad(() => fetchAll('/api/v1/web/accounts').catch(() => []), []);
  return r.data || [];
};

// 设置摘要：和单机版 sk settings 的四项一一对应。own=false 标「跟随默认」
export function SettingsTags({ s, own = true, accounts, showFixed = false }) {
  const { t, lang } = useApp();
  const warn = s && s.amount ? fixedLineWarning(s.amount, accounts, lang) : null;
  if (!s) return <Typography.Text type="secondary">{t('设备用自己的', 'Device uses its own')}</Typography.Text>;
  return (
    <Space size={[4, 4]} wrap>
      <Tag color={s.auto_switch ? 'success' : 'default'} bordered={false}>{t('自动切换', 'Auto')}{s.auto_switch ? t('开', ' on') : t('关', ' off')}</Tag>
      <Tag bordered={false}>{t('阈值', 'Threshold')} {s.threshold}%</Tag>
      {s.amount ? (warn
        ? <Tooltip title={warn.text}><Tag color="orange" bordered={false} data-testid="fixed-line-warn-tag">{t('固定线', 'Fixed')} {fmt(s.amount)}</Tag></Tooltip>
        : <Tag bordered={false}>{t('固定线', 'Fixed')} {fmt(s.amount)}</Tag>)
        : (showFixed ? <Tag bordered={false} data-testid="fixed-line-none">{t('固定线 无', 'Fixed: none')}</Tag> : null)}
      {s.manual_gate ? <Tag color="warning" bordered={false}>{t('手动切换要确认', 'Manual gate')}</Tag> : null}
      {!own && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('（跟随默认）', '(default)')}</Typography.Text>}
    </Space>
  );
}

// 四项表单（受控）。value = {auto_switch, threshold, amount, manual_gate}
export function SettingsFields({ value, onChange, disabled }) {
  const { t, lang } = useApp();
  const accounts = usePoolAccounts();
  const warn = fixedLineWarning(value.amount, accounts, lang);
  const set = (k, v) => onChange({ ...value, [k]: v });
  return (
    <Form layout="vertical" disabled={disabled}>
      <Form.Item label={t('自动切换', 'Auto-switch')} extra={t('开：到线自动换号。关：到 100% 也不会自己换', 'On: switch account at the limit. Off: never switches by itself')}>
        <Switch checked={!!value.auto_switch} onChange={(v) => set('auto_switch', v)} data-testid="dev-settings-auto" />
      </Form.Item>
      <Form.Item label={t('阈值（已用百分比，10 到 99）', 'Threshold (% used, 10 to 99)')}>
        <Slider min={10} max={99} value={value.threshold} onChange={(v) => set('threshold', v)} marks={{ 10: '10', 50: '50', 90: '90', 99: '99' }} />
      </Form.Item>
      <Form.Item label={t('固定用量线（已用点数，1 到 1,000,000；留空 = 不用）', 'Fixed usage line (credits 1 to 1,000,000, empty = off)')} extra={t('例如 9000：已用到 9000 就切，不看百分比', 'e.g. 9000: switch at 9,000 used regardless of %')}>
        <InputNumber min={1} max={1000000} style={{ width: 200 }} value={value.amount} onChange={(v) => set('amount', v)} placeholder="9000" data-testid="dev-settings-amount" />
        {warn && <Alert type="warning" showIcon style={{ marginTop: 8 }} message={warn.text} data-testid="fixed-line-warn" />}
      </Form.Item>
      <Form.Item label={t('手动切换门禁', 'Manual-switch gate')} extra={t('开：在设备上手动切号要先确认', 'On: switching by hand on the device needs confirmation')}>
        <Switch checked={!!value.manual_gate} onChange={(v) => set('manual_gate', v)} data-testid="dev-settings-gate" />
      </Form.Item>
    </Form>
  );
}

const pick = (s) => ({ auto_switch: !!s.auto_switch, threshold: s.threshold, amount: s.amount == null ? null : s.amount, manual_gate: !!s.manual_gate });

// 抽屉：改一台设备。dev = {device_id, name, os, settings: {mode, auto_switch, threshold, amount, manual_gate, reported}}
export function DeviceDrawer({ dev, onClose, onSaved }) {
  const { t, isAdmin } = useApp();
  const { message } = AntApp.useApp();
  const [mode, setMode] = useState('default');
  const [val, setVal] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (dev) { setMode(dev.settings && dev.settings.mode === 'own' ? 'own' : 'default'); setVal(dev.settings ? pick(dev.settings) : { auto_switch: true, threshold: 90, amount: null, manual_gate: false }); }
  }, [dev]);
  const save = async () => {
    setBusy(true);
    try {
      const body = mode === 'own' ? { mode: 'own', ...val } : { mode: 'default' };
      await api('/api/v1/admin/devices/' + encodeURIComponent(dev.device_id) + '/settings', { method: 'PUT', body });
      message.success(t('已保存，设备下次续租（约 10 分钟内）拿到', 'Saved. The device gets it at its next renewal (~10 min)'));
      onClose();
      if (onSaved) onSaved();
    } catch (e) { message.error(e.message); } finally { setBusy(false); }
  };
  const reported = dev && dev.settings && dev.settings.reported;
  return (
    <Drawer open={!!dev} onClose={onClose} width={420} destroyOnClose data-testid="drawer"
      title={dev ? t('设备设置 · ', 'Device settings · ') + dev.name : ''}
      extra={isAdmin && <Space><Button onClick={onClose} data-testid="dev-settings-cancel">{t('取消', 'Cancel')}</Button><Button type="primary" loading={busy} onClick={save} data-testid="dev-settings-save">{t('保存', 'Save')}</Button></Space>}>
      {dev && val && (<>
        <Alert type="info" showIcon style={{ marginBottom: 16 }} message={t('保存后，设备下次续租（约 10 分钟内）会拿到新设置。会写一条审计记录：谁、哪台设备、改前改后。', 'Devices pick this up at their next renewal (~10 min). An audit entry records who changed what.')} />
        {!isAdmin && <Alert type="warning" showIcon style={{ marginBottom: 16 }} message={t('只有管理员能改设置。', 'Only admins can change settings.')} />}
        <Form layout="vertical" disabled={!isAdmin}>
          <Form.Item label={t('用哪份设置', 'Which settings')}>
            <Select value={mode} onChange={setMode} data-testid="dev-settings-mode" options={[{ value: 'default', label: t('跟随池默认值', 'Follow pool default') }, { value: 'own', label: t('这台设备单独设置', 'Custom for this device') }]} />
          </Form.Item>
        </Form>
        <SettingsFields value={val} onChange={setVal} disabled={mode !== 'own' || !isAdmin} />
        {reported && <Typography.Paragraph type="secondary">{t('设备自己报的现在是：', 'The device itself reports: ')}<SettingsTags s={reported} own /></Typography.Paragraph>}
      </>)}
    </Drawer>
  );
}
