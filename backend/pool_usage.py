"""账号池 T17：读 kiro-cli 本机库里每轮的 credit，按换号时间归号，生成上报包。

数据来源：data.sqlite3 的 conversations_v2 表。一行是一段对话，value 里的
user_turn_metadata 只记这段对话「最近一轮」；usage_info 是列表，每项
{"value": 浮点数, "unit": "credit"}，合计就是这一轮的 credit。
一轮的身份 = 表的 key + user_turn_metadata.continuation_id。

每轮的时间取自表列 updated_at（毫秒，整数）：这一行最后一次写入的时刻，
一轮没结束时它还会变，所以游标按「每轮已报过多少」记差额，不会重复也不会丢。

kiro-cli V3 不再写 conversations_v2，每个会话写 ~/.kiro/sessions/<hash>/<sess_id>/messages.jsonl
（Mac 和 Linux 路径相同）。其中 payload.type == "usage_summary" 的一行是一轮：
timestamp 是 ISO 时间（毫秒、Z），payload.promptTurnSummaries 是列表，每项 {"unit": "credit",
"usage": 浮点数}，合计就是这一轮的 credit；轮的身份 = "v3|会话目录名|payload.turnId"。
payload.value.usagePercentage 是上下文占比，不是额度，不读。V2 和 V3 是两处独立存储，
轮的身份前缀不同，互不重复计数。

流程：collect() 给出待发的包并把它存进游标文件（失败重发的是同一个包、同一个
report_id）；上报成功后调 commit() 才前移游标。只读打开库，不改库。
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import sqlite3
import time
from datetime import datetime, timezone

import os_select

# shortcut: 已报轮次表最多留这么多条（按 updated_at 取最新），再老的轮次回头更新的可能性可忽略；要更稳就改成按时间清理
KEEP_TURNS = 2000


def db_path(env=None, home=None):
    """本机 kiro-cli 库路径；系统不认识或文件不存在返回 None。"""
    mod = os_select.current()
    try:
        path = mod.kiro_db_path(env, home)
    except Exception:
        return None
    return path if os.path.isfile(path) else None


def sessions_dir(home=None):
    """kiro-cli V3 的会话目录 <HOME>/.kiro/sessions；不存在返回 None。"""
    home = home if home is not None else os.path.expanduser("~")
    path = os.path.join(home, ".kiro", "sessions")
    return path if os.path.isdir(path) else None


def _iso(ms):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ms / 1000))


def _turn_credit(value):
    """从一行的 JSON 里取这一轮的 credit 合计；格式不对返回 None。"""
    try:
        meta = json.loads(value).get("user_turn_metadata") or {}
        items = meta.get("usage_info")
        if not isinstance(items, list):
            return None, ""
        total = 0.0
        for it in items:
            v = it.get("value") if isinstance(it, dict) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
                total += float(v)
        return total, str(meta.get("continuation_id") or "")
    except (ValueError, AttributeError, TypeError):
        return None, ""


def read_turns(path, since_ms=0):
    """只读取 updated_at >= since_ms 的行，返回 [(turn_id, updated_at_ms, credit)]。
    库不存在、打不开、没有这张表：返回空列表（没有用量）。"""
    if not path or not os.path.isfile(path):
        return []
    try:
        conn = sqlite3.connect("file:%s?mode=ro" % path.replace("?", "%3f").replace("#", "%23"), uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            "SELECT key, value, updated_at FROM conversations_v2 WHERE updated_at >= ? ORDER BY updated_at",
            (int(since_ms),)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    out = []
    for key, value, updated in rows:
        credit, cont = _turn_credit(value)
        if credit is None or not isinstance(updated, int):
            continue
        out.append(("%s|%s" % (key, cont), updated, credit))
    return out


def _ts_ms(text):
    """V3 的 ISO 时间（如 2026-12-17T05:56:02.281Z）转毫秒；认不出返回 None。"""
    if not isinstance(text, str):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(round(dt.timestamp() * 1000))


def _v3_line(line):
    """一行 messages.jsonl → (turn_id, at_ms, credit)；不是用量行返回 None，格式不认识返回 False。"""
    if '"usage_summary"' not in line:
        return None
    try:
        d = json.loads(line)
        p = d["payload"]
        if p.get("type") != "usage_summary":
            return None
        items = p["promptTurnSummaries"]
        at = _ts_ms(d.get("timestamp"))
        tid = str(p.get("turnId") or d.get("id") or "")
        if not isinstance(items, list) or at is None or not tid:
            return False
    except (ValueError, KeyError, AttributeError, TypeError):
        return False
    total = 0.0
    for it in items:
        v = it.get("usage") if isinstance(it, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            total += float(v)
    return tid, at, total


def read_v3_turns(sessions, since_ms=0, stats=None):
    """读 V3 会话目录里 at >= since_ms 的轮，返回 [(turn_id, at_ms, credit)]。
    目录不存在、读不了的文件、认不出的行：跳过，stats["skipped"] 计数，不抛错。
    stats["sessions"] 是读过的会话数。只读。"""
    stats = stats if stats is not None else {}
    stats.setdefault("skipped", 0)
    stats.setdefault("sessions", 0)
    stats.setdefault("rows", 0)
    if not sessions or not os.path.isdir(sessions):
        return []
    out = []
    try:
        hashes = sorted(os.listdir(sessions))
    except OSError:
        return []
    for h in hashes:
        hdir = os.path.join(sessions, h)
        try:
            sess_ids = sorted(os.listdir(hdir)) if os.path.isdir(hdir) else []
        except OSError:
            continue
        for sid in sess_ids:
            f = os.path.join(hdir, sid, "messages.jsonl")
            try:
                # 文件改动时间早于窗口起点（留 5 秒余量）的会话不可能有新轮，不用读
                if os.stat(f).st_mtime * 1000 < since_ms - 5000:
                    continue
                with open(f, encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                continue
            stats["sessions"] += 1
            for line in lines:
                got = _v3_line(line)
                if got is None:
                    continue
                if got is False:
                    stats["skipped"] += 1
                    continue
                tid, at, credit = got
                stats["rows"] += 1
                if at >= since_ms and credit > 0:
                    out.append(("v3|%s|%s|%s" % (h, sid, tid), at, credit))
    out.sort(key=lambda t: t[1])
    return out


def account_at(segments, at_ms):
    """segments 是 [(换号时刻毫秒, account_id)]。at_ms 落在哪段就归哪个号；早于第一段返回 None。"""
    found = None
    for start, acc in sorted(segments, key=lambda s: s[0]):
        if start <= at_ms:
            found = acc
        else:
            break
    return found


def _blank():
    return {"since": 0, "turns": {}, "pending": None}


def load_cursor(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return _blank()
    if not isinstance(data, dict):
        return _blank()
    out = _blank()
    if isinstance(data.get("since"), int):
        out["since"] = data["since"]
    if isinstance(data.get("turns"), dict):
        out["turns"] = data["turns"]
    if isinstance(data.get("pending"), dict):
        out["pending"] = data["pending"]
    return out


def _save_cursor(path, cur):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cur, f)
    os.replace(tmp, path)


def _build(deltas, segments):
    """deltas: [(turn_id, at_ms, delta_credit, total_credit)] → (包或 None, 归不到号而跳过的数量)。"""
    per = {}
    for _tid, at, delta, _total in deltas:
        acc = account_at(segments, at)
        if acc is None:
            continue
        it = per.setdefault(acc, {"account_id": acc, "lo": at, "hi": at, "credit": 0.0, "turns": 0})
        it["lo"], it["hi"] = min(it["lo"], at), max(it["hi"], at)
        it["credit"] += delta
        it["turns"] += 1
    if not per:
        return None
    items = [{"account_id": a, "start_at": _iso(v["lo"]), "end_at": _iso(v["hi"]),
              "credit": round(v["credit"], 6), "turns": v["turns"]} for a, v in sorted(per.items())]
    seed = json.dumps([[t, round(d, 6), account_at(segments, at)] for t, at, d, _ in deltas], sort_keys=True)
    return {"report_id": "u" + hashlib.sha256(seed.encode()).hexdigest()[:32],
            "period_start": min(i["start_at"] for i in items),
            "period_end": max(i["end_at"] for i in items),
            "items": items}


def collect(db, cursor_path, segments, sessions=None):
    """返回上报包（接口约定 4.7）或 None（没有新用量）。

    上一个包还没 commit，就原样再返回它（同一个 report_id，服务端去重），
    新轮次等它成功后下一轮再带。"""
    cur = load_cursor(cursor_path)
    if cur["pending"]:
        return cur["pending"]["report"]
    deltas = []
    next_turns = dict(cur["turns"])
    next_since = cur["since"]
    turns = read_turns(db, cur["since"]) + read_v3_turns(sessions, cur["since"])
    for tid, at, credit in sorted(turns, key=lambda t: t[1]):
        next_since = max(next_since, at)
        done = float(cur["turns"].get(tid, {}).get("credit", 0.0))
        next_turns[tid] = {"credit": max(credit, done), "at": at}
        if credit - done > 1e-9:
            deltas.append((tid, at, credit - done, credit))
    if len(next_turns) > KEEP_TURNS:
        keep = sorted(next_turns.items(), key=lambda kv: kv[1]["at"])[-KEEP_TURNS:]
        next_turns = dict(keep)
    report = _build(deltas, segments)
    if report is None:
        # 没有可报的（含归不到号的轮次）：游标直接前移，不留待发包
        if next_since != cur["since"] or next_turns != cur["turns"]:
            cur["since"], cur["turns"] = next_since, next_turns
            _save_cursor(cursor_path, cur)
        return None
    cur["pending"] = {"report": report, "next_since": next_since, "next_turns": next_turns}
    _save_cursor(cursor_path, cur)
    return report


def rewind(cursor_path, since_ms):
    """游标退回到 since_ms：晚于它的轮次当作没读过，下次重新读、重新归号。
    只在这些轮次从没被报过时用（它们读到时没有换号记录，归不到号，没进任何包）。
    有待发包时不动，返回 False。"""
    cur = load_cursor(cursor_path)
    if cur["pending"]:
        return False
    cur["since"] = min(cur["since"], int(since_ms))
    cur["turns"] = {t: v for t, v in cur["turns"].items() if isinstance(v, dict) and v.get("at", 0) < since_ms}
    _save_cursor(cursor_path, cur)
    return True


def commit(cursor_path, report_id):
    """上报成功后调用：游标前移。report_id 对不上（已被别的包替换）就什么也不做，返回 False。"""
    cur = load_cursor(cursor_path)
    pend = cur["pending"]
    if not pend or pend["report"].get("report_id") != report_id:
        return False
    cur["since"], cur["turns"], cur["pending"] = pend["next_since"], pend["next_turns"], None
    _save_cursor(cursor_path, cur)
    return True


def probe(db, sessions, segments, home=None, error=""):
    """usage_probe：续租时告诉号池「本机读用量读到了什么」，读不到时能看出卡在哪一步。
    只放路径、用户名、计数、时间和出错的类型名，不放令牌、对话内容、文件内容。
    每次都整库、整个会话目录扫一遍（不看游标），所以和「有没有新用量」无关。
    shortcut: 会话很多时扫一遍较慢，真机上嫌慢就改成按文件时间只扫最近的 N 个、或隔几次续租再扫。"""
    home = home if home is not None else os.path.expanduser("~")
    try:
        user = getpass.getuser()
    except Exception:
        user = "?"
    stats = {}
    turns = []
    try:
        v3 = read_v3_turns(sessions, 0, stats)
        v2 = read_turns(db, 0)
        turns = v3 + v2
    except Exception as exc:
        v3, v2 = [], []
        error = error or type(exc).__name__
    dropped = sum(1 for _tid, at, _c in turns if account_at(segments or [], at) is None)
    last = max((at for _tid, at, _c in turns), default=None)
    return {"v": 1, "home": home, "user": user, "v2_db": bool(db), "v3_dir": bool(sessions),
            "sessions": stats.get("sessions", 0), "rows": stats.get("rows", 0), "v2_turns": len(v2),
            "dropped": dropped, "last_turn_at": _iso(last) if last is not None else None, "error": error}
