# Shell Wrapper Hygiene

> 2026-10-17 从 SKILL.md 下沉；原文逐字节搬迁，未改写。

## 附录：Shell Wrapper Hygiene（迁移自 SKILL.md，2026-10-17）
### Shell Wrapper Hygiene

Every cron-wrapping shell script should handle these:

| Pattern | Pitfall | Fix |
|---------|---------|-----|
| `set -euo pipefail` | `PIPESTATUS` is lost after `set -e` | Capture it: `RC=${PIPESTATUS[0]}` immediately after the piped command |
| `tee -a` logging | No log rotation → file grows unbounded | Use `>> "$LOG_DIR/job_$(date +%Y%m%d).log" 2>&1` (daily rotation) or add `newsyslog` config |
| `mktemp` cleanup | Temp files survive crash/reboot | Add `trap cleanup EXIT` and `rm -rf "$TMPDIR"` in cleanup |
| Hardcoded script paths | Script moves, cron silently stops working | Use `SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"` at top of script |
| Multi-line inline Python | Escaping errors, fragile quoting | Write Python to a temp `.py` file, then `$PYTHON "$TMPFILE"` |

**Canonical shell wrapper template** (applicable to any Python cron job):

```bash
#!/bin/bash
# wrapper.sh — canonical cron wrapper for Python data-pipeline scripts
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_DIR="$HOME/.logs"
mkdir -p "$LOG_DIR"
PYTHON="/usr/bin/python3"
PY_SCRIPT="$SCRIPT_DIR/etl_job.py"
LOG_FILE="$LOG_DIR/$(basename "$PY_SCRIPT" .py)_$(date +%Y%m%d).log"

cleanup() { local rc=$?; exit $rc; }
trap cleanup EXIT

# Run, capture PIPESTATUS immediately
$PYTHON "$PY_SCRIPT" 2>&1 | tee -a "$LOG_FILE"
RC=${PIPESTATUS[0]}
echo "$(date '+%Y-%m-%d %H:%M:%S') [END] exit=$RC" >> "$LOG_FILE"
exit $RC
```

