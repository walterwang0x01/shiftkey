// 和服务端的约定：会话在 HttpOnly Cookie 里（脚本读不到），改动类请求带 X-CSRF-Token。
// 401 就去 /login。别的错误抛出 ApiError，message 是服务端给的中文原话。
let csrf = '';

export const setCsrf = (v) => { csrf = v; };

export class ApiError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function api(path, opts = {}) {
  const method = opts.method || 'GET';
  const init = { method, headers: {} };
  if (method !== 'GET') init.headers['X-CSRF-Token'] = csrf;
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const r = await fetch(path, init);
  if (r.status === 401) {
    location.href = '/login';
    throw new ApiError('需要登录', 401, 'unauthorized');
  }
  let data = null;
  if (r.status !== 204) {
    try { data = await r.json(); } catch (e) { data = null; }
  }
  if (!r.ok) throw new ApiError((data && data.message) || ('请求失败 ' + r.status), r.status, data && data.code);
  return data;
}

// 翻完带 next_cursor 的列表
export async function fetchAll(path, limit = 500) {
  const items = [];
  let cursor = '';
  do {
    const sep = path.includes('?') ? '&' : '?';
    const d = await api(path + sep + 'limit=' + limit + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''));
    items.push(...d.items);
    cursor = d.next_cursor || '';
  } while (cursor);
  return items;
}
