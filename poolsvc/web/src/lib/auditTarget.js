// 审计页「对象」列：优先显示账号名/设备名/人员名，编号放悬停提示；对象为空的按动作写明对象。
const EMPTY = {
  account_read_quota: ['全部账号', 'All accounts'],
  account_skex_import: ['批量导入的账号文件', 'Imported account file'],
  server_register_locked: ['服务器接入', 'Server enrollment'],
};

export function targetText(row, lang) {
  const zh = lang === 'zh';
  if (row.target_name) return { text: row.target_name, tip: row.target || '' };
  if (row.target) return { text: row.target, tip: '' };
  const e = EMPTY[row.action];
  return { text: e ? e[zh ? 0 : 1] : (zh ? '无具体对象' : 'No specific target'), tip: '' };
}
