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
import glob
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


# —— 其他 kiro 会话根（LoopForge 等给每个 agent 单独 HOME 的程序）——
# 默认只认 LoopForge 的两种目录；环境变量 SHIFTKEY_POOL_EXTRA_HOMES 用 os.pathsep 分隔的 glob 列表替换默认值，
# 设成空串就是不扫。每个匹配到的目录当一个 HOME：读 <HOME>/.kiro/sessions，登录读 <HOME>/.local/share/kiro-cli/data.sqlite3。
EXTRA_ENV = "SHIFTKEY_POOL_EXTRA_HOMES"
DEFAULT_EXTRA_GLOBS = (
    "/root/projects/LoopForge/.data/conversations/shared/*/home",
    "/root/projects/LoopForge/.data/workspaces/run-*/.agentflow/private-home/*",
)
PROBE_WINDOW_MS = 86_400_000      # shortcut: 状态页的读取情况只扫最近 24 小时改过的会话文件，省得每次续租扫几百个目录；要看更早的就加大
TOKEN_ROW = "kirocli:odic:token"


def extra_globs(env=None):
    env = os.environ if env is None else env
    raw = env.get(EXTRA_ENV)
    if raw is None:
        return list(DEFAULT_EXTRA_GLOBS)
    return [g for g in raw.split(os.pathsep) if g.strip()]


def find_extra_homes(globs=None, home=None):
    """按 glob 找额外的 HOME（目录下有 .kiro/sessions）。返回 [(glob, HOME)]；本机没有这些目录就是空列表。
    本机自己的 HOME（home，默认 ~）不算，免得读两遍。"""
    globs = extra_globs() if globs is None else globs
    me = os.path.realpath(home if home is not None else os.path.expanduser("~"))
    out, seen = [], set()
    for g in globs:
        try:
            hits = sorted(glob.glob(g))
        except Exception:
            continue
        for h in hits:
            real = os.path.realpath(h)
            if real == me or real in seen or not os.path.isdir(os.path.join(h, ".kiro", "sessions")):
                continue
            seen.add(real)
            out.append((g, h))
    return out


def token_fp(raw):
    """令牌行 -> 访问令牌 sha256 前 12 位；空返回 None。行不是 JSON 对象就取整行原文（同诊断脚本）。"""
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode("utf-8", "replace")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        tok = json.loads(raw)
    except ValueError:
        tok = None
    val = tok.get("access_token") if isinstance(tok, dict) else (None if tok is not None else raw)
    if not isinstance(val, str) or not val:
        return None
    return hashlib.sha256(val.encode("utf-8", "replace")).hexdigest()[:12]


def home_fp_info(home):
    """返回这个 HOME 当前的 (令牌指纹, SQLite mtime 毫秒)。

    两个值都只来自只读操作；库不存在、读不出令牌或无法读取 mtime 时返回
    ``(None, None)``，避免把一次读取失败误记为令牌变更。
    """
    path = os.path.join(home, ".local", "share", "kiro-cli", "data.sqlite3")
    if not os.path.isfile(path):
        return None, None
    try:
        mtime_ms = int(os.stat(path).st_mtime * 1000)
        conn = sqlite3.connect("file:%s?mode=ro" % path.replace("%", "%25").replace("?", "%3f").replace("#", "%23"),
                               uri=True, timeout=3)
    except (OSError, sqlite3.Error):
        return None, None
    try:
        row = conn.execute("SELECT value FROM auth_kv WHERE key=?", (TOKEN_ROW,)).fetchone()
    except sqlite3.Error:
        return None, None
    finally:
        conn.close()
    value = token_fp(row[0]) if row else None
    return (value, mtime_ms) if value else (None, None)


def home_fp(home):
    """这个 HOME 的 kiro-cli 登录现在的访问令牌指纹。"""
    return home_fp_info(home)[0]


def read_extra_turns(homes, since_ms=0, stats=None, skip_ids=()):
    """读额外 HOME 里的轮，返回 [(turn_id, at_ms, credit, HOME)]。
    轮的身份和本机 HOME 的格式一样（v3|目录|会话|轮），同一个会话被拷到几个 HOME 里只算一次；skip_ids 里已有的也不再算。"""
    stats = stats if stats is not None else {}
    stats.setdefault("homes_read", 0)
    seen = set(skip_ids)
    out = []
    for h in homes:
        sub = {}
        got = read_v3_turns(os.path.join(h, ".kiro", "sessions"), since_ms, sub)
        for k in ("sessions", "rows", "skipped"):
            stats[k] = stats.get(k, 0) + sub.get(k, 0)
        if sub.get("sessions"):
            stats["homes_read"] += 1
        for tid, at, credit in got:
            if tid not in seen:
                seen.add(tid)
                out.append((tid, at, credit, h))
    out.sort(key=lambda t: t[1])
    return out


def attribute_extra(turns, fps, segments, home_fps=None):
    """额外 HOME 的轮归号。

    ``home_fps`` 按真实 HOME 路径保存 ``[[开始毫秒, 指纹], ...]``。每轮选择
    不晚于轮次的最新指纹，再通过 ``fps`` 找账号；轮次早于首条记录、没有记录、或
    指纹已不认识时，仍按换号时间段兜底。这里不能读取 HOME 当前的登录库，否则历史
    轮次会被新令牌错误归号。
    """
    home_fps, out = home_fps or {}, []
    for tid, at, credit, h in turns:
        selected = None
        timeline = home_fps.get(os.path.realpath(h), [])
        for entry in timeline:
            if (isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], int)
                    and isinstance(entry[1], str) and entry[0] <= at):
                selected = entry[1]
            elif isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], int) and entry[0] > at:
                break
        acc = fps.get(selected) if selected else None
        if acc:
            out.append((tid, at, credit, acc, "fp"))
        else:
            out.append((tid, at, credit, account_at(segments, at), "segment"))
    return out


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
    """deltas: [(turn_id, at_ms, delta_credit, total_credit, account_id 或 None)] → 包或 None；归不到号的轮次跳过。"""
    per = {}
    for _tid, at, delta, _total, acc in deltas:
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
    seed = json.dumps([[t, round(d, 6), acc] for t, at, d, _, acc in deltas], sort_keys=True)
    return {"report_id": "u" + hashlib.sha256(seed.encode()).hexdigest()[:32],
            "period_start": min(i["start_at"] for i in items),
            "period_end": max(i["end_at"] for i in items),
            "items": items}


def collect(db, cursor_path, segments, sessions=None, extra=None):
    """返回上报包（接口约定 4.7）或 None（没有新用量）。

    上一个包还没 commit，就原样再返回它（同一个 report_id，服务端去重），
    新轮次等它成功后下一轮再带。

    extra = {"homes": [HOME...], "fps": {令牌指纹: account_id},
             "home_fps": {真实 HOME: [[开始毫秒, 指纹], ...]}}：这些 HOME 里的轮也读，
    按轮次时间对应的 HOME 登录指纹归号，认不出时按换号时间段归。"""
    cur = load_cursor(cursor_path)
    if cur["pending"]:
        return cur["pending"]["report"]
    deltas = []
    next_turns = dict(cur["turns"])
    next_since = cur["since"]
    own = read_turns(db, cur["since"]) + read_v3_turns(sessions, cur["since"])
    turns = [(tid, at, credit, account_at(segments, at)) for tid, at, credit in own]
    if extra and extra.get("homes"):
        more = read_extra_turns(extra["homes"], cur["since"], skip_ids={t[0] for t in own})
        turns += [(tid, at, credit, acc) for tid, at, credit, acc, _r in
                  attribute_extra(more, extra.get("fps") or {}, segments, extra.get("home_fps"))]
    for tid, at, credit, acc in sorted(turns, key=lambda t: t[1]):
        next_since = max(next_since, at)
        done = float(cur["turns"].get(tid, {}).get("credit", 0.0))
        next_turns[tid] = {"credit": max(credit, done), "at": at}
        if credit - done > 1e-9:
            deltas.append((tid, at, credit - done, credit, acc))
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


def _extra_probe(extra, segments, now_ms):
    """额外 HOME 读到了什么：找到几个 HOME、读了几个会话和轮、按令牌指纹 / 按时间段各归了几轮、归不到号几轮。
    只数最近 24 小时改过的会话。没有额外 HOME 返回 None。"""
    homes = extra.get("homes") or []
    if not homes:
        return None
    stats = {}
    turns = read_extra_turns(homes, now_ms - PROBE_WINDOW_MS, stats)
    rules = {"fp": 0, "segment": 0, "dropped": 0}
    for _tid, _at, _c, acc, rule in attribute_extra(turns, extra.get("fps") or {}, segments, extra.get("home_fps")):
        rules[rule if acc else "dropped"] += 1
    roots = {}
    for g in extra.get("globs") or []:
        roots[g] = roots.get(g, 0) + 1
    return {"homes": len(homes), "homes_read": stats.get("homes_read", 0), "sessions": stats.get("sessions", 0),
            "rows": len(turns), "by_fp": rules["fp"], "by_segment": rules["segment"], "dropped": rules["dropped"],
            "roots": [{"glob": g[:120], "homes": n} for g, n in sorted(roots.items())[:6]]}


def probe(db, sessions, segments, home=None, error="", extra=None, now_ms=None):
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
    out = {"v": 1, "home": home, "user": user, "v2_db": bool(db), "v3_dir": bool(sessions),
           "sessions": stats.get("sessions", 0), "rows": stats.get("rows", 0), "v2_turns": len(v2),
           "dropped": dropped, "last_turn_at": _iso(last) if last is not None else None, "error": error}
    if extra and extra.get("homes"):
        try:
            ex = _extra_probe(extra, segments or [], int(time.time() * 1000) if now_ms is None else now_ms)
        except Exception as exc:
            ex = {"homes": len(extra["homes"]), "error": type(exc).__name__}
        if ex:
            out["extra"] = ex
    return out
