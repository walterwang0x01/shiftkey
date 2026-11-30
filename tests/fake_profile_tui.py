"""假的 `kiro-cli profile`：在终端里画出和 kiro-cli 3.1.0 一样的选择列表，按键处理也一样。

用环境变量控制：
  FAKE_PROFILES  JSON 列表：[[名字, ARN], ...]
  FAKE_ACTIVE    正在用的那一项的序号，-1 表示没有
  FAKE_RESULT    把结果写进这个文件："esc" 或 "chose <ARN>"
  FAKE_MODE      normal（默认）/ no_profiles / hang / items_only（挪光标时只重画各项、不重画提示）
"""
import json
import os
import select
import sys
import termios
import time
import tty

PROMPT = "Select an IAM Identity Center profile"


def out(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def save(text):
    path = os.environ.get("FAKE_RESULT", "")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def items(profiles, cur, active):
    for i, (name, arn) in enumerate(profiles):
        mark = "\x1b[36m\u276f " if i == cur else "  "
        tail = " (active)" if i == active else ""
        out(f"{mark}{name} (arn: {arn}){tail}\x1b[0m\r\n")


def clear(lines):
    out("\x1b[1A\x1b[2K" * lines)


def read_key(fd):
    ch = os.read(fd, 1)
    if ch in (b"\r", b"\n"):
        return "enter"
    if ch == b"\x1b":
        ready, _, _ = select.select([fd], [], [], 0.05)
        if not ready:
            return "esc"
        rest = os.read(fd, 2)
        return {b"[B": "down", b"[A": "up"}.get(rest, "")
    return ""


def main():
    mode = os.environ.get("FAKE_MODE", "normal")
    profiles = json.loads(os.environ.get("FAKE_PROFILES", "[]"))
    active = int(os.environ.get("FAKE_ACTIVE", "-1"))
    for frame in ("\u25b0\u25b1\u25b1", "\u25b0\u25b0\u25b1", "\u25b0\u25b0\u25b0"):
        out(f"\r\x1b[2K{frame} Fetching profiles...")
        time.sleep(0.05)
    out("\r\x1b[2K")
    if mode == "no_profiles":
        out("error: No profiles available for IdC user\r\n")
        return 1
    if mode == "hang":
        time.sleep(60)
        return 0

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setraw(fd)
    try:
        cur = active if active >= 0 else 0
        out(f"\x1b[1m?\x1b[0m {PROMPT} \u203a\r\n")
        items(profiles, cur, active)
        while True:
            key = read_key(fd)
            if key == "down":
                cur = min(cur + 1, len(profiles) - 1)
            elif key == "up":
                cur = max(cur - 1, 0)
            elif key == "enter":
                clear(len(profiles) + 1)
                out(f"\u2714 {PROMPT} \u00b7 {profiles[cur][0]}\r\n")
                save("chose " + profiles[cur][1])
                return 0
            elif key == "esc":
                clear(len(profiles) + 1)
                if active >= 0:
                    out(f"No selection made, defaulting to active profile: {profiles[active][0]}\r\n")
                save("esc")
                return 0
            else:
                continue
            if mode == "items_only":
                clear(len(profiles))
            else:
                clear(len(profiles) + 1)
                out(f"\x1b[1m?\x1b[0m {PROMPT} \u203a\r\n")
            items(profiles, cur, active)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


if __name__ == "__main__":
    sys.exit(main())
