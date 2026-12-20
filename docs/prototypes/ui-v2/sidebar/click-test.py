"""自动点一遍原型（无头 Chrome），打印每一步结果。"""
import pathlib
from playwright.sync_api import sync_playwright

url = (pathlib.Path(__file__).parent.resolve() / "index.html").as_uri()
res = []
def ok(name, cond):
    res.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name)

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    pg = b.new_page(viewport={"width": 1100, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.goto(url + "#w=400"); pg.reload(); pg.wait_for_timeout(300)

    # 主题切换
    bg1 = pg.evaluate("getComputedStyle(document.body).backgroundColor")
    pg.select_option("select[aria-label=主题]", "dark"); pg.wait_for_timeout(100)
    bg2 = pg.evaluate("getComputedStyle(document.body).backgroundColor")
    ok("亮暗切换改变背景", bg1 != bg2)
    pg.select_option("select[aria-label=主题]", "light")

    # 切换 + 确认框
    pg.click("[data-t='switch-备用一号-eu']")
    ok("点切换出现确认框", pg.locator("[data-modal=switch]").count() == 1)
    pg.click("[data-t=confirm]")
    pg.wait_for_timeout(200)
    ok("确认后出现提示条", pg.locator(".toast").count() == 1)
    ok("备用一号欧洲变成使用中", "使用中" in pg.locator("[data-cell='备用一号-eu']").inner_text())
    # 取消
    pg.click("[data-t=next-switch]"); pg.keyboard.press("Escape")
    ok("Esc 关闭确认框", pg.locator("[data-modal]").count() == 0)

    # ··· 菜单 -> 改名
    pg.click("[data-t='menu-备用二号']")
    ok("···菜单打开", pg.locator(".menu").count() == 1)
    pg.click("[data-t=mi-rename]")
    pg.fill(".modal input", "改名后")
    pg.click(".modal .btn.solid")
    ok("改名生效", pg.locator("[data-acc=改名后]").count() == 1)
    # 备注太长
    pg.click("[data-t='menu-改名后']"); pg.click("[data-t=mi-note]")
    pg.fill(".modal input", "x" * 35); pg.click(".modal .btn.solid")
    ok("备注超 30 字报错", "最多 30" in pg.locator(".modal").inner_text())
    pg.fill(".modal input", "新备注"); pg.click(".modal .btn.solid")
    ok("备注保存", pg.locator("[data-acc=改名后] [data-t=note-tag]").inner_text() == "新备注")
    # 曲线
    pg.click("[data-t='menu-改名后']"); pg.click("[data-t=mi-curve]")
    ok("曲线弹窗有 SVG 和表格", pg.locator(".modal svg.chart").count() == 1 and pg.locator(".modal table").count() == 1)
    pg.click(".modal .seg button:nth-child(2)"); ok("曲线切 30 天", pg.locator(".modal tbody tr").count() == 30)
    pg.keyboard.press("Escape")
    # 删除
    pg.click("[data-t='menu-旧号']") if pg.locator("[data-t='menu-旧号']").count() else None
    # 展开
    pg.click("[data-acc=工作号] .row-hit"); ok("展开账号详情", pg.locator("[data-acc=工作号] .details").count() == 1)
    # 隐藏账号
    pg.click("text=显示隐藏的"); ok("显示隐藏账号", pg.locator("[data-acc=旧号]").count() == 1)
    pg.click("[data-t='menu-旧号']"); pg.click("[data-t=mi-remove]"); pg.click("[data-t=confirm]")
    ok("删除备份", pg.locator("[data-acc=旧号]").count() == 0)
    # 过滤
    pg.click(".seg button:has-text('要处理')"); ok("过滤要处理", pg.locator("[data-acc]").count() == 2)
    pg.click(".seg button:has-text('全部')")
    pg.fill(".search", "corp"); ok("搜索", pg.locator("[data-acc]").count() == 1); pg.fill(".search", "")

    # 自动切换面板 + 拖动排序 + 勾选
    pg.click("[data-t=more]"); pg.click("[data-t=tool-auto]")
    ok("自动切换面板", pg.locator("[data-panel=auto]").count() == 1)
    first = pg.locator(".orow").first.get_attribute("data-order")
    pg.locator(".orow").nth(0).drag_to(pg.locator(".orow").nth(3))
    pg.wait_for_timeout(200)
    ok("拖动排序改变顺序", pg.locator(".orow").first.get_attribute("data-order") != first)
    k0 = pg.locator(".orow").nth(1).get_attribute("data-order")
    pg.locator(".orow").nth(1).locator("button[aria-label=上移]").click()
    ok("↑ 上移", pg.locator(".orow").first.get_attribute("data-order") == k0)
    chip = pg.locator(".orow").nth(2).locator(".chip", has_text="用到 100%")
    before = chip.get_attribute("aria-pressed"); chip.click()
    ok("用到 100% 可勾", chip.get_attribute("aria-pressed") != before)
    pg.fill("input[aria-label=固定用量线]", "abc"); pg.click("[data-panel=auto] .btn:has-text('保存')")
    ok("固定用量线错误提示", "固定用量线要是" in pg.locator("[data-panel=auto]").inner_text())
    pg.click("[data-t=auto-toggle]"); ok("关掉自动切换", pg.locator("[data-panel=auto] .pill:has-text('没打开')").count() == 1)
    pg.click("[data-t=tool-alerts]"); ok("提醒面板", pg.locator("[data-panel=alerts]").count() == 1)

    # 登录流程
    pg.click("[data-t=login-new]"); pg.click("[data-t=login-start]"); pg.wait_for_selector(".code")
    ok("登录出现验证码", pg.locator(".code").count() == 1)
    pg.click("text=假装登录成功"); pg.click(".modal .btn.solid")
    ok("登录后列表有新账号", pg.locator("[data-acc=新账号]").count() == 1)
    # 导入导出自检
    pg.click("[data-t=tool-export]"); pg.click(".modal .btn.solid"); ok("导出空密码报错", "不能为空" in pg.locator(".modal").inner_text())
    pg.fill(".modal input", "pw"); pg.click(".modal .btn.solid"); pg.wait_for_selector(".callout.ok"); ok("导出完成", True); pg.keyboard.press("Escape")
    pg.click("[data-t=more]") if False else None
    pg.click("[data-t=tool-diagnose]"); pg.wait_for_selector(".diag", timeout=4000); ok("自检出结果", pg.locator(".diag").count() == 4); pg.keyboard.press("Escape")
    ok("没有控制台错误", not errs)
    if errs: print(errs)

    # 没账号：备份失败提示；等待状态：切换会先弹 Crew 确认框
    pg.goto(url + "#state=empty&w=400"); pg.reload()
    pg.click("[data-t=tool-save]"); ok("没账号时备份给出失败提示", "没备份成" in pg.locator(".toast").inner_text())
    pg.goto(url + "#state=waiting&w=400"); pg.reload()
    pg.click("[data-t=next-switch]"); pg.click("[data-t=confirm]")
    ok("有任务在跑时弹 Crew 确认框", pg.locator("[data-modal=crew]").count() == 1)
    pg.click("[data-t=crew-force]"); ok("仍要切换后生效", pg.locator(".toast").count() == 1)
    b.close()

bad = [n for n, c in res if not c]
print("\n通过 %d / %d" % (len(res) - len(bad), len(res)), "失败：" + "、".join(bad) if bad else "")
