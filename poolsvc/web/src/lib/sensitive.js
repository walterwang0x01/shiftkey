// 敏感参数页：清除前要让人看清后果。返回 [中文, 英文]
const CONSEQ = {
  feishu_app_secret: ['清掉飞书应用密钥后，所有人都不能用飞书登录；只剩本地账号密码能进。', 'After clearing the Feishu app secret nobody can sign in with Feishu; only local passwords work.'],
  feishu_app_id: ['清掉飞书应用 ID 后，所有人都不能用飞书登录；只剩本地账号密码能进。', 'After clearing the Feishu app ID nobody can sign in with Feishu; only local passwords work.'],
  public_url: ['清掉公网地址后，飞书登录回调地址会失效，所有人都不能用飞书登录。', 'After clearing the public URL the Feishu login callback breaks and nobody can sign in with Feishu.'],
  feishu_admin_group: ['清掉管理员群后，飞书同步不再认出管理员，原来靠群进来的管理员会失去权限。', 'After clearing the admin group, Feishu sync no longer finds admins and group-based admins lose access.'],
  feishu_viewer_group: ['清掉查看者群后，靠群进来的查看者会失去权限。', 'After clearing the viewer group, group-based viewers lose access.'],
  alert_webhook: ['清掉告警机器人地址后，告警不再发到飞书群。', 'After clearing the alert webhook, alerts are no longer sent to the Feishu group.'],
};
export const clearConsequence = (key, lang) => {
  const c = CONSEQ[key];
  const tail = lang === 'zh' ? '会回到启动配置的值；启动配置里没有就是未设置。' : 'It falls back to the startup config value; if there is none, it is unset.';
  return (c ? c[lang === 'zh' ? 0 : 1] + ' ' : '') + tail;
};
