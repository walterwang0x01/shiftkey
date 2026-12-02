"""两种「区域」，不要混：

- 登录区域：公司登录系统（IAM Identity Center）所在的区域，`kiro-cli login --region`
  要它，存在 state 表的 auth.idc.region。一家公司固定一个，「登录新账号」时才用到。
- Kiro 区域：Kiro 配置和额度所在的区域，写在 Kiro 配置的 ARN 里
  （arn:aws:codewhisperer:<区域>:…）。同一个账号可以有好几个，各算各的额度，
  用 `profile_picker` 在页面里切换。
"""
from __future__ import annotations

import re

import i18n

# 常用登录区域，前端做下拉候选；用户也可以选「其他」手输
REGIONS = ("us-east-1", "eu-central-1", "ap-southeast-1", "us-west-2")

# us-east-1 / eu-central-1 / ap-southeast-1 / us-gov-west-1 这类形状
REGION_RE = re.compile(r"^[a-z]{2}(-[a-z]+)+-[0-9]{1,2}$")

# 区域名前缀 -> 地名文案键。Kiro 目前只有美国、欧洲，其余留着以防以后加
_AREAS = (
    ("us-", "region.us"), ("eu-", "region.eu"), ("ap-", "region.ap"), ("ca-", "region.ca"),
    ("sa-", "region.sa"), ("me-", "region.me"), ("af-", "region.af"), ("il-", "region.il"),
    ("mx-", "region.mx"),
)


def normalize(value):
    """去空白、转小写；不像区域名就返回空串。"""
    text = (value or "").strip().lower()
    if not text or len(text) > 32 or not REGION_RE.match(text):
        return ""
    return text


def is_known(value):
    return normalize(value) in REGIONS


def kiro_label(region):
    """给人看的 Kiro 区域名，如「美国 us-east-1」。不像区域名返回空串。"""
    code = normalize(region)
    if not code:
        return ""
    for prefix, key in _AREAS:
        if code.startswith(prefix):
            return f"{i18n.t(key)} {code}"
    return code
