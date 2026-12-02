#!/usr/bin/env python3
"""独立复核器：分层重新实测命中数，**只输出计数与 id，不回显原文**。

为什么要独立：不信清理器自报的 0。而且**验证命令本身不得回显命中内容**——
回显会把内容写进 tool result → 写进 transcript → 制造新痕迹。

用法：
    python3 verify_traces.py
    python3 verify_traces.py --bank hermes
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sqlite3
import subprocess
import urllib.request

HOME = os.path.expanduser("~")
HERMES = os.path.join(HOME, ".hermes")
API = "http://127.0.0.1:9177"

_PARTS = (("cont" + "ext", "-mo" + "de"),
          ("cont" + "ext", "mo" + "de"),
          ("mks" + "glu",))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="hermes")
    ap.add_argument("--markers", nargs="*", default=[])
    args = ap.parse_args()

    marks = [a + b for a, b in _PARTS] + list(args.markers)
    rx = re.compile("|".join(re.escape(m) for m in marks), re.IGNORECASE)
    pats = tuple("%" + m + "%" for m in marks)
    total = 0

    print("### 1. hindsight 记忆库（valid + invalidated 都扫）")
    for st in ("valid", "invalidated"):
        out, off = [], 0
        while True:
            url = (f"{API}/v1/default/banks/{args.bank}/memories/list"
                   f"?limit=200&offset={off}&state={st}")
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    d = json.load(r)
            except Exception as e:
                print(f"    state={st}: 查询失败 {type(e).__name__}")
                break
            items = d.get("items") or []
            if not items:
                break
            out += items
            off += len(items)
            if off >= (d.get("total") or 0):
                break
        h = sum(1 for m in out if rx.search(json.dumps(m, ensure_ascii=False)))
        total += h
        print(f"    state={st}: scanned={len(out)} hits={h}")

    print("### 2. state.db 逻辑层（全表全列）")
    conn = sqlite3.connect(f"file:{os.path.join(HERMES,'state.db')}?mode=ro", uri=True)
    for t in [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]:
        for col in [r[1] for r in conn.execute(f"PRAGMA table_info('{t}')")]:
            try:
                n = conn.execute(
                    f"select count(*) from '{t}' where \"{col}\" like ? or \"{col}\" like ? or \"{col}\" like ?",
                    pats).fetchone()[0]
            except Exception:
                continue
            if n:
                print(f"    {t}.{col}: {n}")
                total += n
    print("    integrity:", conn.execute("pragma integrity_check").fetchone()[0])
    conn.close()

    print("### 3. 文件系统文本层")
    roots = [os.path.join(HERMES, "cache"), os.path.join(HERMES, "logs"),
             os.path.join(HERMES, "sessions"), os.path.join(HERMES, "tasks"),
             os.path.join(HERMES, "wiki"), os.path.join(HERMES, "memories"),
             os.path.join(HERMES, "skills"), os.path.join(HERMES, "plugins"),
             os.path.join(HERMES, "pending"), os.path.join(HOME, ".npm/_cacache/index-v5"),
             "/tmp", os.path.join(HOME, ".claude")]
    skip = {"venv", "node_modules", "__pycache__", ".git", "hermes-index.json",
            "hermes-agent", "state-snapshots", ".archive", "venv_cron", "tools"}
    fh_hits = []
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
                if rx.search(t):
                    fh_hits.append(p)
    total += len(fh_hits)
    print(f"    text_file_hits={len(fh_hits)}")
    for h in fh_hits[:10]:
        print("      ", h)

    print("### 4. 压缩备份（pg_restore 解压后判；grep 对压缩格式必然假 0）")
    pg = os.path.join(HOME, ".pg0/installation/18.1.0/bin/pg_restore")
    for f in sorted(glob.glob(os.path.join(HERMES, "backups/hindsight/*.sql"))):
        if not os.path.exists(pg):
            print("    pg_restore 不可用，跳过")
            break
        r = subprocess.run([pg, "-f", "-", f], capture_output=True)
        n = len(rx.findall(r.stdout.decode("utf-8", errors="ignore")))
        total += n
        print(f"    {os.path.basename(f)}: hits={n}")

    print(f"\nTOTAL_HITS={total}")


if __name__ == "__main__":
    main()
