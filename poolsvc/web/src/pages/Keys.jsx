import React, { useEffect, useState } from 'react';
import {
  Alert, App as AntApp, Button, Card, Checkbox, Input, InputNumber, Modal, Popconfirm, Space, Switch, Table, Tag, Typography,
} from 'antd';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page } from '../ui.jsx';
import { useApp } from '../ctx.jsx';

const STATUS_TAG = {
  available: ['success', '可借', 'Available'],
  paused: ['default', '已暂停', 'Paused'],
  exhausted: ['warning', '到停借线', 'Exhausted'],
  revoked: ['error', '已撤销', 'Revoked'],
};

export default function Keys() {
  const { t, isAdmin } = useApp();
  const { message } = AntApp.useApp();
  const en = useLoad(() => api('/api/v1/admin/keys/enabled'), []);
  const enabled = !!(en.data && en.data.enabled);
  const list = useLoad(() => (enabled ? api('/api/v1/admin/keys') : Promise.resolve({ items: [] })), [enabled]);
  const devs = useLoad(() => (enabled ? api('/api/v1/admin/key-devices') : Promise.resolve({ items: [] })), [enabled]);
  const settings = useLoad(() => (enabled ? api('/api/v1/admin/keys/settings') : Promise.resolve({ items: null })), [enabled]);

  const [addOpen, setAddOpen] = useState(false);
  const [form, setForm] = useState({ alias: '', apiKey: '', limit: 1000, resetDay: '', confirmOff: false, models: '' });
  const [devOpen, setDevOpen] = useState(false);
  const [devForm, setDevForm] = useState({ name: '', maxLeases: 1 });
  const [shownOnce, setShownOnce] = useState(null);
  const [calRow, setCalRow] = useState(null);
  const [calForm, setCalForm] = useState({ used: 0, limit: 0, resetDay: '' });
  const [modRow, setModRow] = useState(null);
  const [modText, setModText] = useState('');
  const [cfgForm, setCfgForm] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (settings.data && settings.data.items) setCfgForm({ ...settings.data.items });
  }, [settings.data]);

  const run = async (fn, okText) => {
    setBusy(true);
    try {
      await fn();
      if (okText) message.success(okText);
      en.reload(); list.reload(); devs.reload(); settings.reload();
    } catch (e) {
      message.error(e.message);
    } finally {
      setBusy(false);
    }
  };

  const submitAdd = () => run(async () => {
    if (!form.confirmOff) throw new Error(t('请勾选确认已在 Kiro 侧关闭超额', 'Confirm overage is off in Kiro first'));
    await api('/api/v1/admin/keys', {
      method: 'POST',
      body: {
        alias: form.alias, api_key: form.apiKey, quota_limit: form.limit, reset_day: form.resetDay,
        confirm_overage_off: form.confirmOff,
        models: form.models ? form.models.split(',').map((s) => s.trim()).filter(Boolean) : undefined,
      },
    });
    setAddOpen(false);
    setForm({ alias: '', apiKey: '', limit: 1000, resetDay: '', confirmOff: false, models: '' });
  }, t('已添加 Key', 'Key added'));

  const submitDev = () => run(async () => {
    const res = await api('/api/v1/admin/key-devices', {
      method: 'POST', body: { name: devForm.name, max_leases: devForm.maxLeases },
    });
    setDevOpen(false);
    setShownOnce(res);
  }, t('已创建设备令牌', 'Device token created'));

  const actionBtn = (label, path, danger) => (
    <Popconfirm key={label} title={label} onConfirm={() => run(() => api(path, { method: 'POST', body: {} }))}>
      <Button size="small" danger={danger} disabled={!isAdmin || busy}>{label}</Button>
    </Popconfirm>
  );

  const columns = [
    { title: t('别名', 'Alias'), dataIndex: 'alias', width: 150 },
    { title: t('指纹', 'Fingerprint'), dataIndex: 'key_fp', width: 140, render: (v) => <Typography.Text code>{v}</Typography.Text> },
    { title: t('状态', 'Status'), dataIndex: 'status', width: 110, render: (v, r) => {
      const meta = STATUS_TAG[v] || ['default', v, v];
      const tag = <Tag color={meta[0]}>{t(meta[1], meta[2])}</Tag>;
      return (r.cooldown_until || 0) * 1000 > Date.now() ? <Space size={4}>{tag}<Tag color="warning">{t('冷却', 'Cooling')}</Tag></Space> : tag;
    } },
    { title: t('估算用量 / 额度', 'Est. used / limit'), key: 'u', width: 150, render: (_, r) => `${r.used} / ${r.quota_limit || '—'}` },
    { title: t('模型数', 'Models'), key: 'm', width: 90, render: (_, r) => (r.models ? r.models.length : t('未设置', 'Any')) },
    { title: t('持有设备', 'Holder'), dataIndex: 'active_device', width: 120, render: (v) => v || '—' },
    {
      title: t('操作', 'Actions'), key: 'a', width: 360, render: (_, r) => (
        <Space wrap size={4}>
          {actionBtn(t('暂停', 'Pause'), `/api/v1/admin/keys/${r.id}/pause`)}
          {actionBtn(t('恢复', 'Resume'), `/api/v1/admin/keys/${r.id}/resume`)}
          <Button size="small" disabled={!isAdmin || busy} onClick={() => run(async () => {
            const res = await api(`/api/v1/admin/keys/${r.id}/probe-models`, { method: 'POST', body: {} });
            if (!res.ok) throw new Error(res.message || t('检测失败', 'Probe failed'));
            message.info(t(`${r.alias}：检测到 ${res.count} 个模型`, `${r.alias}: ${res.count} models`));
          })}>{t('自动检测模型', 'Detect models')}</Button>
          <Button size="small" disabled={!isAdmin} onClick={() => { setCalRow(r); setCalForm({ used: r.used, limit: r.quota_limit, resetDay: r.reset_day || '' }); }}>{t('校准', 'Calibrate')}</Button>
          <Button size="small" disabled={!isAdmin} onClick={() => { setModRow(r); setModText((r.models || []).join(', ')); }}>{t('模型', 'Models')}</Button>
          {actionBtn(t('标撤销', 'Revoke'), `/api/v1/admin/keys/${r.id}/revoked`, true)}
          {actionBtn(t('删除', 'Delete'), `/api/v1/admin/keys/${r.id}/delete`, true)}
        </Space>
      ),
    },
  ];

  return (
    <Page title={t('Key 账号', 'Keys')} desc={t('管理 Kiro API Key（ksk_），给服务器上的无头 kiro-cli 按租约下发；每把 Key 同一时刻只借给一个执行者。', 'Manage Kiro API keys for headless kiro-cli; one active lease per key.')}
      loading={en.loading && !en.data} error={en.error} onRetry={en.reload} data-testid="keys-page">
      <Card style={{ marginBottom: 16 }} title={t('总开关', 'Master switch')}>
        <Space wrap size="large">
          <Switch checked={enabled} disabled={!isAdmin || busy}
            checkedChildren={t('开', 'On')} unCheckedChildren={t('关', 'Off')}
            onChange={(on) => run(() => api('/api/v1/admin/keys/settings', { method: 'PUT', body: { changes: { keypool_enabled: on ? 1 : 0 } } }))} />
          {enabled && <Button type="primary" disabled={!isAdmin} onClick={() => { setAddOpen(true); }}>{t('添加 Key', 'Add key')}</Button>}
          {enabled && <Button onClick={() => { list.reload(); }}>{t('刷新', 'Refresh')}</Button>}
        </Space>
      </Card>

      {!enabled && (
        <Alert type="info" showIcon data-testid="keys-disabled-hint"
          message={t('Key 池当前关闭', 'Key pool is off')}
          description={t('打开上面的总开关后，才会出现 Key 列表、Key 设置与执行端专用设备令牌。默认关闭，不影响原有登录账号池。', 'Turn on the master switch above to manage keys, settings and runner tokens. It is off by default and does not affect the existing login account pool.')} />
      )}

      {enabled && (<>
      <Card title={t('Key 列表', 'Keys list')} data-testid="keys-table">
        <Table size="middle" rowKey="id" dataSource={list.data ? list.data.items : []} columns={columns} pagination={false} scroll={{ x: 1150 }} />
      </Card>

      <Card title={t('Key 设置', 'Key settings')} style={{ marginTop: 16 }}>
        {!isAdmin && <Alert type="info" showIcon style={{ marginBottom: 12 }} message={t('只有管理员能修改设置', 'Only admins can edit settings')} />}
        {cfgForm && (
          <Space wrap size="large" align="end">
            <span>{t('换号线 %', 'Switch %')} <InputNumber min={1} max={99} value={cfgForm.keypool_switch_pct} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_switch_pct: v })} /></span>
            <span>{t('停借线 %', 'Stop %')} <InputNumber min={2} max={100} value={cfgForm.keypool_stop_pct} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_stop_pct: v })} /></span>
            <span>{t('小时限流 credits', 'Hourly credits cap')} <InputNumber min={0} value={cfgForm.keypool_spike_per_hour} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_spike_per_hour: v })} /></span>
            <span>{t('单租约最长秒数', 'Max lease secs')} <InputNumber min={300} step={600} value={cfgForm.keypool_max_lease_secs} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_max_lease_secs: v })} /></span>
            <span>{t('跨 Key 续会话', 'Resume across keys')} <Switch checked={!!cfgForm.keypool_resume_across_keys} disabled={!isAdmin} onChange={(on) => setCfgForm({ ...cfgForm, keypool_resume_across_keys: on ? 1 : 0 })} /></span>
            <span>{t('模型未知不借', 'Require known models')} <Switch checked={!!cfgForm.keypool_require_models_known} disabled={!isAdmin} onChange={(on) => setCfgForm({ ...cfgForm, keypool_require_models_known: on ? 1 : 0 })} /></span>
            <span>{t('同 Key 最小间隔秒', 'Min interval secs')} <InputNumber min={0} step={5} value={cfgForm.keypool_min_interval_secs} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_min_interval_secs: v })} /></span>
            <span>{t('启动随机延迟上限秒', 'Start jitter secs')} <InputNumber min={0} step={5} value={cfgForm.keypool_start_jitter_secs} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_start_jitter_secs: v })} /></span>
            <span>{t('出口 IP 告警上限', 'Max egress IPs')} <InputNumber min={0} value={cfgForm.keypool_egress_max_ips} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_egress_max_ips: v })} /></span>
            <span>{t('IP 统计窗口秒', 'IP window secs')} <InputNumber min={60} step={3600} value={cfgForm.keypool_egress_window_secs} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_egress_window_secs: v })} /></span>
            <span>{t('安静时段开始时', 'Quiet start hour')} <InputNumber min={0} max={23} value={cfgForm.keypool_quiet_start_hour} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_quiet_start_hour: v })} /></span>
            <span>{t('安静时段结束时', 'Quiet end hour')} <InputNumber min={0} max={23} value={cfgForm.keypool_quiet_end_hour} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_quiet_end_hour: v })} /></span>
            <span>{t('安静时段占比 %', 'Quiet share %')} <InputNumber min={0} max={100} value={cfgForm.keypool_quiet_share_pct} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_quiet_share_pct: v })} /></span>
            <span>{t('时段告警最少租约', 'Min leases for time alert')} <InputNumber min={1} value={cfgForm.keypool_quiet_min_leases} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_quiet_min_leases: v })} /></span>
            <span>{t('时区偏移（小时）', 'UTC offset hours')} <InputNumber min={-12} max={14} value={cfgForm.keypool_utc_offset_hours} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_utc_offset_hours: v })} /></span>
            <span>{t('自动检测模型间隔秒（0=关闭）', 'Model probe interval secs (0 = off)')} <InputNumber min={0} step={3600} value={cfgForm.keypool_models_probe_secs} disabled={!isAdmin} onChange={(v) => setCfgForm({ ...cfgForm, keypool_models_probe_secs: v })} /></span>
            <Button type="primary" disabled={!isAdmin || busy} onClick={() => run(async () => {
              await api('/api/v1/admin/keys/settings', { method: 'PUT', body: { changes: {
                keypool_switch_pct: cfgForm.keypool_switch_pct, keypool_stop_pct: cfgForm.keypool_stop_pct,
                keypool_spike_per_hour: cfgForm.keypool_spike_per_hour, keypool_max_lease_secs: cfgForm.keypool_max_lease_secs,
                keypool_resume_across_keys: cfgForm.keypool_resume_across_keys,
                keypool_require_models_known: cfgForm.keypool_require_models_known,
                keypool_min_interval_secs: cfgForm.keypool_min_interval_secs,
                keypool_start_jitter_secs: cfgForm.keypool_start_jitter_secs,
                keypool_model_preferences: cfgForm.keypool_model_preferences || '',
                keypool_egress_max_ips: cfgForm.keypool_egress_max_ips,
                keypool_egress_window_secs: cfgForm.keypool_egress_window_secs,
                keypool_quiet_start_hour: cfgForm.keypool_quiet_start_hour,
                keypool_quiet_end_hour: cfgForm.keypool_quiet_end_hour,
                keypool_quiet_share_pct: cfgForm.keypool_quiet_share_pct,
                keypool_quiet_min_leases: cfgForm.keypool_quiet_min_leases,
                keypool_utc_offset_hours: cfgForm.keypool_utc_offset_hours,
                keypool_models_probe_secs: cfgForm.keypool_models_probe_secs,
              } } });
            }, t('设置已保存', 'Settings saved'))}>{t('保存设置', 'Save settings')}</Button>
            <div style={{ width: '100%' }}>
              <div style={{ marginBottom: 4 }}>{t('模型偏好（JSON：请求模型 → 有序备选模型；空=不启用）', 'Model preferences (JSON: requested model -> ordered fallbacks; empty = off)')}</div>
              <Input.TextArea rows={2} value={cfgForm.keypool_model_preferences} disabled={!isAdmin}
                placeholder='{"claude-sonnet-5.5": ["claude-sonnet-5.5", "claude-haiku-5.5"]}'
                onChange={(e) => setCfgForm({ ...cfgForm, keypool_model_preferences: e.target.value })} />
            </div>
          </Space>
        )}
      </Card>

      <Card title={t('执行端专用设备令牌', 'Runner device tokens')} style={{ marginTop: 16 }}
        extra={<Button disabled={!isAdmin} onClick={() => setDevOpen(true)}>{t('创建专用令牌', 'Create token')}</Button>}>
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message={t('专用令牌放在 runner 的 0600 文件里（LOOPOOL_KEYPOOL_TOKEN_FILE），不要写进环境变量；只能调 Key 租约接口。', 'Store runner tokens in 0600 files; restricted to key lease endpoints.')} />
        <Table size="small" rowKey="id" pagination={false} dataSource={devs.data ? devs.data.items : []}
          columns={[
            { title: t('名称', 'Name'), dataIndex: 'name' },
            { title: t('同时最多租约', 'Max leases'), dataIndex: 'max_leases', width: 140 },
            { title: t('状态', 'Status'), dataIndex: 'revoked', width: 110, render: (v) => (v ? <Tag color="error">{t('已吊销', 'Revoked')}</Tag> : <Tag color="success">{t('有效', 'Active')}</Tag>) },
            { title: t('操作', 'Actions'), key: 'a', width: 220, render: (_, r) => (
              <Space>
                <Popconfirm title={t('吊销该专用令牌？', 'Revoke this token?')} onConfirm={() => run(() => api(`/api/v1/admin/key-devices/${r.id}/revoke`, { method: 'POST', body: {} }))}>
                  <Button size="small" danger disabled={r.revoked || !isAdmin}>{t('吊销', 'Revoke')}</Button>
                </Popconfirm>
                <Button size="small" disabled={!isAdmin} onClick={() => {
                  const n = window.prompt(t('新的同时最大租约数（1~32）', 'New max leases (1-32)'), String(r.max_leases));
                  if (n) run(() => api(`/api/v1/admin/key-devices/${r.id}/limit`, { method: 'POST', body: { max_leases: Number(n) } }));
                }}>{t('改限额', 'Limit')}</Button>
              </Space>
            ) },
          ]} />
      </Card>
      </>)}

      <Modal open={addOpen} title={t('添加 Key', 'Add key')} onCancel={() => setAddOpen(false)} onOk={submitAdd} confirmLoading={busy} okText={t('添加', 'Add')}>
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Input placeholder={t('别名（例如 runner-power-1）', 'Alias')} value={form.alias} onChange={(e) => setForm({ ...form, alias: e.target.value })} />
          <Input.Password placeholder="ksk_..." value={form.apiKey} onChange={(e) => setForm({ ...form, apiKey: e.target.value })} autoComplete="off" />
          <InputNumber style={{ width: '100%' }} min={0} value={form.limit} onChange={(v) => setForm({ ...form, limit: v })} addonBefore={t('月度订阅额度', 'Monthly limit')} />
          <Input placeholder={t('可选：重置日期 YYYY-MM-DD（空则每月 1 号重置）', 'Optional reset date YYYY-MM-DD')} value={form.resetDay} onChange={(e) => setForm({ ...form, resetDay: e.target.value })} />
          <Input placeholder={t('可选：可用模型 ID 逗号分隔（如 claude-haiku-5.5, claude-sonnet-5.5）', 'Optional comma-separated model IDs')} value={form.models} onChange={(e) => setForm({ ...form, models: e.target.value })} />
          <Checkbox checked={form.confirmOff} onChange={(e) => setForm({ ...form, confirmOff: e.target.checked })}>
            {t('我已确认该账号在 Kiro 侧已关闭超额/加购自动扣费', 'I confirm overage auto-billing is turned off in Kiro for this account')}
          </Checkbox>
        </Space>
      </Modal>

      <Modal open={devOpen} title={t('创建执行端专用令牌', 'Create runner token')} onCancel={() => setDevOpen(false)} onOk={submitDev} confirmLoading={busy}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input placeholder={t('设备名（如 runner-srv-01）', 'Device name')} value={devForm.name} onChange={(e) => setDevForm({ ...devForm, name: e.target.value })} />
          <InputNumber min={1} max={32} value={devForm.maxLeases} onChange={(v) => setDevForm({ ...devForm, maxLeases: v })} addonBefore={t('同时最多租约', 'Max leases')} />
        </Space>
      </Modal>

      <Modal open={!!shownOnce} title={t('专用令牌（只显示这一次）', 'Token (shown only once)')} footer={<Button type="primary" onClick={() => setShownOnce(null)}>{t('我已保存', 'Saved')}</Button>} onCancel={() => setShownOnce(null)}>
        {shownOnce && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Typography.Text copyable={{ text: shownOnce.token }} code>{shownOnce.token}</Typography.Text>
            <Alert type="warning" showIcon message={t('请立刻保存到 0600 权限的文件里，页面关闭后无法再次查看。', 'Save it to a 0600 file now; it cannot be viewed again.')} />
          </Space>
        )}
      </Modal>

      <Modal open={!!calRow} title={t('手动校准额度', 'Calibrate quota')} onCancel={() => setCalRow(null)} confirmLoading={busy}
        onOk={() => run(async () => {
          await api(`/api/v1/admin/keys/${calRow.id}/calibrate`, { method: 'POST', body: { used: calForm.used, quota_limit: calForm.limit, reset_day: calForm.resetDay } });
          setCalRow(null);
        }, t('已校准', 'Calibrated'))}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <InputNumber style={{ width: '100%' }} min={0} value={calForm.used} onChange={(v) => setCalForm({ ...calForm, used: v })} addonBefore={t('已用 credits', 'Used credits')} />
          <InputNumber style={{ width: '100%' }} min={1} value={calForm.limit} onChange={(v) => setCalForm({ ...calForm, limit: v })} addonBefore={t('月度额度', 'Quota limit')} />
          <Input placeholder="YYYY-MM-DD" value={calForm.resetDay} onChange={(e) => setCalForm({ ...calForm, resetDay: e.target.value })} />
        </Space>
      </Modal>

      <Modal open={!!modRow} title={t('维护可用模型列表（留空则清空为未指定）', 'Edit allowed model IDs')} onCancel={() => setModRow(null)} confirmLoading={busy}
        onOk={() => run(async () => {
          const models = modText.split(',').map((s) => s.trim()).filter(Boolean);
          await api(`/api/v1/admin/keys/${modRow.id}/models`, { method: 'POST', body: { models } });
          setModRow(null);
        }, t('模型列表已保存', 'Models saved'))}>
        <Input.TextArea rows={4} value={modText} onChange={(e) => setModText(e.target.value)} placeholder="auto, claude-sonnet-5.5, claude-haiku-5.5" />
      </Modal>
    </Page>
  );
}
