import React, { useState } from 'react';
import { Card, Form, Input, Button, Alert, Progress, Typography, App as AntApp } from 'antd';
import { api } from '../api.js';
import { useLoad } from '../useLoad.js';
import { Page } from '../ui.jsx';
import { useApp } from '../ctx.jsx';

// 长度 10 到 128 是服务端的规则；这里的强度条只是提示，不拦
const strength = (p) => {
  let s = 0;
  if (p.length >= 10) s += 25;
  if (p.length >= 16) s += 25;
  if (/[a-z]/.test(p) && /[A-Z]/.test(p)) s += 25;
  if (/\d/.test(p) && /[^A-Za-z0-9]/.test(p)) s += 25;
  return s;
};

export default function Password() {
  const { t, session } = useApp();
  const { message } = AntApp.useApp();
  const [form] = Form.useForm();
  const info = useLoad(() => api('/api/v1/web/password'), []);
  const [pw, setPw] = useState('');
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const d = info.data;

  const submit = async (v) => {
    setBusy(true);
    try {
      const r = await api('/api/v1/web/password', { method: 'PUT', body: { current_password: v.current, new_password: v.next } });
      form.resetFields(); setPw('');
      const txt = t('密码已修改', 'Password changed') + (r.other_sessions_ended ? t(`，其他 ${r.other_sessions_ended} 处登录已退出`, `; ${r.other_sessions_ended} other sign-in(s) ended`) : '');
      setNote(txt); message.success(txt);
      if (session.must_change_password) setTimeout(() => location.reload(), 800);      // 不再被强制留在这一页
    } catch (e) { message.error(e.message); } finally { setBusy(false); }
  };
  const s = strength(pw);
  return (
    <Page title={t('修改密码', 'Change password')} desc={t('只对用账号密码登录的人显示；飞书登录的人没有这一页', 'For people who sign in with a username and password')}
      loading={info.loading && !d} error={info.error} onRetry={info.reload}>
      {d && !d.local_login && <Alert type="info" showIcon data-testid="password-feishu-only" message={t('你是用飞书登录的，没有本地密码，不需要在这里修改。', 'You sign in with Feishu, so there is no local password to change.')} />}
      {d && d.local_login && (
        <Card style={{ maxWidth: 480 }}>
          <Typography.Paragraph>{t('用户名：', 'Username: ')}<b data-testid="password-username">{d.username}</b></Typography.Paragraph>
          <Form form={form} layout="vertical" onFinish={submit} data-testid="password-form">
            <Form.Item name="current" label={t('当前密码', 'Current password')} rules={[{ required: true, message: t('请输入当前密码', 'Enter your current password') }]}><Input.Password autoComplete="current-password" data-testid="password-current_password" /></Form.Item>
            <Form.Item name="next" label={t('新密码（10 到 128 个字符）', 'New password (10 to 128 characters)')} rules={[{ required: true, min: 10, max: 128, message: t('10 到 128 个字符', '10 to 128 characters') }]}>
              <Input.Password autoComplete="new-password" onChange={(e) => setPw(e.target.value)} data-testid="password-new_password" /></Form.Item>
            {pw && <Progress percent={s} showInfo={false} size="small" status={s < 50 ? 'exception' : 'normal'} style={{ marginTop: -12, marginBottom: 12 }} />}
            <Form.Item name="again" label={t('再输一次新密码', 'Repeat the new password')} dependencies={['next']}
              rules={[{ required: true, message: t('请再输一次', 'Repeat it') }, ({ getFieldValue }) => ({ validator: (_, v) => (!v || getFieldValue('next') === v ? Promise.resolve() : Promise.reject(new Error(t('两次输入的新密码不一样', 'The two passwords differ')))) })]}>
              <Input.Password autoComplete="new-password" data-testid="password-new_password_again" /></Form.Item>
            <Button type="primary" htmlType="submit" loading={busy} data-testid="password-submit">{t('修改密码', 'Change password')}</Button>
            {note && <Alert type="success" showIcon style={{ marginTop: 16 }} message={<span data-testid="password-message">{note}</span>} />}
          </Form>
        </Card>)}
    </Page>
  );
}
