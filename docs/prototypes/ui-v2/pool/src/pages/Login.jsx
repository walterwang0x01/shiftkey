import React, { useState } from 'react';
import { Card, Form, Input, Button, Alert, Typography, Divider, Space, Switch } from 'antd';
import { UserOutlined, LockOutlined, GlobalOutlined } from '@ant-design/icons';
import { useLang } from '../store.jsx';

export default function Login({ onLogin, dark, setDark, lang, setLang }) {
  const { t } = useLang();
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');
  const submit = (v) => {
    setErr(''); setLoading(true);
    setTimeout(() => {
      setLoading(false);
      if (v.password === 'wrong') setErr(t('用户名或密码不对。连续错 5 次会锁定 15 分钟。', 'Wrong username or password. 5 failures lock the account for 15 minutes.'));
      else onLogin();
    }, 700);
  };
  return (
    <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16, background: dark ? '#000' : 'linear-gradient(160deg,#e6f0ff 0%,#f5f5f5 60%)' }}>
      <div style={{ position: 'absolute', top: 16, right: 16 }}>
        <Space>
          <Button type="text" icon={<GlobalOutlined />} onClick={() => setLang(lang === 'zh' ? 'en' : 'zh')}>{lang === 'zh' ? 'English' : '中文'}</Button>
          <Switch checked={dark} onChange={setDark} checkedChildren="🌙" unCheckedChildren="☀" />
        </Space>
      </div>
      <Card style={{ width: 400, maxWidth: '100%' }} styles={{ body: { padding: 32 } }}>
        <div style={{ textAlign: 'center', marginBottom: 24 }}>
          <div style={{ width: 48, height: 48, borderRadius: 12, background: '#1668dc', color: '#fff', fontSize: 24, fontWeight: 700, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>S</div>
          <Typography.Title level={4} style={{ margin: '12px 0 0' }}>ShiftKey {t('号池管理', 'Pool Admin')}</Typography.Title>
          <Typography.Text type="secondary">{t('管理号池、设备和额度', 'Manage accounts, devices and quota')}</Typography.Text>
        </div>
        {err && <Alert type="error" showIcon message={err} style={{ marginBottom: 16 }} />}
        <Form layout="vertical" onFinish={submit} initialValues={{ username: 'admin', password: 'Demo-Admin-2026!' }}>
          <Form.Item name="username" label={t('用户名', 'Username')} rules={[{ required: true, message: t('请输入用户名', 'Enter username') }]}>
            <Input prefix={<UserOutlined />} size="large" autoComplete="username" />
          </Form.Item>
          <Form.Item name="password" label={t('密码', 'Password')} rules={[{ required: true, message: t('请输入密码', 'Enter password') }]}>
            <Input.Password prefix={<LockOutlined />} size="large" autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" size="large" block loading={loading}>{t('登录', 'Sign in')}</Button>
        </Form>
        <Divider plain><Typography.Text type="secondary" style={{ fontSize: 12 }}>{t('或', 'or')}</Typography.Text></Divider>
        <Button block size="large" onClick={() => { setLoading(true); setTimeout(onLogin, 600); }}>{t('用飞书登录', 'Sign in with Feishu')}</Button>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 16, marginBottom: 0, textAlign: 'center' }}>
          {t('演示：密码填 wrong 可看到出错提示。', 'Demo: enter "wrong" as password to see the error.')}
        </Typography.Paragraph>
      </Card>
    </div>
  );
}
