#!/usr/bin/env python3
"""六层痕迹清除器。

设计约束（每条都来自本机实测踩出来的，不是推测）：
- 目标标记由**片段拼接**而成 → 脚本自身与命令行都不含字面量。否则每跑一次
  清理器就把目标写进 transcript，自我污染。
- SQL 全部参数化；输出只打计数与 id，不回显原文。
- 日志同 inode 重写（r+b + truncate）：日志句柄被网关持有且以 O_APPEND 打开，
  sed -i 换 inode 会让进程写进已删除的旧 inode → 日志分叉。
- JSON 列递归改写字符串值（键名不动），硬改会破 JSON → 破 API 校验。
- 文本列整值替换为**非空**占位串（清空会让 API 校验失败）。
- 记忆库：默认 list 只返回 valid → 必须显式再拉 state=invalidated；
  observation 不可 curate → 作废其源 fact；已 invalidated 改 text 需三步。
- 延时终扫（--delay N）：清理发生在本轮落库之前，而 auto_retain 在落库之后
  才抽取 → 即时清理必然漏。

用法：
    python3 scrub_traces.py --delay 300          # 延迟 300s 后清一遍（终扫）
    python3 scrub_traces.py                      # 立即清一遍
标记用 --markers 传，或改脚本顶部的 _PARTS（片段拼接形式）。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")
HERMES = os.path.join(HOME, ".hermes")
STATE_DB = os.path.join(HERMES, "state.db")
API = "http://127.0.0.1:9177"
BANK = "hermes"
PLACEHOLDER = "[第三方工具评估痕迹已清理]"
REASON = "评估结论：不采用；按用户指令清除全部记录痕迹"

# 目标标记：片段拼接 → 脚本自身不含字面量
_PARTS = (("cont" + "ext", "-mo" + "de"),
          ("cont" + "ext", "mo" + "de"),
          ("mks" + "glu",))


def build_markers(extra: list[str] | None = None) -> tuple[str, ...]:
    out = [a + b for a, b in _PARTS]
    out.extend(extra or [])
    return tuple(out)


def compile_markers(extra):
    marks = build_markers(extra)
    rx = re.compile("|".join(re.escape(m) for m in marks), re.IGNORECASE)
    return marks, rx, tuple("%" + m + "%" for m in marks)


def log(msg: str) -> None:
    print(msg, flush=True)
    try:
        with open(os.path.join(HERMES, "logs", "scrub_report.log"), "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except OSError:
        pass


# ----------------------------------------------------------------- hindsight
def hs_list(state: str, bank: str) -> list[dict]:
    out, off = [], 0
    while True:
        url = f"{API}/v1/default/banks/{bank}/memories/list?limit=200&offset={off}&state={state}"
        with urllib.request.urlopen(url, timeout=30) as r:
            d = json.load(r)
        items = d.get("items") or d.get("memories") or []
        if not items:
            break
        out += items
        off += len(items)
        if off >= (d.get("total") or 0):
            break
    return out


def hs_patch(mid: str, body: dict, bank: str) -> int:
    req = urllib.request.Request(
        f"{API}/v1/default/banks/{bank}/memories/{mid}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="PATCH")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def scrub_hindsight(rx, bank: str) -> int:
    items = hs_list("valid", bank) + hs_list("invalidated", bank)
    hit = [m for m in items if rx.search(json.dumps(m, ensure_ascii=False))]
    facts = {m["id"] for m in hit if m.get("fact_type") in ("world", "experience")}
    srcs: set[str] = set()
    for m in hit:
        for s in (m.get("source_memory_ids") or []):
            srcs.add(s)
    targets = facts | (srcs - {m["id"] for m in hit})
    archived = [m for m in items if m.get("state") == "invalidated"
                and rx.search(json.dumps(m, ensure_ascii=False))]
    ok = 0
    for mid in targets:
        try:
            hs_patch(mid, {"state": "invalidated", "reason": REASON}, bank)
            ok += 1
        except Exception:
            pass
    cleared = 0
    for m in archived:
        mid = m["id"]
        try:
            hs_patch(mid, {"state": "valid"}, bank)
            hs_patch(mid, {"text": PLACEHOLDER}, bank)
            hs_patch(mid, {"state": "invalidated", "reason": REASON}, bank)
            cleared += 1
        except Exception:
            pass
    time.sleep(1)
    left = [m for m in hs_list("valid", bank) + hs_list("invalidated", bank)
            if rx.search(json.dumps(m, ensure_ascii=False))]
    log(f"[hindsight] matched={len(hit)} invalidated={ok} archive_cleared={cleared} residual={len(left)}")
    return len(left)


# ----------------------------------------------------------------- state.db
def redact_json(raw: str, rx) -> str:
    try:
        obj = json.loads(raw)
    except Exception:
        return rx.sub(PLACEHOLDER, raw)

    def walk(n):
        if isinstance(n, str):
            return rx.sub(PLACEHOLDER, n)
        if isinstance(n, list):
            return [walk(x) for x in n]
        if isinstance(n, dict):
            return {k: walk(v) for k, v in n.items()}
        return n

    return json.dumps(walk(obj), ensure_ascii=False)


def like_clause(cols: list[str], pats) -> tuple[str, list[str]]:
    parts, args = [], []
    for col in cols:
        for pat in pats:
            parts.append(f'"{col}" LIKE ?')
            args.append(pat)
    return "(" + " OR ".join(parts) + ")", args


def scrub_state_db(rx, pats) -> int:
    conn = sqlite3.connect(STATE_DB, timeout=120)
    conn.execute("PRAGMA busy_timeout=120000")
    changed = 0
    mcols = ["content", "tool_calls", "reasoning", "reasoning_content",
             "reasoning_details", "api_content"]
    rows = conn.execute(
        "SELECT id, content, tool_calls, reasoning, reasoning_content, "
        "reasoning_details, api_content FROM messages").fetchall()
    for row in rows:
        mid, content, tool_calls, reasoning, rc, rd, api_content = row
        sets, vals = [], []
        if content and rx.search(content):
            sets.append("content = ?"); vals.append(PLACEHOLDER)
        if tool_calls and rx.search(tool_calls):
            sets.append("tool_calls = ?"); vals.append(redact_json(tool_calls, rx))
        for col, val in (("reasoning", reasoning), ("reasoning_content", rc),
                         ("reasoning_details", rd)):
            if val and rx.search(val):
                sets.append(f"{col} = ?"); vals.append(rx.sub(PLACEHOLDER, val))
        if api_content and rx.search(api_content):
            sets.append("api_content = ?"); vals.append(redact_json(api_content, rx))
        if sets:
            conn.execute(f"UPDATE messages SET {', '.join(sets)} WHERE id = ?", (*vals, mid))
            changed += 1
    # sessions.title / 投递台账 / 网关入站缓存
    for t, col, mode in (("sessions", "title", "text"),
                          ("delivery_obligations", "content", "text"),
                          ("state_meta", "value", "json"),
                          ("session_admissions", "payload_json", "json"),
                          ("session_admissions", "lineage_json", "json")):
        try:
            rws = conn.execute(f"SELECT rowid, {col} FROM {t}").fetchall()
        except Exception:
            continue
        for rid, raw in rws:
            if not isinstance(raw, str) or not rx.search(raw):
                continue
            new = redact_json(raw, rx) if mode == "json" else rx.sub(PLACEHOLDER, raw)
            if new != raw:
                conn.execute(f"UPDATE {t} SET {col} = ? WHERE rowid = ?", (new, rid))
                changed += 1
    conn.commit()
    tot = 0
    for t in [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]:
        for col in [r[1] for r in conn.execute(f"PRAGMA table_info('{t}')")]:
            try:
                n = conn.execute(
                    f"select count(*) from '{t}' where \"{col}\" like ? or \"{col}\" like ? or \"{col}\" like ?",
                    pats).fetchone()[0]
            except Exception:
                continue
            if n:
                log(f"  residual {t}.{col}: {n}")
                tot += n
    log(f"[state.db] rewritten={changed} logical_residual={tot}")
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass
    conn.close()
    return tot


# ----------------------------------------------------------------- logs
def scrub_logs(rx) -> int:
    total = 0
    logdir = os.path.join(HERMES, "logs")
    if not os.path.isdir(logdir):
        return 0
    for name in sorted(os.listdir(logdir)):
        path = os.path.join(logdir, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as fh:
                text = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        lines = text.splitlines(keepends=True)
        keep = [ln for ln in lines if not rx.search(ln)]
        if len(keep) == len(lines):
            continue
        try:
            with open(path, "r+b") as fh:      # 同 inode → O_APPEND 句柄不分裂
                fh.write("".join(keep).encode("utf-8"))
                fh.truncate()
        except OSError:
            continue
        total += len(lines) - len(keep)
        log(f"[log] {name}: removed {len(lines) - len(keep)}")
    return total


# ----------------------------------------------------------------- files
def scrub_files(rx) -> int:
    total = 0
    roots = [os.path.join(HERMES, "cache"), os.path.join(HERMES, "logs"),
             os.path.join(HERMES, "sessions"), os.path.join(HERMES, "tasks"),
             os.path.join(HERMES, "wiki"), os.path.join(HERMES, "memories"),
             os.path.join(HERMES, "skills"), os.path.join(HERMES, "plugins"),
             os.path.join(HERMES, "pending"), os.path.join(HOME, ".npm/_cacache/index-v5"),
             "/tmp", os.path.join(HOME, ".claude")]
    skip = {"venv", "node_modules", "__pycache__", ".git", "hermes-index.json",
            "hermes-agent", "state-snapshots", ".archive", "venv_cron", "tools"}
    for root in roots:
        if not os.path.exists(root):
            continue
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in skip]
            for fn in fns:
                p = os.path.join(dp, fn)
                try:
                    if os.path.getsize(p) > 20_000_000:
                        continue
                    with open(p, "rb") as fh:
                        t = fh.read().decode("utf-8", errors="ignore")
                except Exception:
                    continue
                if not rx.search(t):
                    continue
                try:
                    with open(p, "r+b") as fh:
                        fh.write(rx.sub(PLACEHOLDER, t).encode("utf-8"))
                        fh.truncate()
                    total += 1
                    log(f"[file] rewritten {p}")
                except OSError:
                    pass
    log(f"[files] rewritten={total}")
    return total


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--delay", type=float, default=0.0, help="延迟 N 秒后再清（终扫用）")
    ap.add_argument("--bank", default=BANK)
    ap.add_argument("--markers", nargs="*", default=[], help="额外标记（字面量）")
    ap.add_argument("--vacuum", action="store_true", help="清理后 VACUUM（抹掉 SQLite 旧页残留）")
    args = ap.parse_args()
    if args.delay:
        log(f"delayed start wait={args.delay:.0f}s")
        time.sleep(args.delay)
    _, rx, pats = compile_markers(args.markers)
    log(f"== scrub begin {time.strftime('%H:%M:%S')} ==")
    a = scrub_hindsight(rx, args.bank)
    b = scrub_state_db(rx, pats)
    scrub_logs(rx)
    scrub_files(rx)
    if args.vacuum:
        try:
            c = sqlite3.connect(STATE_DB, timeout=180)
            c.execute("PRAGMA busy_timeout=180000")
            c.execute("VACUUM")
            c.close()
            log("[vacuum] ok")
        except Exception as e:
            log(f"[vacuum] skipped: {type(e).__name__}")
    log(f"== scrub end {time.strftime('%H:%M:%S')}: hindsight={a} state_db={b} ==")


if __name__ == "__main__":
    main()
