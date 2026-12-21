"""用无头 Chrome 给原型截图。运行：python make-shots.py（需要 playwright + 本机 Chrome）。"""
import pathlib, sys
from playwright.sync_api import sync_playwright

root = pathlib.Path(__file__).parent.resolve()
url = (root / "index.html").as_uri()
out = root / "shots"
out.mkdir(exist_ok=True)

SHOTS = [
    # 文件名, hash, 视口宽, 视口高
    ("main-light", "theme=light&state=ok&bare=1", 400, 2300),
    ("main-dark", "theme=dark&state=ok&bare=1", 400, 2300),
    ("empty-light", "theme=light&state=empty&bare=1", 400, 1500),
    ("error-light", "theme=light&state=error&bare=1", 400, 1500),
    ("modal-switch-light", "theme=light&state=ok&modal=switch&bare=1", 400, 900),
    ("modal-crew-dark", "theme=dark&state=waiting&modal=crew-running&bare=1", 400, 900),
    ("loading-light", "theme=light&state=loading&bare=1", 400, 1300),
    ("relogin-light", "theme=light&state=relogin&bare=1", 400, 2300),
    ("waiting-light", "theme=light&state=waiting&open=auto&bare=1", 400, 3200),
    ("wide-light", "theme=light&state=ok&bare=1", 1000, 1700),
    ("wide-dark", "theme=dark&state=ok&bare=1", 1000, 1700),
    ("modal-login-wait-light", "theme=light&state=ok&modal=login-wait&bare=1", 400, 900),
    ("modal-curve-light", "theme=light&state=ok&modal=curve&bare=1", 400, 900),
    ("modal-diagnose-dark", "theme=dark&state=ok&modal=diagnose&bare=1", 400, 900),
]
only = set(sys.argv[1:])
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    for name, hash_, w, hgt in SHOTS:
        if only and name not in only:
            continue
        pg = b.new_page(viewport={"width": w, "height": hgt})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.goto(url + "#" + hash_)
        pg.reload()
        pg.wait_for_timeout(500)
        pg.screenshot(path=str(out / (name + ".png")))
        print(name, "errors:", errs)
        pg.close()
    b.close()
