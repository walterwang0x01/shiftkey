"""飞书客户端（池服务用）：OAuth 登录换身份、查人员、查停用状态、查群成员。

HTTP 层可注入：http(method, url, headers, body) -> (状态码, 已解析的 dict)。
测试用替身；默认实现用 urllib，带超时。不连真飞书时不会被调用。

接口依据飞书开放平台公开文档（路径和字段名按文档写，真实调通待 T26 实测）：
- 换用户令牌：POST /open-apis/authen/v2/oauth/token
  文档页「获取 user_access_token」(authen-v2 oauth token)。请求 grant_type=authorization_code、
  client_id、client_secret、code、redirect_uri；返回平铺的 access_token。待 T26 实测。
- 用户身份：GET /open-apis/authen/v1/user_info，头 Authorization: Bearer <user_access_token>。
  文档页「获取登录用户信息」。返回 data.name、data.open_id、data.union_id。待 T26 实测。
- 应用令牌：POST /open-apis/auth/v3/tenant_access_token/internal
  文档页「自建应用获取 tenant_access_token」。请求 app_id、app_secret；返回 tenant_access_token、expire。
- 通讯录用户：GET /open-apis/contact/v3/users/{user_id}?user_id_type=open_id
  文档页「获取单个用户信息」。返回 data.user.name、data.user.status.{is_frozen,is_resigned,
  is_activated,is_exited,is_unjoin}。待 T26 实测（权限名也待 T26）。
- 群成员：GET /open-apis/im/v1/chats/{chat_id}/members?member_id_type=open_id&page_size=&page_token=
  文档页「获取群成员列表」。返回 data.items[].member_id、data.has_more、data.page_token。待 T26 实测。

出错规则：网络错误、超时、非 2xx、返回 code 不为 0、字段缺失，一律抛 FeishuError。
绝不把「飞书出错」当成「人已停用」或「不在群里」。
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://open.feishu.cn"
DEFAULT_TIMEOUT = 10
MAX_PAGES = 200  # shortcut: 群成员最多翻 200 页，超出抛错而不是截断；群更大时再调


class FeishuError(Exception):
    """飞书调用失败（网络、超时、HTTP 错误、业务错误码、返回格式不对）。"""


def _urllib_http(timeout):
    def call(method, url, headers, body):
        data = None if body is None else json.dumps(body).encode("utf-8")
        h = dict(headers or {})
        if data is not None:
            h.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                status = resp.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            status = e.code
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            parsed = {}
        return status, parsed
    return call


class FeishuClient:
    def __init__(self, app_id, app_secret, redirect_uri="", http=None,
                 base_url=BASE_URL, timeout=DEFAULT_TIMEOUT, clock=time.time):
        self.app_id = app_id
        self.app_secret = app_secret
        self.redirect_uri = redirect_uri
        self.base_url = base_url.rstrip("/")
        self._http = http or _urllib_http(timeout)
        self._clock = clock
        self._tenant_token = None
        self._tenant_expire = 0.0

    # ---- 底层 ----
    def _call(self, method, path, headers=None, body=None, params=None):
        url = self.base_url + path
        if params:
            q = "&".join("%s=%s" % (k, urllib.parse.quote(str(v), safe=""))
                         for k, v in params.items() if v not in (None, ""))
            if q:
                url += "?" + q
        try:
            status, data = self._http(method, url, headers or {}, body)
        except FeishuError:
            raise
        except Exception as e:  # 超时、连接失败等，统一成 FeishuError
            raise FeishuError("feishu_unreachable: %s" % type(e).__name__) from e
        if not isinstance(data, dict):
            raise FeishuError("feishu_bad_response")
        if status < 200 or status >= 300:
            raise FeishuError("feishu_http_%s" % status)
        # v1/v3 接口用 code 表示成败；v2 oauth 失败时 code 也非 0
        if data.get("code", 0) != 0:
            raise FeishuError("feishu_code_%s" % data.get("code"))
        return data

    def _tenant_headers(self):
        now = self._clock()
        if not self._tenant_token or now >= self._tenant_expire:
            d = self._call("POST", "/open-apis/auth/v3/tenant_access_token/internal",
                           body={"app_id": self.app_id, "app_secret": self.app_secret})
            tok = d.get("tenant_access_token")
            if not tok:
                raise FeishuError("feishu_bad_response")
            # 提前 60 秒过期，避免用到临界令牌
            self._tenant_expire = now + max(int(d.get("expire", 0)) - 60, 0)
            self._tenant_token = tok
        return {"Authorization": "Bearer " + self._tenant_token}

    # ---- 登录 ----
    def exchange_code(self, code):
        """授权码换 user_access_token。返回令牌字符串。"""
        d = self._call("POST", "/open-apis/authen/v2/oauth/token", body={
            "grant_type": "authorization_code",
            "client_id": self.app_id,
            "client_secret": self.app_secret,
            "code": code,
            "redirect_uri": self.redirect_uri,
        })
        tok = d.get("access_token")
        if not tok:
            raise FeishuError("feishu_bad_response")
        return tok

    def get_login_identity(self, user_access_token):
        """用 user_access_token 取登录人身份：{open_id, name, union_id}。"""
        d = self._call("GET", "/open-apis/authen/v1/user_info",
                       headers={"Authorization": "Bearer " + user_access_token})
        info = d.get("data")
        if not isinstance(info, dict) or not info.get("open_id"):
            raise FeishuError("feishu_bad_response")
        return {"open_id": info["open_id"], "name": info.get("name", ""),
                "union_id": info.get("union_id", "")}

    def login_with_code(self, code):
        return self.get_login_identity(self.exchange_code(code))

    # ---- 通讯录 ----
    def get_user(self, open_id):
        """通讯录里的人：{open_id, name, disabled}。disabled 只在飞书明确返回停用状态时为真。"""
        d = self._call("GET", "/open-apis/contact/v3/users/" + urllib.parse.quote(open_id, safe=""),
                       headers=self._tenant_headers(), params={"user_id_type": "open_id"})
        user = (d.get("data") or {}).get("user")
        if not isinstance(user, dict):
            raise FeishuError("feishu_bad_response")
        status = user.get("status")
        if not isinstance(status, dict):
            # 没拿到状态就不知道，不能当成「停用」，也不能当成「正常」
            raise FeishuError("feishu_bad_response")
        # 被冻结、已离职、已退出算停用；未激活、未加入不算
        disabled = bool(status.get("is_frozen") or status.get("is_resigned")
                        or status.get("is_exited"))
        return {"open_id": open_id, "name": user.get("name", ""), "disabled": disabled}

    def is_user_disabled(self, open_id):
        return self.get_user(open_id)["disabled"]

    # ---- 群 ----
    def list_chat_members(self, chat_id):
        """群成员的 open_id 集合。翻完所有页；任何一页出错都抛错，不返回半截名单。"""
        members = set()
        token = ""
        for _ in range(MAX_PAGES):
            d = self._call("GET", "/open-apis/im/v1/chats/%s/members" % urllib.parse.quote(chat_id, safe=""),
                           headers=self._tenant_headers(),
                           params={"member_id_type": "open_id", "page_size": 100, "page_token": token})
            data = d.get("data")
            if not isinstance(data, dict) or not isinstance(data.get("items", []), list):
                raise FeishuError("feishu_bad_response")
            for it in data.get("items", []):
                mid = it.get("member_id") if isinstance(it, dict) else None
                if not mid:
                    raise FeishuError("feishu_bad_response")
                members.add(mid)
            if not data.get("has_more"):
                return members
            token = data.get("page_token") or ""
            if not token:
                raise FeishuError("feishu_bad_response")
        raise FeishuError("feishu_too_many_pages")

