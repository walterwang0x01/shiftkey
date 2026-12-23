// 人员页点「现在借的号」跳到账号页并定位：把要找的号名放这里，账号页打开时取走（只在内存，不写浏览器存储）
let pending = '';
export const setFocus = (alias) => { pending = alias || ''; };
export const takeFocus = () => { const v = pending; pending = ''; return v; };
