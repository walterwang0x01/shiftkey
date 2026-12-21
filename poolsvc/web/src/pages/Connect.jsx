import React from 'react';
import { Card, Row, Col, Typography, Alert } from 'antd';
import { Page } from '../ui.jsx';
import { useApp } from '../ctx.jsx';

// 所有登录的人都能看。命令里的地址就是你现在打开的这个号池。
export default function Connect() {
  const { t } = useApp();
  const cmd = `curl -fsSL ${location.origin}/install-client.sh | sh -s -- --url ${location.origin}`;
  const cols = [
    ['Mac', t('Mac', 'Mac'), t('开机自启用「启动项」（launchd）。', 'Starts at login via a launchd agent.')],
    ['Linux', t('Linux', 'Linux'), t('root 装成系统服务；普通用户装成用户服务（要开机自启，请管理员运行 loginctl enable-linger）。', 'Root installs a system service; other users get a user service (ask an admin for loginctl enable-linger to start at boot).')],
  ];
  return (
    <Page title={t('接入', 'Connect')} desc={t('在自己的电脑上借号：复制一条命令，粘贴到终端', 'Borrow accounts on your own computer: copy one command into a terminal')}>
      <Alert type="info" showIcon style={{ marginBottom: 16 }}
        message={t('终端会打出一个飞书链接，点开同意一次就行。不需要管理员批准。服务器请让管理员在「服务器」页生成命令。', 'The terminal prints a Feishu link; approve it once. No admin approval needed. For servers, ask an admin to generate a command on the Servers page.')} />
      <Row gutter={16}>
        {cols.map(([k, title, extra]) => (
          <Col xs={24} md={12} key={k}>
            <Card title={title} style={{ marginBottom: 16 }} data-testid={'connect-' + k}>
              <Typography.Paragraph code copyable style={{ wordBreak: 'break-all' }} data-testid={'connect-cmd-' + k}>{cmd}</Typography.Paragraph>
              <Typography.Paragraph>{t('这条命令会：', 'This command will:')}</Typography.Paragraph>
              <ol style={{ paddingInlineStart: 20 }}>
                <li>{t('找 python3；缺 cryptography 就在自己的目录建 venv 装上。', 'Find python3; create a venv with cryptography if it is missing.')}</li>
                <li>{t('检查 kiro-cli；没装会告诉你官方安装命令。', 'Check kiro-cli; print the official install command if missing.')}</li>
                <li>{t('用飞书身份加入号池，打开号池同步。', 'Join the pool with your Feishu identity and turn pool sync on.')}</li>
                <li>{t('装常驻服务并开机自启，马上借号、马上上报。', 'Install a background service that starts at boot, borrows an account and reports at once.')}</li>
                <li>{t('最后打一行：借到了哪个号。重复运行是安全的。', 'Print one line: which account you got. Safe to run again.')}</li>
              </ol>
              <Typography.Text type="secondary">{extra}</Typography.Text>
            </Card>
          </Col>))}
      </Row>
    </Page>
  );
}
