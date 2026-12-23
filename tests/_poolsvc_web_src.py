"""号池管理页前端源码（poolsvc/web/src）的测试公用件。

旧页面是 poolsvc/web/pages/*.js，测试直接读它们的源码。现在页面是 React + Ant Design，源码在 poolsvc/web/src/，
打包产物在 poolsvc/web/dist/（随仓库提交）。这里只给「读自己的源码」用：产物和第三方包（node_modules）一律不扫，
否则 React、antd、echarts 里一定有 innerHTML、eval 之类，扫出来全是噪音，真问题反而看不见。
"""
from __future__ import annotations

import os
import re

import _poolsvc_support as S

WEB = os.path.join(S.ROOT, "poolsvc", "web")
SRC = os.path.join(WEB, "src")
PAGES = os.path.join(SRC, "pages")
DIST = os.path.join(WEB, "dist")

# 页面脚本里不能出现的写法：往页面塞原始 HTML、动态执行代码、把会话或令牌放进浏览器能读的存储
RAW_HTML = ("innerHTML", "outerHTML", "insertAdjacentHTML", "dangerouslySetInnerHTML", "document.write", "eval(", "new Function(")
BROWSER_STORAGE = ("localStorage", "sessionStorage", "document.cookie")
# 令牌字段名：接口不返回，页面也不该出现。csrf_token 是防跨站用的，不是登录令牌，允许。
TOKEN_FIELDS = ("device_token", "access_token", "refresh_token", "token_cipher", "token_hash", "credential", "data_b64",
                "pool_session", "authorization", "bearer")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def page(name: str) -> str:
    """src/pages/<name>.jsx 的源码。"""
    return read(os.path.join(PAGES, name + ".jsx"))


def src(rel: str) -> str:
    """src/ 下某个文件的源码，rel 用 / 分隔。"""
    return read(os.path.join(SRC, *rel.split("/")))


def own_source_files() -> list[str]:
    """自己写的前端源码：src/ 下全部，加上入口 index.html、vite.config.js、public/ 下的样式。不含 dist 和 node_modules。"""
    out = []
    for d, _dirs, files in os.walk(SRC):
        out += [os.path.join(d, f) for f in files if f.endswith((".js", ".jsx", ".css", ".html"))]
    out += [os.path.join(WEB, "index.html"), os.path.join(WEB, "vite.config.js")]
    pub = os.path.join(WEB, "public")
    if os.path.isdir(pub):
        out += [os.path.join(pub, f) for f in os.listdir(pub) if not f.endswith(".png")]   # 图标 PNG 不是文本
    return sorted(p for p in out if os.path.isfile(p))


def hits(text: str, words, ignore_case: bool = False) -> list[str]:
    low = text.lower() if ignore_case else text
    return [w for w in words if (w.lower() if ignore_case else w) in low]


def dist_assets() -> list[str]:
    """dist/index.html 里引用的、以 /web/ 开头的文件（相对 dist 的路径）。"""
    html = read(os.path.join(DIST, "index.html"))
    return sorted(set(re.findall(r'(?:src|href)="/web/([^"]+)"', html)))
