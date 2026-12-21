import React, { useEffect, useState } from 'react';
import { ConfigProvider, App as AntApp, Layout, Menu, Breadcrumb, Button, Switch, Dropdown, Avatar, Badge, Drawer, Grid, Space, Tooltip, theme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import enUS from 'antd/locale/en_US';
import dayjs from 'dayjs';
import 'dayjs/locale/zh-cn';
import {
  DashboardOutlined, TeamOutlined, DesktopOutlined, CloudServerOutlined, ThunderboltOutlined, BarChartOutlined,
  AuditOutlined, SafetyCertificateOutlined, MenuFoldOutlined, MenuUnfoldOutlined, BellOutlined, UserOutlined,
  GlobalOutlined, LockOutlined, LogoutOutlined, BugOutlined, SunOutlined, MoonOutlined, KeyOutlined,
} from '@ant-design/icons';
import { LangProvider, DBProvider, useLang, useDB } from './store.jsx';
import Login from './pages/Login.jsx';
import Overview from './pages/Overview.jsx';
import Accounts from './pages/Accounts.jsx';
import People from './pages/People.jsx';
import Servers from './pages/Servers.jsx';
import DeviceSettings from './pages/DeviceSettings.jsx';
import Reports from './pages/Reports.jsx';
import Audit from './pages/Audit.jsx';
import Sensitive from './pages/Sensitive.jsx';
import Password from './pages/Password.jsx';

const { Sider, Header, Content } = Layout;

const ROUTES = [
  { key: 'overview', icon: <DashboardOutlined />, zh: '总览', en: 'Overview', C: Overview },
  { key: 'accounts', icon: <TeamOutlined />, zh: '账号', en: 'Accounts', C: Accounts },
  { key: 'people', icon: <DesktopOutlined />, zh: '人员和设备', en: 'People & devices', C: People },
  { key: 'servers', icon: <CloudServerOutlined />, zh: '服务器', en: 'Servers', C: Servers },
  { key: 'device-settings', icon: <ThunderboltOutlined />, zh: '自动切换设置', en: 'Auto-switch', C: DeviceSettings },
  { key: 'reports', icon: <BarChartOutlined />, zh: '报告', en: 'Reports', C: Reports },
  { key: 'audit', icon: <AuditOutlined />, zh: '审计', en: 'Audit log', C: Audit },
  { key: 'sensitive', icon: <SafetyCertificateOutlined />, zh: '敏感参数', en: 'Secrets', C: Sensitive },
  { key: 'password', icon: <KeyOutlined />, zh: '修改密码', en: 'Change password', C: Password, hidden: true },
];

const params = new URLSearchParams(location.search);
const routeOf = () => (location.hash.replace(/^#\/?/, '') || 'overview');

function Shell({ dark, setDark, lang, setLang, onLogout }) {
  const { t } = useLang();
  const db = useDB();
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
  const cur = ROUTES.find((r) => r.key === route) || ROUTES[0];
  const Page = cur.C;

  const menu = (
    <Menu mode="inline" selectedKeys={[cur.key]} onClick={(e) => go(e.key)} style={{ borderInlineEnd: 0 }}
      items={ROUTES.filter((r) => !r.hidden).map((r) => ({ key: r.key, icon: r.icon, label: t(r.zh, r.en) }))} />
  );
  const logo = (
    <div style={{ height: 56, display: 'flex', alignItems: 'center', gap: 10, padding: '0 20px', fontWeight: 600, fontSize: 16, whiteSpace: 'nowrap', overflow: 'hidden' }}>
      <span style={{ width: 28, height: 28, borderRadius: 8, background: '#1668dc', color: '#fff', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flex: 'none' }}>S</span>
      {(!collapsed || mobile) && 'ShiftKey ' + t('号池', 'Pool')}
    </div>
  );
  const userMenu = {
    items: [
      { key: 'password', icon: <LockOutlined />, label: t('修改密码', 'Change password') },
      { key: 'sim', icon: <BugOutlined />, label: db.simError ? t('关闭“模拟出错”', 'Turn off simulated error') : t('演示：模拟加载出错', 'Demo: simulate load error') },
      { type: 'divider' },
      { key: 'logout', icon: <LogoutOutlined />, label: t('退出登录', 'Sign out'), danger: false },
    ],
    onClick: ({ key }) => {
      if (key === 'password') go('password');
      if (key === 'sim') db.setSimError(!db.simError);
      if (key === 'logout') onLogout();
    },
  };

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {!mobile && (
        <Sider theme={dark ? 'dark' : 'light'} collapsible collapsed={collapsed} onCollapse={setCollapsed} trigger={null} width={224}
          style={{ borderInlineEnd: '1px solid ' + (dark ? '#303030' : '#f0f0f0'), position: 'sticky', top: 0, height: '100vh' }}>
          {logo}{menu}
        </Sider>
      )}
      {mobile && <Drawer placement="left" open={drawer} onClose={() => setDrawer(false)} width={240} styles={{ body: { padding: 0 } }} closable={false}>{logo}{menu}</Drawer>}
      <Layout>
        <Header style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '0 16px', background: dark ? '#141414' : '#fff', borderBottom: '1px solid ' + (dark ? '#303030' : '#f0f0f0'), position: 'sticky', top: 0, zIndex: 10, height: 56, lineHeight: '56px' }}>
          <Button type="text" aria-label="menu" icon={mobile ? <MenuUnfoldOutlined /> : collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />} onClick={() => (mobile ? setDrawer(true) : setCollapsed(!collapsed))} />
          {!mobile && <Breadcrumb items={[{ title: 'ShiftKey ' + t('号池', 'Pool') }, { title: t(cur.zh, cur.en) }]} />}
          {mobile && <b>{t(cur.zh, cur.en)}</b>}
          <div style={{ flex: 1 }} />
          <Space size={mobile ? 4 : 12}>
            <Tooltip title={t('未处理告警', 'Open alerts')}>
              <Badge count={db.alerts.length} size="small"><Button type="text" icon={<BellOutlined />} onClick={() => go('overview')} /></Badge>
            </Tooltip>
            <Button type="text" icon={<GlobalOutlined />} onClick={() => setLang(lang === 'zh' ? 'en' : 'zh')}>{lang === 'zh' ? 'English' : '中文'}</Button>
            <Switch checked={dark} onChange={setDark} checkedChildren={<MoonOutlined />} unCheckedChildren={<SunOutlined />} aria-label="dark mode" />
            <Dropdown menu={userMenu} trigger={['click']}>
              <Space style={{ cursor: 'pointer' }}><Avatar size={28} icon={<UserOutlined />} style={{ background: '#1668dc' }} />{!mobile && t('管理员', 'Admin')}</Space>
            </Dropdown>
          </Space>
        </Header>
        <Content style={{ padding: mobile ? 12 : 24 }}>
          <Page key={cur.key} go={go} dark={dark} mobile={mobile} />
        </Content>
      </Layout>
    </Layout>
  );
}

export default function App() {
  const [dark, setDark] = useState(params.get('dark') === '1' || localStorage.getItem('sk_dark') === '1');
  const [lang, setLang] = useState(params.get('lang') || localStorage.getItem('sk_lang') || 'zh');
  const [authed, setAuthed] = useState(params.get('auth') === '1' || sessionStorage.getItem('sk_auth') === '1');
  useEffect(() => { localStorage.setItem('sk_dark', dark ? '1' : '0'); document.body.style.background = dark ? '#000' : '#f5f5f5'; }, [dark]);
  useEffect(() => { localStorage.setItem('sk_lang', lang); dayjs.locale(lang === 'zh' ? 'zh-cn' : 'en'); document.documentElement.lang = lang; }, [lang]);
  const login = () => { sessionStorage.setItem('sk_auth', '1'); setAuthed(true); location.hash = '#/overview'; };
  const logout = () => { sessionStorage.removeItem('sk_auth'); setAuthed(false); };

  return (
    <ConfigProvider locale={lang === 'zh' ? zhCN : enUS}
      theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { colorPrimary: '#1668dc', borderRadius: 6, fontSize: 14 }, components: { Layout: { headerPadding: 0 } } }}>
      <AntApp>
        <LangProvider lang={lang} dark={dark}>
          {authed
            ? <DBProvider><Shell dark={dark} setDark={setDark} lang={lang} setLang={setLang} onLogout={logout} /></DBProvider>
            : <Login onLogin={login} dark={dark} setDark={setDark} lang={lang} setLang={setLang} />}
        </LangProvider>
      </AntApp>
    </ConfigProvider>
  );
}
