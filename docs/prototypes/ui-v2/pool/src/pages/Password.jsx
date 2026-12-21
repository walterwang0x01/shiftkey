import React, { useState } from 'react';
import { Card, Form, Input, Button, Progress, Alert } from 'antd';
import { Page } from '../ui.jsx';
import { useLang, useDB } from '../store.jsx';

const score = (p = '') => [/.{10,}/, /[a-z]/, /[A-Z]/, /\d/, /[^\w]/].filter((r) => r.test(p)).length;

export default function Password() {
  const { t } = useLang();
  const db = useDB();
  const [form] = Form.useForm();
  const [pw, setPw] = useState('');
  const [busy, setBusy] = useState(false);
  const s = score(pw);
  const submit = (v) => {
    setBusy(true);
    setTimeout(() => {
      setBusy(false);
      if (v.current !== 'Demo-Admin-2026!') { db.notify.error(t('修改失败：当前密码不对', 'Failed: current password is wrong')); form.setFields([{ name: 'current', errors: [t('当前密码不对（演示密码：Demo-Admin-2026!）', 'Wrong (demo password: Demo-Admin-2026!)')] }]); return; }
      db.notify.success(t('密码已修改，其他设备上的登录已退出（演示）', 'Password changed; other sessions signed out (demo)')); form.resetFields(); setPw('');
    }, 700);
  };
  return (
    <Page title={t('修改密码', 'Change password')} desc={t('改完后，其他地方登录的会话会退出', 'Other signed-in sessions are signed out afterwards')}>
      <Card style={{ maxWidth: 480 }}>
        <Form form={form} layout="vertical" onFinish={submit} requiredMark={false}>
          <Form.Item name="current" label={t('当前密码', 'Current password')} rules={[{ required: true, message: t('请输入当前密码', 'Enter current password') }]}><Input.Password autoComplete="current-password" /></Form.Item>
          <Form.Item name="next" label={t('新密码', 'New password')} rules={[{ required: true, message: t('请输入新密码', 'Enter a new password') }, { min: 10, message: t('至少 10 位', 'At least 10 characters') }]} extra={<Progress percent={s * 20} steps={5} showInfo={false} size="small" strokeColor={s >= 4 ? '#52c41a' : s >= 3 ? '#faad14' : '#ff4d4f'} />}>
            <Input.Password autoComplete="new-password" onChange={(e) => setPw(e.target.value)} />
          </Form.Item>
          <Form.Item name="again" label={t('再输一次新密码', 'Repeat new password')} dependencies={['next']} rules={[{ required: true, message: t('请再输一次', 'Repeat it') }, ({ getFieldValue }) => ({ validator: (_, v) => (!v || getFieldValue('next') === v ? Promise.resolve() : Promise.reject(new Error(t('两次不一样', 'Passwords differ')))) })]}><Input.Password autoComplete="new-password" /></Form.Item>
          <Button type="primary" htmlType="submit" loading={busy}>{t('修改密码', 'Change password')}</Button>
        </Form>
      </Card>
    </Page>
  );
}
