"""厂商适配器框架（模型网关 P1）。

每个厂商一个适配器类，统一接口：probe（验会话）/ quota（读额度）/ checkin（签到）/
chat（对话，P2 才接）。适配器只管「发请求、把结果翻译成统一形状」；
账号存取、状态机、事件都走 bridge_accounts。

端点真实性：目前三个厂商的端点都还没有在真机上验证过（WorkDaddy 逆向出的
creditSegments / 签到接口只给了响应形状，URL 以抓包为准）。所以每个适配器
带 `ENABLED = False` 开关：没验证前所有网络方法直接返回
{"ok": False, "why": "not_configured"}，绝不拿猜出来的 URL 真发请求。
验证端点后把 ENABLED 翻 True、填好 BASE/PATHS 即可，接口不变。

网络都走 urllib + 短超时 + 统一错误翻译：HTTPError 归 vendor_rejected，
URLError/超时归 network，其他异常归 broken；任何失败都不抛出到调用方。
"""
import json
import ssl
import urllib.error
import urllib.request

import i18n

TIMEOUT = 12


def _post_json(url, payload, headers=None):
    """POST JSON，返回 (status, body_dict)。网络类失败抛给上层翻译。"""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers=dict(headers or {},
                                              **{"Content-Type": "application/json"}))
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _get_json(url, headers=None):
    req = urllib.request.Request(url, headers=dict(headers or {}))
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _translate(exc):
    """异常 → 统一结果形状。调用方拿到的永远是 {"ok": bool, "why": ...}。"""
    if isinstance(exc, urllib.error.HTTPError):
        return {"ok": False, "why": "vendor_rejected", "code": exc.code}
    if isinstance(exc, (urllib.error.URLError, TimeoutError, OSError)):
        return {"ok": False, "why": "network"}
    return {"ok": False, "why": "broken"}


class Adapter:
    """适配器基类。子类填 NAME / DISPLAY / ENABLED / BASE / PATHS。"""

    NAME = ""
    ENABLED = False
    BASE = ""
    PATHS = {}

    def _url(self, key):
        return self.BASE + self.PATHS[key] if self.ENABLED else None

    def _guard(self):
        if not self.ENABLED:
            return {"ok": False, "why": "not_configured"}
        return None

    # ---- 统一接口 ----
    def probe(self, cred):
        """验证凭据是否还有效。返回 {"ok", "why", "identity"?}。"""
        raise NotImplementedError

    def quota(self, cred):
        """读额度。返回 {"ok", "why", "credits"?, "segments"?}。"""
        raise NotImplementedError

    def checkin(self, cred):
        """签到。返回 {"ok", "already"?, "detail"}。"""
        raise NotImplementedError

    def chat(self, cred, messages):
        """P2：对话/模型调用。P1 一律未支持。"""
        return {"ok": False, "why": "not_in_p1"}


class WorkBuddy(Adapter):
    """WorkBuddy（腾讯/CodeBuddy 体系）。凭据形状沿 WorkDaddy：
    {"accessToken", "refreshToken", "sessionState", "uid", "uin"}。"""

    NAME = "workbuddy"
    ENABLED = False          # 端点抓包验证后翻 True
    BASE = "https://workbuddy.example"      # 占位：以抓包为准
    PATHS = {"credit": "/api/credits", "checkin": "/api/checkin", "probe": "/api/me"}

    def probe(self, cred):
        guard = self._guard()
        if guard:
            return guard
        try:
            status, body = _get_json(
                self._url("probe"),
                {"Authorization": "Bearer " + cred.get("accessToken", "")})
            return {"ok": status == 200, "why": "" if status == 200 else "vendor_rejected",
                    "identity": body.get("nickname", "") if isinstance(body, dict) else ""}
        except Exception as exc:  # noqa: BLE001 统一翻译
            return _translate(exc)

    def quota(self, cred):
        guard = self._guard()
        if guard:
            return guard
        try:
            status, body = _get_json(
                self._url("credit"),
                {"Authorization": "Bearer " + cred.get("accessToken", "")})
            if status != 200:
                return {"ok": False, "why": "vendor_rejected", "code": status}
            segs = body.get("creditSegments", [])
            used = sum(s.get("used", 0) for s in segs)
            total = sum(s.get("total", 0) for s in segs)
            return {"ok": True, "why": "", "credits": {"used": used, "total": total},
                    "segments": segs}
        except Exception as exc:  # noqa: BLE001
            return _translate(exc)

    def checkin(self, cred):
        guard = self._guard()
        if guard:
            return guard
        try:
            status, body = _post_json(
                self._url("checkin"), {},
                {"Authorization": "Bearer " + cred.get("accessToken", "")})
            return {"ok": status == 200, "why": "" if status == 200 else "vendor_rejected",
                    "already": bool(body.get("already")) if isinstance(body, dict) else False,
                    "detail": ""}
        except Exception as exc:  # noqa: BLE001
            return _translate(exc)


class WorkBuddyAI(WorkBuddy):
    """WorkBuddy AI 桌面端。P1 先沿用 workbuddy 的端点骨架；本地服务地址待验证。"""

    NAME = "workbuddy-ai"
    BASE = "http://127.0.0.1:<local-port>"   # 占位：以本机服务实测为准


class Loomy(Adapter):
    """Loomy。端点未知，占位框架。"""

    NAME = "loomy"
    ENABLED = False
    BASE = "https://loomy.example"           # 占位
    PATHS = {"probe": "/api/me", "credit": "/api/credits", "checkin": "/api/checkin"}

    def probe(self, cred):
        guard = self._guard()
        if guard:
            return guard
        try:
            status, body = _get_json(
                self._url("probe"),
                {"Authorization": "Bearer " + cred.get("accessToken", "")})
            return {"ok": status == 200, "why": "" if status == 200 else "vendor_rejected"}
        except Exception as exc:  # noqa: BLE001
            return _translate(exc)

    def quota(self, cred):
        guard = self._guard()
        if guard:
            return guard
        try:
            status, body = _get_json(
                self._url("credit"),
                {"Authorization": "Bearer " + cred.get("accessToken", "")})
            return {"ok": status == 200, "why": "" if status == 200 else "vendor_rejected",
                    "credits": body if isinstance(body, dict) else {}}
        except Exception as exc:  # noqa: BLE001
            return _translate(exc)

    def checkin(self, cred):
        guard = self._guard()
        if guard:
            return guard
        try:
            status, _ = _post_json(
                self._url("checkin"), {},
                {"Authorization": "Bearer " + cred.get("accessToken", "")})
            return {"ok": status == 200, "why": "" if status == 200 else "vendor_rejected",
                    "already": False, "detail": ""}
        except Exception as exc:  # noqa: BLE001
            return _translate(exc)


REGISTRY = {a.NAME: a for a in (WorkBuddy(), WorkBuddyAI(), Loomy())}


def get_adapter(vendor):
    """按 vendor 名取适配器；未知厂商返回 None。"""
    return REGISTRY.get(vendor)


def vendor_names():
    return sorted(REGISTRY)


def run_for_account(aid, action, root=None):
    """取账号凭据 → 跑适配器动作 → 结果写回账号库。actions: probe/quota/checkin。

    返回统一形状 {"ok", "why", ...}；账号不存在返回 no_account。
    这是网关页和 MCP 工具的唯一入口（它们永远不直接碰凭据）。
    """
    import bridge_accounts as store

    accs = {a["id"]: a for a in store.list_accounts(root=root)}
    acc = accs.get(aid)
    if not acc:
        return {"ok": False, "why": "no_account"}
    adapter = get_adapter(acc["vendor"])
    if not adapter:
        return {"ok": False, "why": "vendor_unknown"}
    cred = store.get_credential(aid, root=root)
    if not cred:
        return {"ok": False, "why": "cred_missing"}
    if action == "probe":
        result = adapter.probe(cred)
    elif action == "quota":
        result = adapter.quota(cred)
    elif action == "checkin":
        result = adapter.checkin(cred)
    else:
        return {"ok": False, "why": "bad_action"}

    # 结果落库：probe/quota 影响状态与读数，checkin 记签到
    if action == "probe":
        if result.get("ok"):
            store.set_status(aid, "ready", root=root)
        elif result.get("why") in ("vendor_rejected", "cred_missing"):
            store.set_status(aid, "expired", result.get("why", ""), root=root)
    elif action == "quota" and result.get("ok") and result.get("credits"):
        store.record_quota(aid, result["credits"], root=root)
    elif action == "checkin":
        store.record_checkin(aid, result.get("ok", False), result.get("detail", ""),
                             extra={"already": result.get("already", False)} if result.get("already") else None,
                             root=root)
    return result


def why_text(why):
    """给界面/MCP 的统一错误翻译。why 是封闭集合（见 i18n 的 bridge.why_* 词条），
    未知值一律按 broken 处理，不暴露内部异常细节。"""
    key = "bridge.why_" + str(why)
    if i18n.t(key) == key:          # 键不存在时 t() 原样返回键名
        return i18n.t("bridge.why_broken")
    return i18n.t(key)
