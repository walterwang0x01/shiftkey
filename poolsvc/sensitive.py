"""敏感参数：在管理网页里单独配置，不进仓库、不进环境变量文件。

能配的项见 KEYS。值用 pool.key（AES-256-GCM）加密后存进 sensitive_config 表，aad 绑到项名，
换到别的行解不开。SECRET 里的项（飞书应用密钥、告警机器人地址）任何接口都不返回原文，
只报「已设置」；其余项（地址、应用 ID、群 ID）返回原值，方便核对。

生效顺序：网页里设过的值 > 启动配置（JSON 配置文件、环境变量 POOL_<大写名>）。
网页里清除一项，就回到启动配置的值。改动当场写进 app.cfg，不用重启；
飞书客户端缓存会丢掉，下次用时按新值重建。

万一网页登录被错误的飞书参数挡住：在服务器上运行
    python3 -m poolsvc.main clear-sensitive [--name 项名]
清掉网页里设的值，再重启服务。
"""
from __future__ import annotations

from . import crypto

KEYS = ("public_url", "feishu_app_id", "feishu_app_secret", "feishu_admin_group",
        "feishu_viewer_group", "alert_webhook")
SECRET = ("feishu_app_secret", "alert_webhook")
HTTPS_ONLY = ("public_url", "alert_webhook")
MAX_LEN = 2048
_FEISHU_KEYS = ("public_url", "feishu_app_id", "feishu_app_secret")

_DDL = """
CREATE TABLE IF NOT EXISTS sensitive_config (
  key TEXT PRIMARY KEY,
  cipher BLOB NOT NULL,                   -- 值的密文，绝不存明文
  updated_at REAL NOT NULL,
  updated_by TEXT NOT NULL DEFAULT ''
)
"""


def _aad(name: str) -> bytes:
    return b"sensitive-config:" + name.encode("utf-8")


def ensure_table(conn) -> None:
    """旧库没有这张表：serve 不跑 init，所以每次读写前补建。可重复调用。
    用 execute 不用 executescript：后者会先提交调用方正开着的事务。"""
    conn.execute(_DDL)


def check(name: str, value) -> str:
    """校验并返回要存的值（去掉首尾空白）。不合格抛 ValueError，消息里不带值。"""
    if name not in KEYS:
        raise ValueError("%s 不是可配置的敏感参数" % name)
    if not isinstance(value, str):
        raise ValueError("%s 必须是字符串" % name)
    value = value.strip()
    if not value:
        raise ValueError("%s 不能为空；要回到启动配置请用清除" % name)
    if len(value) > MAX_LEN:
        raise ValueError("%s 太长（最多 %d 个字符）" % (name, MAX_LEN))
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("%s 不能含换行或控制字符" % name)
    if name in HTTPS_ONLY and not value.lower().startswith("https://"):
        raise ValueError("%s 必须以 https:// 开头" % name)
    return value


def stored(conn, key: bytes) -> dict:
    """返回 {项名: {"value": 明文, "updated_at": 秒, "updated_by": 人员 id}}。只给服务内部用。"""
    ensure_table(conn)
    out = {}
    for name, cipher, at, by in conn.execute(
            "SELECT key, cipher, updated_at, updated_by FROM sensitive_config"):
        if name in KEYS:
            out[name] = {"value": crypto.decrypt(key, cipher, _aad(name)).decode("utf-8"),
                         "updated_at": at, "updated_by": by}
    return out


def put(conn, key: bytes, name: str, value: str, *, now: float, by: str = "") -> None:
    ensure_table(conn)
    conn.execute(
        "INSERT INTO sensitive_config(key, cipher, updated_at, updated_by) VALUES(?,?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET cipher=excluded.cipher, updated_at=excluded.updated_at, "
        "updated_by=excluded.updated_by",
        (name, crypto.encrypt(key, value, _aad(name)), now, by))


def clear(conn, name: str | None = None) -> int:
    """删掉网页里设的值（name 为空就全删）。返回删了几项。"""
    ensure_table(conn)
    if name is None:
        return conn.execute("DELETE FROM sensitive_config").rowcount
    return conn.execute("DELETE FROM sensitive_config WHERE key=?", (name,)).rowcount


def base_values(app) -> dict:
    """启动配置里的值（第一次调用时从 app.cfg 记下来，之后不变）。清除时回到它。"""
    base = getattr(app, "_sensitive_base", None)
    if base is None:
        base = {k: getattr(app.cfg, k) for k in KEYS}
        app._sensitive_base = base
    return base


def apply(app, conn=None) -> None:
    """把库里的值写进 app.cfg，没设的项用启动配置的值。飞书相关项变了就丢掉飞书客户端缓存。"""
    from .feishu_client import FeishuClient
    base = base_values(app)
    own = conn is None
    conn = app.open_conn() if own else conn
    try:
        values = stored(conn, app.key)
    finally:
        if own:
            conn.close()
    changed = False
    for k in KEYS:
        new = values[k]["value"] if k in values else base[k]
        if getattr(app.cfg, k) != new:
            setattr(app.cfg, k, new)
            changed = changed or k in _FEISHU_KEYS
    if changed and isinstance(app.services.get("feishu"), FeishuClient):
        app.services.pop("feishu", None)      # 测试放的替身不动
