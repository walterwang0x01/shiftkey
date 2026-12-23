import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Typography, theme } from 'antd';
import { CopyOutlined, CheckOutlined, LinkOutlined, LoadingOutlined, CloseCircleFilled, ClockCircleFilled } from '@ant-design/icons';
import { useApp } from '../ctx.jsx';
import { groupCode, remainingSecs, remainText } from '../lib/loginCode.js';

// 「页面登录」等待那一页：主按钮开授权网址，大字验证码，倒计时，结果和下一步。
// info 是 start 接口的返回；outcome 是 null（还在等）或 {kind: denied|expired|error, text}；onRestart 重新获取验证码。
export default function LoginPanel({ info, outcome, onRestart, onExpire }) {
  const { t, lang } = useApp();
  const { token } = theme.useToken();
  const expiresAt = useMemo(() => Date.now() + info.expires_in * 1000, [info]);
  const [left, setLeft] = useState(() => remainingSecs(expiresAt));
  const [copied, setCopied] = useState('');          // '' | code | link | fail
  const [showUrl, setShowUrl] = useState(false);
  const flash = useRef(null);
  useEffect(() => () => clearTimeout(flash.current), []);
  useEffect(() => {
    if (outcome) return undefined;
    const id = setInterval(() => setLeft(remainingSecs(expiresAt)), 1000);
    return () => clearInterval(id);
  }, [expiresAt, outcome]);
  const expired = !outcome && left <= 0;
  useEffect(() => { if (expired && onExpire) onExpire(); }, [expired]);   // eslint-disable-line react-hooks/exhaustive-deps

  const copy = async (what, text) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
    } catch (e) { setCopied('fail'); }
    clearTimeout(flash.current);
    flash.current = setTimeout(() => setCopied(''), 2500);
  };

  const box = { border: `1px solid ${token.colorBorderSecondary}`, borderRadius: token.borderRadiusLG, background: token.colorFillAlter, padding: 16 };
  const state = outcome ? outcome.kind : expired ? 'expired' : 'waiting';
  const done = state !== 'waiting';

  const NEXT = {
    denied: [t('你在登录页点了拒绝。', 'You declined on the sign-in page.'), t('想继续就重新获取验证码，再登录一次。', 'To continue, get a new code and sign in again.')],
    expired: [t('验证码已过期。', 'The code has expired.'), t('点「重新获取」拿一个新的。', 'Click "Get a new code" for a fresh one.')],
    error: [outcome && outcome.text ? outcome.text : t('登录没有成功。', 'Sign-in did not succeed.'), t('检查登录地址是否选对，再重新获取验证码。', 'Check the sign-in address, then get a new code.')],
  };

  return (
    <div data-testid="login-panel" style={{ width: '100%' }}>
      {!done && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 16 }}>
          <Button type="primary" size="large" icon={<LinkOutlined />} href={info.url} target="_blank" rel="noopener noreferrer" data-testid="login-open-browser">
            {t('在浏览器里登录', 'Sign in in browser')}
          </Button>
          <Button size="large" icon={copied === 'link' ? <CheckOutlined /> : <CopyOutlined />} onClick={() => copy('link', info.url)} data-testid="login-copy-link">
            {copied === 'link' ? t('已复制链接', 'Link copied') : t('复制链接', 'Copy link')}
          </Button>
        </div>)}
      {!done && (
        <div style={{ ...box, marginBottom: 12 }}>
          <Typography.Text type="secondary" style={{ display: 'block', marginBottom: 8 }}>{t('打开页面后输入这个码', 'Enter this code on the page')}</Typography.Text>
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12 }}>
            <div data-testid="add-account-login-code" aria-label={t('验证码', 'Code')}
              style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 14px', fontFamily: token.fontFamilyCode, fontWeight: 600, fontSize: 30, letterSpacing: 4, lineHeight: 1.2, userSelect: 'all' }}>
              {groupCode(info.code).map((g, i) => <span key={i}>{g}</span>)}
            </div>
            <Button size="small" icon={copied === 'code' ? <CheckOutlined /> : <CopyOutlined />} onClick={() => copy('code', info.code)} data-testid="login-copy-code">
              {copied === 'code' ? t('已复制', 'Copied') : t('复制', 'Copy')}
            </Button>
          </div>
          {copied === 'fail' && <Typography.Text type="danger" style={{ display: 'block', marginTop: 8 }} data-testid="login-copy-failed">{t('这个浏览器不让复制，请手动选中后复制。', 'This browser blocked copying. Select and copy by hand.')}</Typography.Text>}
          <Typography.Text type={left <= 60 ? 'danger' : 'secondary'} style={{ display: 'block', marginTop: 8 }} data-testid="login-remaining">
            <ClockCircleFilled style={{ marginInlineEnd: 6 }} />{remainText(left, lang)}
          </Typography.Text>
        </div>)}
      {!done && (
        <div role="status" style={{ display: 'flex', alignItems: 'center', gap: 8, color: token.colorTextSecondary }} data-testid="login-waiting">
          <LoadingOutlined style={{ color: token.colorPrimary }} spin />
          <span>{t('等你在浏览器里登录完成...', 'Waiting for you to finish signing in...')}</span>
        </div>)}
      {!done && <Typography.Text type="secondary" style={{ display: 'block', marginTop: 4, fontSize: 12 }}>{t('完成后这里会自动往下走，不用刷新。', 'This moves on by itself. No refresh needed.')}</Typography.Text>}
      {!done && (
        <div style={{ marginTop: 12 }}>
          <Button type="link" size="small" style={{ padding: 0 }} onClick={() => setShowUrl(!showUrl)} data-testid="login-toggle-url">{showUrl ? t('隐藏链接', 'Hide link') : t('显示链接', 'Show link')}</Button>
          {showUrl && <Typography.Text code style={{ display: 'block', wordBreak: 'break-all', marginTop: 4 }} data-testid="add-account-login-url">{info.url}</Typography.Text>}
        </div>)}
      {done && (
        <div style={{ ...box, display: 'flex', gap: 12 }} role="alert" data-testid={'login-' + state}>
          {state === 'denied' ? <CloseCircleFilled style={{ color: token.colorWarning, fontSize: 22 }} /> : state === 'expired' ? <ClockCircleFilled style={{ color: token.colorWarning, fontSize: 22 }} /> : <CloseCircleFilled style={{ color: token.colorError, fontSize: 22 }} />}
          <div style={{ minWidth: 0 }}>
            <div style={{ fontWeight: 600, wordBreak: 'break-word' }}>{NEXT[state][0]}</div>
            <div style={{ color: token.colorTextSecondary, marginTop: 4 }}>{NEXT[state][1]}</div>
            <Button type="primary" style={{ marginTop: 12 }} onClick={onRestart} data-testid="login-restart">{state === 'expired' ? t('重新获取', 'Get a new code') : t('重新获取验证码', 'Get a new code')}</Button>
          </div>
        </div>)}
    </div>
  );
}
