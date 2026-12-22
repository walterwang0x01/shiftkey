"""页签图标和标题：登录页标题、图标文件由 /web/ 提供、管理页入口引用的图标都存在。"""
import re
import unittest

import _support  # noqa: F401  整进程防护
import test_poolsvc_local_login as LL


class TabIconTest(LL.LoginCase):
    def test_login_page_title_and_icons(self):
        zh = self.req("GET", "/login").body.decode()
        self.assertIn("<title>登录 · ShiftKey 号池</title>", zh)
        self.assertIn("<title>Sign in · ShiftKey Pool</title>", self.req("GET", "/login?lang=en").body.decode())
        for href in re.findall(r'rel="(?:icon|apple-touch-icon)"[^>]*href="([^"]+)"', zh):
            self.assertEqual(self.req("GET", href).status, 200, href)
        self.assertEqual(len(re.findall(r'href="/web/[^"]*(?:svg|png)"', zh)), 3)

    def test_icon_files_served_with_types(self):
        svg = self.req("GET", "/web/favicon.svg")
        self.assertEqual((svg.status, svg.content_type), (200, "image/svg+xml"))
        for name in ("favicon-32.png", "icon-192.png", "apple-touch-icon.png"):
            r = self.req("GET", "/web/" + name)
            self.assertEqual((r.status, r.content_type), (200, "image/png"), name)
            self.assertEqual(r.body[:8], b"\x89PNG\r\n\x1a\n")

    def test_index_links_exist(self):
        html = routes_html()
        links = re.findall(r'<link rel="(?:icon|apple-touch-icon)"[^>]*href="([^"]+)"', html)
        self.assertEqual(len(links), 4)
        for href in links:
            self.assertEqual(self.req("GET", href).status, 200, href)


def routes_html():
    import os
    from poolsvc import routes_web_a
    with open(os.path.join(routes_web_a.DIST_DIR, "index.html"), encoding="utf-8") as f:
        return f.read()


if __name__ == "__main__":
    unittest.main()
