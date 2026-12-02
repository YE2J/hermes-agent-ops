#!/usr/bin/env python3
"""Read-only health probe for the Hermes update lock (no writes, no fetch).

Reports the three facts that decide how to act after a failed upgrade:
  1. is an update marker present, and does it name a LIVE process?
  2. is the checkout kernel lock held?
  3. how far behind is this checkout (needs a prior `git fetch` to be exact)?

Usage:  <checkout>/venv/bin/python update-lock-probe.py [--repo DIR]
Stdlib only for the required part; the authoritative answers come from
`hermes_cli.update_lock` when the checkout venv can import it.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return (p.stdout or "").strip() or (p.stderr or "").strip()


def lock_held(path: Path) -> str:
    """flock probe: 'held' / 'free' / 'absent' (a leftover file is NOT a hold)."""
    if not path.exists():
        return "absent"
    try:
        import fcntl
        with open(path, "rb") as fh:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                return "free (file exists, lock released)"
            except BlockingIOError:
                return "HELD by a live process"
    except Exception as exc:  # noqa: BLE001 - probe must never raise
        return f"unreadable: {exc}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(Path.home() / ".hermes" / "hermes-agent"))
    ap.add_argument("--home", default=str(Path.home() / ".hermes"))
    args = ap.parse_args()
    repo, home = Path(args.repo), Path(args.home)

    print("# checkout:", repo)
    print("HEAD      :", run(["git", "rev-parse", "HEAD"], cwd=repo))
    print("branch    :", run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo))
    dirty = run(["git", "status", "--porcelain"], cwd=repo)
    print("worktree  :", "clean" if not dirty else f"DIRTY\n{dirty}")
    print("stash     :", run(["git", "stash", "list"], cwd=repo) or "(none)")
    fetch_head = repo / ".git" / "FETCH_HEAD"
    if fetch_head.exists():
        print("behind    :", run(["git", "rev-list", "--count", "HEAD..FETCH_HEAD"], cwd=repo),
              "commits (vs last fetch; run `git fetch origin main` for a fresh number)")

    marker = home / ".hermes-update-in-progress"
    sidecar = Path(str(marker) + ".lock")
    print("\n# update lock state")
    print("marker    :", marker, "exists=" + str(marker.exists()))
    if marker.exists():
        body = marker.read_text(errors="replace")
        print("marker body (pid / started_at / identities):\n" + body.rstrip())
        pid = body.splitlines()[0].strip() if body.splitlines() else ""
        if pid.isdigit():
            alive = run(["ps", "-p", pid, "-o", "pid="])
            print(f"  owner pid {pid}: {'ALIVE' if alive else 'dead'}")
    print("marker .lock sidecar:", "absent" if not sidecar.exists() else lock_held(sidecar))
    ck = repo / ".git" / "hermes-update.lock"
    print("checkout lock:", ck, "->", lock_held(ck))
    print("emergency state.db backups present:",
          len(list(home.glob("state.db.pre-update-emergency-*.bak"))))

    py = repo / "venv" / "bin" / "python"
    if py.exists():
        code = (
            "import sys,json;sys.path.insert(0,%r);"
            "from hermes_cli import update_lock as ul;"
            "print(json.dumps({'marker_path':str(ul.update_marker_path()),"
            "'marker_exists':ul.update_marker_path().exists(),"
            "'checkout_lock_held':ul.checkout_lock_held(%r),"
            "'update_in_progress':ul.update_in_progress(%r),"
            "'live_holder':str(ul.read_live_update(install_root=%r))},default=str))"
            % (str(repo), str(repo), str(repo), str(repo))
        )
        out = run([str(py), "-c", code], cwd=repo)
        print("\n# authoritative (hermes_cli.update_lock)")
        print(out)

    print("\n# fix version in this tree")
    print("_WHOLE_SECOND_CT occurrences:",
          run(["grep", "-c", "_WHOLE_SECOND_CT", str(repo / "hermes_cli" / "update_lock.py")]))
    print("\n判据：若失败日志被点名的 PID == handoff 日志里的 "
          "'update marker names its custodian pid <PID>' → 自锁，走终端 "
          "`~/.local/bin/hermes update`；否则按真并发等它结束。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
