import React, { Suspense, lazy, useEffect, useMemo, useState } from 'react';
import { ConfigProvider, App as AntApp, Layout, Menu, Breadcrumb, Button, Switch, Dropdown, Avatar, Badge, Drawer, Grid, Space, Tooltip, Skeleton, Card, Alert, theme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import enUS from 'antd/locale/en_US';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import {
  DashboardOutlined, TeamOutlined, DesktopOutlined, CloudServerOutlined, ThunderboltOutlined, BarChartOutlined,
  AuditOutlined, SafetyCertificateOutlined, MenuFoldOutlined, MenuUnfoldOutlined, BellOutlined, UserOutlined,
  GlobalOutlined, LockOutlined, LogoutOutlined, SunOutlined, MoonOutlined, KeyOutlined, LinkOutlined,
} from '@ant-design/icons';
import { api, setCsrf } from './api.js';
import { useLoad } from './useLoad.js';
import { AppProvider } from './ctx.jsx';
import { docTitle } from './lib/title.js';
import { watchTables } from './lib/mobileTable.js';

const { Sider, Header, Content } = Layout;

// 页面按需加载：首屏只拿总览，图表库（echarts）只在用到它的页面才下载
const page = (loader) => lazy(loader);
const ROUTES = [
  { key: 'overview', icon: <DashboardOutlined />, zh: '总览', en: 'Overview', C: page(() => import('./pages/Overview.jsx')) },
  { key: 'accounts', icon: <TeamOutlined />, zh: '账号', en: 'Accounts', C: page(() => import('./pages/Accounts.jsx')) },
  { key: 'keys', icon: <KeyOutlined />, zh: 'Key 账号', en: 'Keys', C: page(() => import('./pages/Keys.jsx')), adminOnly: true },
  { key: 'people', icon: <DesktopOutlined />, zh: '人员和设备', en: 'People & devices', C: page(() => import('./pages/People.jsx')) },
  { key: 'connect', icon: <LinkOutlined />, zh: '接入', en: 'Connect', C: page(() => import('./pages/Connect.jsx')) },
  { key: 'servers', icon: <CloudServerOutlined />, zh: '服务器', en: 'Servers', C: page(() => import('./pages/Servers.jsx')) },
  { key: 'device-settings', icon: <ThunderboltOutlined />, zh: '自动切换设置', en: 'Auto-switch', C: page(() => import('./pages/DeviceSettings.jsx')) },
  { key: 'reports', icon: <BarChartOutlined />, zh: '报告', en: 'Reports', C: page(() => import('./pages/Reports.jsx')) },
  { key: 'alert-help', icon: <BellOutlined />, zh: '告警说明', en: 'Alert guide', C: page(() => import('./pages/AlertHelp.jsx')) },
  { key: 'audit', icon: <AuditOutlined />, zh: '审计', en: 'Audit log', C: page(() => import('./pages/Audit.jsx')) },
  { key: 'sensitive', icon: <SafetyCertificateOutlined />, zh: '敏感参数', en: 'Secrets', C: page(() => import('./pages/Sensitive.jsx')) },
  { key: 'password', icon: <KeyOutlined />, zh: '修改密码', en: 'Change password', C: page(() => import('./pages/Password.jsx')), hidden: true },
];

const routeOf = () => (location.hash.replace(/^#\/?/, '') || 'overview');

function Shell({ dark, setDark, lang, setLang, session }) {
  const t = (zh, en) => (lang === 'zh' ? zh : en ?? zh);
  const { token } = theme.useToken();
  const screens = Grid.useBreakpoint();
  const mobile = !screens.lg;
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [route, setRoute] = useState(routeOf());
  useEffect(() => {
    const f = () => setRoute(routeOf());
    window.addEventListener('hashchange', f);
    return () => window.removeEventListener('hashchange', f);
  }, []);
  const go = (k) => { location.hash = '#/' + k; setDrawer(false); };
  // 先声明再用：const 在声明前读会抛错，整个页面登录后变空白（tests/test_poolsvc_shell_order.py）
  const person = session.person;
  const isAdmin = person.role === 'admin';
  // 总览数据：总览页和顶栏的告警数共用一份
  const ov = useLoad(() => api('/api/v1/web/overview'), []);
  const kp = useLoad(() => api('/api/v1/admin/keys/enabled'), []);
  const kpEnabled = isAdmin && !!(kp.data && kp.data.enabled);
  // 还在用系统生成的初始密码：先去改密码
  const forced = session.must_change_password;
  const cur0 = (forced ? ROUTES.find((r) => r.key === 'password') : ROUTES.find((r) => r.key === route)) || ROUTES[0];
  const cur = cur0.adminOnly && !kpEnabled ? ROUTES[0] : cur0;
  const Page = cur.C;
  useEffect(() => {
    if (kp.data && !kpEnabled && route === 'keys') go('overview');
  }, [kp.data, kpEnabled, route]);
  const ctx = useMemo(() => ({ lang, dark, t, go, mobile, isAdmin, session, person, overview: ov }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [lang, dark, mobile, session, ov.data, ov.loading, ov.error]);

  const menu = (
    <Menu mode="inline" selectedKeys={[cur.key]} onClick={(e) => go(e.key)} style={{ borderInlineEnd: 0 }}
      items={ROUTES.filter((r) => !r.hidden && (!r.adminOnly || kpEnabled)).map((r) => ({ key: r.key, icon: r.icon, label: t(r.zh, r.en), 'data-testid': 'menu-' + r.key }))} />
  );
  const logo = (
    <div style={{ height: 56, display: 'flex', alignItems: 'center', gap: 10, padding: '0 20px', fontWeight: 600, fontSize: 16, whiteSpace: 'nowrap', overflow: 'hidden' }}>
      <span style={{ width: 28, height: 28, borderRadius: 8, background: '#1668dc', color: '#fff', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flex: 'none' }}>S</span>
      {(!collapsed || mobile) && 'ShiftKey ' + t('号池', 'Pool')}
    </div>
  );
  const logout = async () => {
    try { await api('/auth/web/logout', { method: 'POST' }); } finally { location.href = '/login'; }
  };
  const userMenu = {
    items: [
      ...(session.local_login ? [{ key: 'password', icon: <LockOutlined />, label: t('修改密码', 'Change password') }] : []),
      { key: 'logout', icon: <LogoutOutlined />, label: t('退出登录', 'Sign out') },
    ],
    onClick: ({ key }) => { if (key === 'password') go('password'); if (key === 'logout') logout(); },
  };
  const alertCount = ov.data ? ov.data.open_alerts.length : 0;
  useEffect(() => { document.title = docTitle(lang === 'zh' ? cur.zh : cur.en, alertCount, lang); }, [cur, alertCount, lang]);   // 页签标题
  const line = dark ? '#303030' : '#f0f0f0';
  useEffect(() => watchTables(), []);   // 窄屏表格变卡片要用的列名

  return (
    <AppProvider value={ctx}>
      <Layout style={{ minHeight: '100vh' }}>
        {!mobile && (
          <Sider theme={dark ? 'dark' : 'light'} collapsible collapsed={collapsed} onCollapse={setCollapsed} trigger={null} width={224}
            style={{ borderInlineEnd: '1px solid ' + line, position: 'sticky', top: 0, height: '100vh', background: token.colorBgContainer }}>
            {logo}{menu}
          </Sider>
        )}
        {mobile && <Drawer placement="left" open={drawer} onClose={() => setDrawer(false)} width={240} styles={{ body: { padding: 0 } }} closable={false}>{logo}{menu}</Drawer>}
        <Layout>
          <Header style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '0 16px', background: dark ? '#141414' : '#fff', borderBottom: '1px solid ' + line, position: 'sticky', top: 0, zIndex: 10, height: 56, lineHeight: '56px' }}>
            <Button type="text" aria-label="menu" data-testid="shell-menu-toggle" icon={mobile || collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />} onClick={() => (mobile ? setDrawer(true) : setCollapsed(!collapsed))} />
            {!mobile && <Breadcrumb items={[{ title: 'ShiftKey ' + t('号池', 'Pool') }, { title: t(cur.zh, cur.en) }]} />}
            {mobile && <b>{t(cur.zh, cur.en)}</b>}
            <div style={{ flex: 1 }} />
            <Space size={mobile ? 4 : 12}>
              <Tooltip title={t('未处理告警', 'Open alerts')}>
                <Badge count={alertCount} size="small"><Button type="text" aria-label="alerts" data-testid="shell-alerts" icon={<BellOutlined />} onClick={() => go('overview')} /></Badge>
              </Tooltip>
              <Button type="text" data-testid="shell-lang" icon={<GlobalOutlined />} onClick={() => setLang(lang === 'zh' ? 'en' : 'zh')}>{mobile ? (lang === 'zh' ? 'EN' : '中') : (lang === 'zh' ? 'English' : '中文')}</Button>
              <Switch checked={dark} onChange={setDark} data-testid="shell-dark" checkedChildren={<MoonOutlined />} unCheckedChildren={<SunOutlined />} aria-label="dark mode" />
              <Dropdown menu={userMenu} trigger={['click']}>
                <Space style={{ cursor: 'pointer' }} data-testid="shell-who">
                  <Avatar size={28} icon={<UserOutlined />} style={{ background: '#1668dc' }} />
                  {!mobile && person.name}
                </Space>
              </Dropdown>
            </Space>
          </Header>
          <Content style={{ padding: mobile ? 12 : 24 }}>
            {forced && cur.key === 'password' && (
              <Alert type="warning" showIcon style={{ marginBottom: 16 }} data-testid="password-must-change"
                message={t('你还在用系统生成的初始密码，请先改成自己的密码。', 'You are still using the generated initial password. Please change it first.')} />
            )}
            <Suspense fallback={<Card><Skeleton active paragraph={{ rows: 6 }} /></Card>}>
              <Page key={cur.key} />
            </Suspense>
          </Content>
        </Layout>
      </Layout>
    </AppProvider>
  );
}

export default function App({ nonce }) {
  // 偏好只放在内存里：页面脚本不往浏览器存储和 cookie 里写东西（安全约定）。起始值跟随系统。
  const [dark, setDark] = useState(() => window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
  const [lang, setLang] = useState(() => ((navigator.language || 'zh').toLowerCase().startsWith('zh') ? 'zh' : 'en'));
  const [session, setSession] = useState(null);
  const [fatal, setFatal] = useState(null);
  useEffect(() => {
    api('/api/v1/web/session').then((s) => { setCsrf(s.csrf_token); setSession(s); }, setFatal);
  }, []);
  useEffect(() => { document.body.style.background = dark ? '#000' : '#f5f5f5'; }, [dark]);
  useEffect(() => { dayjs.locale(lang === 'zh' ? 'zh-cn' : 'en'); document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en'; }, [lang]);

  return (
    <ConfigProvider locale={lang === 'zh' ? zhCN : enUS} csp={{ nonce }}
      theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { colorPrimary: '#1668dc', borderRadius: 6, fontSize: 14 }, components: { Layout: { headerPadding: 0 } } }}>
      <AntApp>
        {fatal && <Alert type="error" showIcon style={{ margin: 24 }} data-testid="shell-error" message={fatal.message} />}
        {!fatal && !session && <Card style={{ margin: 24 }}><Skeleton active /></Card>}
        {session && <Shell dark={dark} setDark={setDark} lang={lang} setLang={setLang} session={session} />}
      </AntApp>
    </ConfigProvider>
  );
}
