#!/usr/bin/env python3
"""Watch a SQLite DB's -wal/-shm generation; on change, snapshot who is around.

Why: a Hermes SessionDB handle records (st_dev, st_ino) of state.db-wal / -shm at open. When the
path later names a DIFFERENT or MISSING generation, that process fails closed (deleted_wal) for
every write until it restarts. Static analysis cannot tell you WHICH process ended the generation;
this monitor can, by recording the moment it changed plus the process table at that instant.

Usage:
    python3 wal_inode_monitor.py \
        [--db ~/.hermes/state.db] [--interval 0.3] \
        [--log ~/.hermes/logs/wal-inode-monitor.log] [--duration 0]

--duration 0 means run until interrupted. Log lines are one JSON object per line.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time


def ident(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_dev, st.st_ino, st.st_size]


def snapshot_processes() -> list[str]:
    """Best-effort: hermes/python processes with start time + full command line."""
    try:
        out = subprocess.run(
            ["ps", "-eo", "pid,ppid,etime,lstart,command"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception as exc:  # pragma: no cover - ps always exists on macOS/Linux
        return [f"ps failed: {exc}"]
    lines = out.splitlines()
    keep = [lines[0]] if lines else []
    for line in lines[1:]:
        low = line.lower()
        if "hermes" in low or "state.db" in low:
            keep.append(line)
    return keep


def snapshot_lsof(path: str) -> list[str]:
    """Best-effort lsof of the DB and its sidecars (paths that exist at that instant)."""
    try:
        out = subprocess.run(["lsof", "--", path, path + "-wal", path + "-shm", path + "-shm"],
                             capture_output=True, text=True, timeout=15).stdout
        return out.splitlines()
    except FileNotFoundError:
        return ["lsof not installed"]
    except Exception as exc:
        return [f"lsof failed: {exc}"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.expanduser("~/.hermes/state.db"))
    ap.add_argument("--interval", type=float, default=0.3)
    ap.add_argument("--log", default=os.path.expanduser("~/.hermes/logs/wal-inode-monitor.log"))
    ap.add_argument("--duration", type=float, default=0.0, help="seconds; 0 = forever")
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.log), exist_ok=True)
    wal, shm = args.db + "-wal", args.db + "-shm"
    state = {"-wal": ident(wal), "-shm": ident(shm)}
    started = time.time()

    def emit(record: dict) -> None:
        line = json.dumps(record, ensure_ascii=False)
        with open(args.log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        print(line, flush=True)

    emit({"event": "start", "ts": time.time(), "db": args.db, "interval": args.interval,
          "wal": state["-wal"], "shm": state["-shm"]})

    while True:
        if args.duration and time.time() - started > args.duration:
            emit({"event": "stop", "ts": time.time(), "reason": "duration"})
            return 0
        time.sleep(args.interval)
        for suffix, path in (("-wal", wal), ("-shm", shm)):
            cur = ident(path)
            prev = state[suffix]
            if cur == prev:
                continue
            same_inode = bool(cur and prev and cur[0] == prev[0] and cur[1] == prev[1])
            emit({
                "event": "generation_change",
                "ts": time.time(),
                "sidecar": suffix,
                "before": prev,
                "after": cur,
                "missing": cur is None,
                "same_inode_resized": same_inode,   # truncate/checkpoint, NOT a new generation
                "processes": snapshot_processes(),
                "lsof": snapshot_lsof(args.db),
            })
            state[suffix] = cur


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)
