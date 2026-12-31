"""池服务配置。

来源（后者盖前者）：代码默认值 -> JSON 配置文件 -> 环境变量 POOL_<大写名>。
可在线调的项（TUNABLE）另有一层：数据库 config 表（T12 的接口读写），用 get / set_value 读写，
值在表里存 JSON 文本。其余项只在启动时读一次。
密钥类字段（飞书应用密钥、告警机器人地址）不进 repr，也不进日志。
飞书参数、公网地址、告警机器人地址还可以在管理网页「敏感参数」页设置（sensitive.py），
那里设的值加密存库，服务启动和保存时写进 Config，优先于上面几层。
"""
from __future__ import annotations

import dataclasses
import json
import os
from dataclasses import dataclass, field

POOL_VERSION = "0.1.0"


@dataclass
class Config:
    # ---- 路径和监听 ----
    data_dir: str = "/var/lib/shiftkey-pool"
    db_path: str = ""        # 空 = <data_dir>/pool.db
    key_path: str = ""       # 空 = <data_dir>/pool.key（0600，只在 init 生成）
    host: str = "0.0.0.0"
    port: int = 8443
    cert_file: str = ""      # HTTPS 证书和私钥，serve 必须配
    key_file: str = ""
    max_body_bytes: int = 64 * 1024
    web_session_secs: int = 8 * 3600
    # ---- 可在线调的项（v8 第 6、7、8 节）----
    pool_switch_at: float = 9500.0      # 已用到这条线，续租时返回「请换号」
    pool_stop_at: float = 10000.0       # 到这条线停借
    pool_max_users: int = 3             # 一个号同时在用设备数上限（所有区域合计）
    pool_spread: int = 1                # 新借/换号时按剩余额度分散设备
    pool_rebalance: int = 0             # 续租时主动迁移以均衡设备，默认关闭
    pool_cross_region: int = 0          # 设备所在区域没号可借时借另一个区域有额度的格子，默认关闭
    lease_ttl_secs: int = 7200          # 租约 2 小时
    grace_secs: int = 1800              # 到期后宽限 30 分钟才放名额
    alert_pool_low_threshold: int = 3   # 可借号少于这个数告警（alerts.py 读）
    alert_recon_ratio: float = 0.3      # 近 7 天对账差额占已用增量超过这个比例告警
    alert_offline_secs: int = 7200      # 持有租约的设备这么久没续租告警
    idle_review_days: int = 30          # 多少天没人借进复核名单
    revoked_device_keep_days: int = 90  # 设备吊销满这么多天，每天一次的清理任务自动删记录（软删除，用量保留）
    quota_read_secs: int = 3600         # 号池自己读每个号额度的间隔（jobs_quota 读，启动时读一次）
    # ---- 令牌模式（号池集中刷新 / 设备令牌模式，token_mode.py）----
    token_mode: str = "central"         # 令牌模式全局默认：central 号池集中刷新 / device 设备令牌模式
    device_fail_devices: int = 2        # 设备令牌模式：窗口内这么多台不同设备都报登录失效才标「需重新登录」
    device_fail_window_secs: int = 3600  # 上面那个窗口（秒）
    # ---- Key 账号池（ksk_ API Key，默认全部关闭，与旧登录账号并存）----
    keypool_enabled: int = 0
    keypool_switch_pct: int = 85
    keypool_stop_pct: int = 95
    keypool_lease_ttl: int = 1800
    keypool_renew_secs: int = 300
    keypool_grace_secs: int = 300
    keypool_spike_per_hour: float = 200.0   # 单 Key 滚动 1 小时自报用量熔断阈值（0=关闭）
    keypool_quota_fail_n: int = 3
    keypool_cooldown_secs: int = 600
    keypool_node_reserve: float = 50.0
    keypool_resume_across_keys: int = 0
    keypool_max_lease_secs: int = 14400
    keypool_low_threshold: int = 2
    keypool_quota_read: int = 0            # 用 Key 读控制面额度的开关，B00 T5 验证前默认 0
    keypool_require_models_known: int = 0  # 1=模型列表未知的 Key 不借给指定模型任务
    keypool_models_probe_secs: int = 86400  # Key 模型列表自动检测间隔（秒，0=关闭）；用本机 kiro-cli --list-models
    keypool_kiro_cli: str = ""            # kiro-cli 路径；空 = PATH 里找
    # ---- 二期：节奏控制与行为异常告警（默认关闭）----
    keypool_min_interval_secs: float = 0.0   # 同一 Key 两次非粘性租约最小间隔（0=关闭）
    keypool_start_jitter_secs: float = 0.0   # 租约下发后客户端启动前随机等待上限（0=关闭）
    keypool_model_preferences: str = ""      # JSON：请求模型 -> 有序备选模型列表
    keypool_egress_max_ips: int = 0          # 窗口内同一 Key 最多允许的出口 IP 数（0=关闭告警）
    keypool_egress_window_secs: int = 86400
    keypool_quiet_start_hour: int = 1        # 安静时段开始小时（按 keypool_utc_offset_hours 本地时间）
    keypool_quiet_end_hour: int = 6
    keypool_quiet_share_pct: int = 0         # 安静时段调用占比阈值（0=关闭告警）
    keypool_quiet_min_leases: int = 10       # 统计安静时段占比所需的最少租约数
    keypool_utc_offset_hours: int = 8
    # ---- 外部服务（T04 T05 T10 T11 读；密钥类放环境变量）----
    public_url: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: str = field(default="", repr=False)
    feishu_admin_group: str = ""
    feishu_viewer_group: str = ""
    alert_webhook: str = field(default="", repr=False)
    # 配置文件里不认识的键放这里，不报错
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.db_path:
            self.db_path = os.path.join(self.data_dir, "pool.db")
        if not self.key_path:
            self.key_path = os.path.join(self.data_dir, "pool.key")

    def validate(self) -> None:
        if not (0 < self.pool_switch_at < self.pool_stop_at):
            raise ValueError("pool_switch_at 必须大于 0 且小于 pool_stop_at")
        if self.pool_max_users < 1:
            raise ValueError("pool_max_users 至少为 1")
        if self.pool_spread not in (0, 1) or self.pool_rebalance not in (0, 1) or self.pool_cross_region not in (0, 1):
            raise ValueError("pool_spread、pool_rebalance 和 pool_cross_region 只能是 0 或 1")
        if self.lease_ttl_secs <= 0 or self.grace_secs < 0:
            raise ValueError("lease_ttl_secs 要大于 0，grace_secs 不能为负")
        if self.quota_read_secs < 60:
            raise ValueError("quota_read_secs 至少 60")
        if self.token_mode not in ("central", "device"):
            raise ValueError("token_mode 只能是 central 或 device")
        if self.device_fail_devices < 1 or self.device_fail_window_secs < 60:
            raise ValueError("device_fail_devices 至少为 1，device_fail_window_secs 至少 60")
        if not (0 <= self.port <= 65535):
            raise ValueError("port 超出范围")
        if self.keypool_enabled not in (0, 1) or self.keypool_resume_across_keys not in (0, 1) \
                or self.keypool_quota_read not in (0, 1) or self.keypool_require_models_known not in (0, 1):
            raise ValueError("keypool_* 开关只能是 0 或 1")
        if not (1 <= self.keypool_switch_pct < self.keypool_stop_pct <= 100):
            raise ValueError("需满足 1 <= keypool_switch_pct < keypool_stop_pct <= 100")
        if min(self.keypool_lease_ttl, self.keypool_renew_secs, self.keypool_quota_fail_n,
               self.keypool_max_lease_secs, self.keypool_low_threshold) < 1:
            raise ValueError("keypool_* 周期与阈值必须为正整数")
        if self.keypool_renew_secs >= self.keypool_lease_ttl:
            raise ValueError("keypool_renew_secs 必须小于 keypool_lease_ttl")
        if min(self.keypool_grace_secs, self.keypool_cooldown_secs, self.keypool_node_reserve,
               self.keypool_spike_per_hour, self.keypool_min_interval_secs, self.keypool_start_jitter_secs) < 0:
            raise ValueError("keypool_* 宽限/冷却/预留/小时阈值/间隔/抖动不能为负")
        if self.keypool_models_probe_secs < 0:
            raise ValueError("keypool_models_probe_secs 不能为负")
        if min(self.keypool_egress_max_ips, self.keypool_egress_window_secs, self.keypool_quiet_start_hour,
               self.keypool_quiet_end_hour, self.keypool_quiet_share_pct, self.keypool_quiet_min_leases) < 0:
            raise ValueError("keypool_* 出口 IP 与时段告警参数不能为负")
        if self.keypool_quiet_start_hour > 23 or self.keypool_quiet_end_hour > 23 or self.keypool_quiet_share_pct > 100:
            raise ValueError("keypool_quiet_* 小时需在 0~23、占比需在 0~100")
        if not (-12 <= self.keypool_utc_offset_hours <= 14):
            raise ValueError("keypool_utc_offset_hours 需在 -12~14")


TUNABLE = ("pool_switch_at", "pool_stop_at", "pool_max_users", "pool_spread", "pool_rebalance", "pool_cross_region", "lease_ttl_secs", "grace_secs",
           "alert_pool_low_threshold", "alert_recon_ratio", "alert_offline_secs",
           "idle_review_days", "revoked_device_keep_days", "token_mode", "device_fail_devices", "device_fail_window_secs",
           "keypool_enabled", "keypool_switch_pct", "keypool_stop_pct", "keypool_lease_ttl", "keypool_renew_secs",
           "keypool_grace_secs", "keypool_spike_per_hour", "keypool_quota_fail_n", "keypool_cooldown_secs",
           "keypool_node_reserve", "keypool_resume_across_keys", "keypool_max_lease_secs", "keypool_low_threshold",
           "keypool_quota_read", "keypool_require_models_known",
           "keypool_min_interval_secs", "keypool_start_jitter_secs", "keypool_model_preferences",
           "keypool_models_probe_secs",
           "keypool_egress_max_ips", "keypool_egress_window_secs", "keypool_quiet_start_hour",
           "keypool_quiet_end_hour", "keypool_quiet_share_pct", "keypool_quiet_min_leases",
           "keypool_utc_offset_hours")

_FIELDS = {f.name: f for f in dataclasses.fields(Config) if f.name != "extra"}
_DEFAULTS = Config()


def _coerce(name: str, raw):
    kind = type(getattr(_DEFAULTS, name))
    if kind is bool:
        return raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "yes", "on")
    if kind is int:
        return int(float(raw))
    if kind is float:
        return float(raw)
    return str(raw)


def load(config_file: str | None = None, env=None, overrides: dict | None = None) -> Config:
    """默认值 -> JSON 文件 -> 环境变量 -> overrides（测试用）。"""
    env = os.environ if env is None else env
    data: dict = {}
    if config_file:
        with open(config_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("配置文件必须是 JSON 对象")
    known = {k: _coerce(k, v) for k, v in data.items() if k in _FIELDS}
    extra = {k: v for k, v in data.items() if k not in _FIELDS}
    for name in _FIELDS:
        v = env.get("POOL_" + name.upper())
        if v not in (None, ""):
            known[name] = _coerce(name, v)
    for k, v in (overrides or {}).items():
        known[k] = _coerce(k, v)
    cfg = Config(extra=extra, **known)
    cfg.validate()
    return cfg


def get(conn, cfg: Config, name: str):
    """读一个配置项：可调项先看 config 表，没有就用启动配置。"""
    if name in TUNABLE:
        row = conn.execute("SELECT value FROM config WHERE key=?", (name,)).fetchone()
        if row is not None:
            return _coerce(name, json.loads(row[0]))
    return getattr(cfg, name)


def set_value(conn, name: str, value) -> None:
    """写一个可调项到 config 表（不校验大小关系，校验是 T12 的事）。"""
    if name not in TUNABLE:
        raise KeyError(name)
    conn.execute("INSERT INTO config(key, value) VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (name, json.dumps(_coerce(name, value))))


def snapshot(conn, cfg: Config) -> dict:
    return {n: get(conn, cfg, n) for n in TUNABLE}
