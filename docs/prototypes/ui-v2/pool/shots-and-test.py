# 开发用：无头浏览器点一遍主要按钮并截图。用法：python shots-and-test.py
import sys, os
from playwright.sync_api import sync_playwright
B = 'http://127.0.0.1:18550/'
S = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shots')
os.makedirs(S, exist_ok=True)
errs = []
fails = []

def ok(name, cond):
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond: fails.append(name)

with sync_playwright() as p:
    b = p.chromium.launch(channel='msedge') if '--edge' in sys.argv else p.chromium.launch()
    def page(w=1440, h=900, q='?auth=1'):
        c = b.new_context(viewport={'width': w, 'height': h}, accept_downloads=True)
        pg = c.new_page()
        pg.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        pg.on('pageerror', lambda e: errs.append(str(e)))
        return pg
    pg = page()
    # ---- 登录
    pg.goto(B + '?x=1#/login'); pg.wait_for_timeout(600)
    pg.screenshot(path=S + '/01-login.png')
    pg.fill('#username', 'admin'); pg.fill('#password', 'wrong'); pg.click('button[type=submit]'); pg.wait_for_timeout(1200)
    ok('login wrong shows error', pg.locator('.ant-alert-error').count() == 1)
    pg.fill('#password', 'Demo-Admin-2026!'); pg.click('button[type=submit]'); pg.wait_for_timeout(2000)
    ok('login ok -> overview', 'Overview' in pg.title() or pg.locator('.ant-menu-item-selected').count() == 1)
    names = [('overview', '02-overview'), ('accounts', '03-accounts'), ('people', '04-people'), ('servers', '05-servers'),
             ('device-settings', '06-device-settings'), ('reports', '07-reports'), ('audit', '08-audit'), ('sensitive', '09-sensitive'), ('password', '10-password')]
    for r, f in names:
        pg.goto(B + '#/' + r); pg.wait_for_timeout(1900)
        ok('page ' + r + ' has content', pg.locator('h4').count() >= 1 and pg.locator('.ant-skeleton').count() == 0)
        pg.screenshot(path=S + '/' + f + '.png', full_page=True)

    # ---- 总览：忽略告警
    pg.goto(B + '#/overview'); pg.wait_for_timeout(1500)
    n0 = pg.locator('.ant-table-tbody tr.ant-table-row').count()
    pg.locator('button:has-text("忽略")').first.click(); pg.wait_for_timeout(500)
    ok('overview dismiss alert', pg.locator('.ant-table-tbody tr.ant-table-row').count() == n0 - 1)

    # ---- 账号
    pg.goto(B + '#/accounts'); pg.wait_for_timeout(1500)
    ok('accounts rows 8 (page size)', pg.locator('.ant-table-tbody > tr.ant-table-row').count() == 8)
    pg.fill('input[placeholder="搜索账号名"]', 'pool-03'); pg.wait_for_timeout(300)
    ok('accounts search', pg.locator('.ant-table-tbody > tr.ant-table-row').count() == 1)
    pg.locator('.ant-table-row-expand-icon').first.click(); pg.wait_for_timeout(800)
    pg.locator('button:has-text("收回")').first.click(); pg.wait_for_timeout(300)
    pg.locator('.ant-popconfirm button.ant-btn-primary').click(); pg.wait_for_timeout(600)
    ok('force reclaim toast', pg.locator('.ant-message-success').count() >= 1)
    pg.fill('input[placeholder="搜索账号名"]', ''); pg.wait_for_timeout(300)
    pg.locator('.ant-select').nth(0).click(); pg.locator('.ant-select-item-option:has-text("需重新登录")').click(); pg.wait_for_timeout(300)
    ok('accounts filter relogin', pg.locator('.ant-table-tbody > tr.ant-table-row').count() == 1)
    pg.locator('.ant-table-tbody button[aria-label=more]').first.click(); pg.locator('.ant-dropdown-menu-item:has-text("重新登录")').click(); pg.wait_for_timeout(500)
    pg.locator('.ant-modal button:has-text("开始登录")').click(); pg.wait_for_timeout(300)
    pg.locator('.ant-modal button:has-text("我已授权")').click(); pg.wait_for_timeout(1500)
    pg.screenshot(path=S + '/_tmp.png')
    ok('relogin done -> no relogin rows', pg.locator('.ant-table-tbody > tr.ant-table-row').count() == 0)
    pg.locator('.ant-select').nth(0).click(); pg.locator('.ant-select-item-option:has-text("全部状态")').click(); pg.wait_for_timeout(300)
    # 批量选 + 导出
    pg.locator('.ant-table-thead input[type=checkbox]').check(); pg.wait_for_timeout(300)
    ok('bulk bar shows', pg.locator('.ant-alert-info:has-text("已选")').count() == 1)
    with pg.expect_download() as dl:
        pg.locator('.ant-alert-info button:has-text("导出所选")').click()
    ok('export accounts csv', dl.value.suggested_filename == 'accounts.csv')
    pg.locator('.ant-alert-info button:has-text("取消选择")').click()
    # 移出：要输入账号名
    pg.locator('.ant-table-tbody button[aria-label=more]').last.click(); pg.locator('.ant-dropdown-menu-item:has-text("移出号池")').click(); pg.wait_for_timeout(400)
    ok('remove needs typing', pg.locator('.ant-modal button.ant-btn-dangerous:visible').is_disabled())
    alias = pg.locator('.ant-modal code:visible').inner_text()
    pg.locator('.ant-modal input:visible').fill(alias); pg.locator('.ant-modal button.ant-btn-dangerous:visible').click(); pg.wait_for_timeout(600)
    ok('remove ok', pg.locator('.ant-message-success').count() >= 1); pg.wait_for_timeout(1000)
    # 改标签
    pg.locator('.ant-table-tbody button[aria-label=more]').first.click(); pg.locator('.ant-dropdown-menu-item:has-text("改标签")').click(); pg.wait_for_timeout(400)
    pg.locator('.ant-modal .ant-select input:visible').fill('新标签'); pg.keyboard.press('Enter'); pg.locator('.ant-modal-title:visible').click(); pg.locator('.ant-modal-footer button.ant-btn-primary:visible').click(); pg.wait_for_timeout(500)
    ok('labels saved', pg.locator('.ant-tag:has-text("新标签")').count() >= 1)
    # 入池
    pg.locator('button:has-text("入池新账号")').click(); pg.wait_for_timeout(400)
    ok('add modal', pg.locator('.ant-modal:visible').count() == 1); pg.keyboard.press('Escape'); pg.wait_for_timeout(400)

    # ---- 人员
    pg.goto(B + '#/people'); pg.wait_for_timeout(1500)
    pg.locator('.ant-table-tbody button[aria-label=more]').first.click(); pg.locator('.ant-dropdown-menu-item:has-text("设置")').click(); pg.wait_for_timeout(600)
    ok('drawer opens', pg.locator('.ant-drawer-open').count() == 1)
    pg.screenshot(path=S + '/_drawer.png')
    pg.locator('.ant-drawer-open .ant-drawer-extra .ant-btn-primary').click(); pg.wait_for_timeout(600)
    ok('drawer save toast', pg.locator('.ant-message-success').count() >= 1)
    pg.locator('.ant-table-tbody button[aria-label=more]').first.click(); pg.locator('.ant-dropdown-menu-item:has-text("吊销设备")').click(); pg.wait_for_timeout(400)
    ok('revoke disabled until typed', pg.locator('.ant-modal button.ant-btn-dangerous:visible').is_disabled())
    pg.keyboard.press('Escape'); pg.wait_for_timeout(300)
    pg.locator('.ant-segmented-item:has-text("已吊销")').click(); pg.wait_for_timeout(300)
    ok('people revoked filter', pg.locator('.ant-table-tbody > tr.ant-table-row').count() == 1)

    # ---- 服务器
    pg.goto(B + '#/servers'); pg.wait_for_timeout(1500)
    pg.locator('button:has-text("生成命令")').click(); pg.wait_for_timeout(300)
    ok('server name validation', pg.locator('.ant-form-item-explain-error').count() >= 1)
    pg.fill('input[placeholder^="服务器名称"]', 'dev-server-03'); pg.locator('button:has-text("生成命令")').click(); pg.wait_for_timeout(1200)
    ok('command shown', pg.locator('text=curl -fsSL').count() >= 1)
    pg.locator('button:has-text("批准")').first.click(); pg.wait_for_timeout(500)
    ok('approve', pg.locator('.ant-message-success').count() >= 1)

    # ---- 自动切换
    pg.goto(B + '#/device-settings'); pg.wait_for_timeout(1500)
    pg.locator('.ant-card .ant-switch').first.click(); pg.wait_for_timeout(200)
    pg.locator('button:has-text("保存池默认值")').click(); pg.wait_for_timeout(400)
    pg.locator('.ant-modal-confirm button.ant-btn-primary').click(); pg.wait_for_timeout(600)
    ok('default saved', pg.locator('.ant-message-success').count() >= 1)

    # ---- 报告
    pg.goto(B + '#/reports'); pg.wait_for_timeout(1800)
    with pg.expect_download() as dl:
        pg.locator('button:has-text("导出 CSV")').click(); pg.locator('.ant-dropdown-menu-item:has-text("每人用量")').click()
    ok('export report csv', dl.value.suggested_filename.endswith('per-person.csv'))

    # ---- 审计（前面的操作应已记入）
    pg.goto(B + '#/audit'); pg.wait_for_timeout(1500)
    pg.locator('.ant-table-row-expand-icon').first.click(); pg.wait_for_timeout(300)
    with pg.expect_download() as dl:
        pg.locator('button:has-text("导出 CSV")').click()
    ok('export audit csv', dl.value.suggested_filename == 'audit.csv')
    pg.fill('input[placeholder="搜索对象或动作"]', 'zzzz'); pg.wait_for_timeout(300)
    ok('audit empty state', pg.locator('.ant-empty').count() >= 1)

    # ---- 敏感参数 / 密码
    pg.goto(B + '#/sensitive'); pg.wait_for_timeout(1500)
    pg.locator('input').nth(0).fill('http://bad'); pg.locator('table .ant-btn-primary').first.click(); pg.wait_for_timeout(400)
    ok('sensitive error toast', pg.locator('.ant-message-error').count() >= 1)
    pg.locator('input').nth(0).fill('https://pool2.example.com'); pg.locator('table .ant-btn-primary').first.click(); pg.wait_for_timeout(400)
    ok('sensitive saved', pg.locator('.ant-message-success').count() >= 1)
    pg.goto(B + '#/password'); pg.wait_for_timeout(1500)
    pg.fill('#current', 'nope'); pg.fill('#next', 'Abcdefghij1!'); pg.fill('#again', 'Abcdefghij1!'); pg.locator('button[type=submit]').click(); pg.wait_for_timeout(1200)
    ok('password wrong current', pg.locator('.ant-message-error').count() >= 1)
    pg.fill('#current', 'Demo-Admin-2026!'); pg.locator('button[type=submit]').click(); pg.wait_for_timeout(1200)
    ok('password ok', pg.locator('.ant-message-success').count() >= 1)

    # ---- 出错状态、暗色、英文
    pg.goto(B + '#/overview'); pg.wait_for_timeout(1500)
    pg.locator('.ant-avatar').click(); pg.locator('.ant-dropdown-menu-item:has-text("模拟加载出错")').click(); pg.wait_for_timeout(1200)
    ok('error state', pg.locator('.ant-result-error').count() == 1)
    pg.screenshot(path=S + '/_error.png')
    pg.locator('.ant-avatar').click(); pg.locator('.ant-dropdown-menu-item:has-text("关闭")').click(); pg.wait_for_timeout(1200)
    ok('error cleared', pg.locator('.ant-result-error').count() == 0)
    pg.locator('button:has-text("English")').click(); pg.wait_for_timeout(500)
    ok('english', pg.locator('.ant-menu-item:has-text("Accounts")').count() == 1)
    pg.locator('.ant-menu-item:has-text("Accounts")').click(); pg.wait_for_timeout(1500)
    pg.screenshot(path=S + '/_en-accounts.png')
    pg.locator('.ant-layout-header button').first.click(); pg.wait_for_timeout(500)
    ok('menu collapses', pg.locator('.ant-layout-sider-collapsed').count() == 1)
    pg.close()

    # ---- 正式截图（新数据）：暗色、手机
    for w, h, tag, q in [(1440, 900, '', ''), (1440, 900, '-dark', '&dark=1'), (390, 844, '-mobile', '')]:
        if tag == '' : continue
        for r, f in [('overview', '02-overview'), ('accounts', '03-accounts')]:
            pg = page(w, h)
            pg.goto(B + '?auth=1' + q + '#/' + r); pg.wait_for_timeout(2200)
            pg.screenshot(path=S + '/' + f + tag + '.png', full_page=True)
            if tag == '-mobile':
                ok('mobile no horizontal overflow ' + r, pg.evaluate('document.documentElement.scrollWidth') <= 392)
            pg.close()
    b.close()

real = [e for e in errs if 'favicon' not in e]
print('console errors:', len(real)); [print('  ', e[:200]) for e in sorted(set(real))[:10]]
print('FAILED:', fails)
sys.exit(1 if fails or real else 0)



