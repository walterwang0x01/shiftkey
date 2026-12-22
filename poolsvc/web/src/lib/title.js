// 页签标题：「页面名 · ShiftKey 号池」，有未读告警时前面加「(N) 」。纯函数，node --test 能直接跑。
export function docTitle(pageName, unread, lang) {
  const brand = lang === 'zh' ? 'ShiftKey 号池' : 'ShiftKey Pool';
  const n = Number(unread) > 0 ? '(' + Math.floor(Number(unread)) + ') ' : '';
  return n + (pageName ? pageName + ' · ' : '') + brand;
}
