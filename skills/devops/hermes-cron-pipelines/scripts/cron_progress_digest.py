#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""进度摘要推送（Hermes cron --no-agent 用）：状态无变化时静默。

部署：~/.hermes/scripts/cron_progress_digest.py
建 job：hermes cron create '*/10 * * * *' --name "<任务>进度推送" \
          --script cron_progress_digest.py --no-agent --deliver weixin --repeat 12

用法：
  --keyword  「卡片标题过滤词」默认取 env HERMES_DIGEST_KEYWORD
  --source  kanban(默认) | file:<path >  文件模式每行当一条状态

设计要点：
  * 输出＝投递内容；无变化时 print 空 → no_agent 空 stdout = 不投递（零噪音）
  * 只读，不改看板/交付物任何状态
  * 状态指纹存 ~/.hermes/cache/scratch/<keyword>.hash，仅用于抑制重复推送
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime

ICON = {"done": "✅", "running": "🔄", "ready": "⏳", "todo": "⏳",
        "blocked": "⛔", "review": "🔍", "archived": "📦", "triage": "❓"}


def from_kanban(keyword):
    out = subprocess.run(["hermes", "kanban", "list", "--json"],
                         capture_output=True, text=True, timeout=90)
    data = json.loads(out.stdout or "[]")
    rows = data if isinstance(data, list) else data.get("tasks", [])
    return [r for r in rows if keyword in (r.get("title") or "")]


def from_file(path):
    if not os.path.exists(path):
        return [{"assignee": "-", "status": "?", "result": f"缺文件 {path}", "title": ""}]
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append({"assignee": "-", "status": "?", "result": line, "title": ""})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keyword", default=os.environ.get("HERMES_DIGEST_KEYWORD", ""))
    ap.add_argument("--source", default="kanban")
    ap.add_argument("--state", default=None)
    a = ap.parse_args()

    try:
        rows = from_file(a.source.split("file:", 1)[1]) if a.source.startswith("file:") \
            else from_kanban(a.keyword)
    except Exception as e:                                  # noqa: BLE001
        print(f"⚠️ 读状态失败：{type(e).__name__}: {e}")
        return 0
    if not rows:
        print(f"⚠️ 未匹配到目标（关键词={a.keyword!r}）")
        return 0

    rows.sort(key=lambda r: (r.get("status") != "done", r.get("assignee") or ""))
    done = sum(1 for r in rows if r.get("status") == "done")
    lines, sig = [], []
    for r in rows:
        st = r.get("status") or "?"
        who = (r.get("assignee") or "?").replace("worker-", "")
        res = (r.get("result") or "").strip().replace("\n", " ")
        if len(res) > 90:
            res = res[:90] + "…"
        lines.append(f"{ICON.get(st, '•')} {who}：{st}" + (f"｜{res}" if res else ""))
        sig.append(f"{r.get('id') or r.get('assignee')}|{st}|{res}")

    state = a.state or os.path.expanduser(
        f"~/.hermes/cache/scratch/digest_{(a.keyword or 'default').replace('/', '_')}.hash")
    h = hashlib.sha256("\n".join(sig).encode()).hexdigest()[:16]
    old = ""
    if os.path.exists(state):
        try:
            old = open(state).read().strip()
        except OSError:
            old = ""
    if h == old:
        return 0                       # 无变化 → 静默
    os.makedirs(os.path.dirname(state), exist_ok=True)
    with open(state, "w") as f:
        f.write(h)

    print(f"📋 进度 {datetime.now():%H:%M} ｜ 完成 {done}/{len(rows)}")
    print("\n".join(lines))
    if done == len(rows):
        print("\n🎉 全部完成，发起方开始汇总（含矛盾仲裁）。完整结论随后单独推送。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
