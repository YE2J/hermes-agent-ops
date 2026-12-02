#!/usr/bin/env python3
"""Controlled repro: why a Desktop hand-off refuses to start its own update.

Hypothesis under test: the macOS hand-off shell records process creation times
from `ps -o lstart` and writes them as WHOLE seconds (`ct:N.000`), while
`hermes_cli.update_lock._incarnation` allows only `_OWN_CREATE_TIME_EPSILON`
(5 ms) when the pid is the checker's own pid -- exactly the delegate case. A
truncated ct therefore reads as a different incarnation, the delegate line is
discarded, the only live partner left is the custodian refresher (a SIBLING of
the updater, neither an ancestor nor HERMES_UPDATE_HANDOFF_PID), and the update
refuses itself with the production message
  "Another Hermes update is already running (started Ns ago, process <PID>)".

Two cases, identical except the delegate ct precision:
  A) posix-style whole-second delegate ct -> expect REFUSED
  B) millisecond delegate ct (psutil)     -> expect ACQUIRED

Run:  <checkout>/venv/bin/python update-lock-selfrefusal-repro.py
(needs psutil, which the checkout venv has).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve()
for _ in range(6):  # walk up to the checkout root
    if (REPO / "hermes_cli" / "update_lock.py").exists():
        break
    REPO = REPO.parent
REPO = str(REPO)

UPDATER = r'''
import json, os, sys, time
sys.path.insert(0, %r)
from hermes_cli import update_lock as ul
go = os.environ["GO_FILE"]
for _ in range(600):
    if os.path.exists(go):
        break
    time.sleep(0.05)
lock = ul.UpdateLock(install_root=os.environ["INSTALL_ROOT"], checkout_first=False)
ok = lock.acquire()
print(json.dumps({
    "acquired": ok,
    "own_pid": os.getpid(),
    "own_ct": ul.process_create_time(),
    "holder_desc": None if ok else ul.describe_holder(lock.holder).splitlines()[0],
}))
lock.release()
''' % REPO


def posix_ct(pid: int) -> str:
    """marker.sh proc_ct() on Darwin: UTC lstart -> epoch, whole seconds."""
    env = {**os.environ, "TZ": "UTC0", "LC_ALL": "C"}
    lstart = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                            capture_output=True, text=True, env=env).stdout.strip()
    secs = subprocess.run(["date", "-j", "-f", "%a %b %e %T %Y", lstart, "+%s"],
                          capture_output=True, text=True, env=env).stdout.strip()
    return f"{int(secs)}.000"


def run_case(name: str, delegate_ct_mode: str) -> dict:
    tmp = tempfile.mkdtemp(prefix=f"updlock-{name}-")
    os.makedirs(os.path.join(tmp, ".git"), exist_ok=True)
    env = {**os.environ, "HERMES_HOME": tmp}
    marker = subprocess.run(
        [sys.executable, "-c",
         "import sys;sys.path.insert(0,%r);from hermes_cli import update_lock as ul;"
         "print(ul.update_marker_path())" % REPO],
        capture_output=True, text=True, env=env).stdout.strip()

    refresher = subprocess.Popen(["sleep", "120"])   # the sibling custodian
    go = os.path.join(tmp, "go")
    updater = subprocess.Popen(
        [sys.executable, "-c", UPDATER],
        env={**env, "HERMES_UPDATE_HANDOFF_PID": str(os.getpid()),
             "GO_FILE": go, "INSTALL_ROOT": tmp},
        stdout=subprocess.PIPE, text=True)
    time.sleep(0.5)

    owner_ct = posix_ct(refresher.pid)
    if delegate_ct_mode == "posix":
        delegate_ct = posix_ct(updater.pid)
    else:
        import psutil
        delegate_ct = "%.3f" % psutil.Process(updater.pid).create_time()

    with open(marker, "x") as fh:
        fh.write(f"{refresher.pid}\n{int(time.time())}\nct:{owner_ct}\n"
                 f"delegate:{updater.pid} ct:{delegate_ct}\n")
    open(go, "w").close()

    out, _ = updater.communicate(timeout=90)
    refresher.kill()
    return {"case": name, "delegate_ct_mode": delegate_ct_mode,
            "owner(pid,ct)": [refresher.pid, owner_ct],
            "delegate(pid,ct)": [updater.pid, delegate_ct],
            "updater_result": json.loads(out.strip().splitlines()[-1])}


if __name__ == "__main__":
    print(json.dumps([run_case("posix-ct", "posix"),
                      run_case("millisecond-ct", "precise")],
                     indent=2, ensure_ascii=False))
