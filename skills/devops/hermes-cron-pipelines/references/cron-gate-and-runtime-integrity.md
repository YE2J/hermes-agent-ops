# Gates, exit status, and runtime — keeping scheduled pipelines honest

Three failure modes that survive a "the job is green" check. Each is invisible to a wrapper's success banner, so each needs its own testable rule.

## 1. Unifying a gate: a MISSING gate is invisible to a pattern grep

When you standardise a predicate across many scheduled jobs (run only on trading days, only on weekdays, only when the upstream landed), grepping for the OLD implementation (`DOW=`, `date +%u`, `weekday()`) finds only the jobs that implemented it **wrongly**. Jobs that never implemented it at all contain nothing to match, so they stay silently out of scope — and those are exactly the ones still producing the bad rows.

Sweep by the schedule, not by the pattern:

```bash
python3 - <<'PY'
import json, os
d = json.load(open(os.path.expanduser('~/.hermes/cron/jobs.json')))
J = d if isinstance(d, list) else d.get('jobs', d)
J = J if isinstance(J, list) else list(J.values())
for j in J:
    if '1-5' in (j.get('schedule') or {}).get('expr', '') and j.get('enabled'):
        print(j.get('id'), (j.get('schedule') or {}).get('expr'), j.get('script') or j.get('command'))
PY
```

then open each script and ask for the **presence** of the gate (a trading-calendar lookup, or a shared gate helper) rather than the shape of an old one.

- **Re-run this sweep after creating any new scheduled job.** A job created after the sweep is not covered by it and reproduces the defect the sweep removed. Measured twice inside one batch: a gate added to 21 jobs, then a 22nd job created afterwards with no gate at all — and it was already writing rows on a non-trading day.
- Put the gate in **one shared entry point** so "does this script have a gate" is a one-line grep: a shell helper sourced by every wrapper (`trade_day_gate "<job name>"`) plus a CLI for Python callers (`python3 scripts/trade_day.py check <YYYYMMDD>`).
- Decide the calendar-missing state deliberately and give it its own exit code: `0` = run, `3` = not a run day (skip cleanly), `1` = calendar unreadable. Refusing to run when the reference table cannot be read blocks production on a missing table, so the safe default is **run and log the degradation**.
- A gate must convert a non-run day into a *clean skip* (`rc=0`, named in the log), never into a failure — otherwise the gate you just added looks like an outage and every alerting rule built on exit codes misfires.

## 2. A job that fails everything and still exits 0 — fix both halves

Shape: the driver iterates N units, every unit fails, the driver prints a failure summary and exits 0; the wrapper then reports success and the ledger records a good run.

1. **The driver must return non-zero when nothing succeeded** (`ok == 0` ⇒ non-zero; use a second code for partial failure). Until it does, the wrapper — and every "did last night's run work" check downstream — has nothing to act on.
2. **The wrapper must capture that code without letting `set -e` abort the reporting path.** Under `set -e`, a bare failing command terminates the script *before* it prints the failure banner, tails the log, or propagates the code:
   ```bash
   EXIT_CODE=0
   "$PY" "$SCRIPT" "$@" >>"$LOG" 2>&1 || EXIT_CODE=$?
   # ...report using $EXIT_CODE, then:
   exit "$EXIT_CODE"
   ```
   Fixing (1) without (2) leaves the failure message unreachable; fixing (2) without (1) faithfully reports a success code.
3. **Verify with a counterexample on a copy**: force an all-fail run and assert a non-zero exit; force one new unit and assert normal success. A green run proves neither.

Related trap when judging these jobs from the outside: **exit code and a success banner are the wrong instrument whenever the deliverable is countable.** Assert the produced-unit count (`COUNT(*)`, `MAX(date)`, output rows), not `rc`.

## 3. Pin the interpreter the pipeline already uses

A wrapper's `PYTHON=` line is a hidden dependency, and it drifts. Symptom: a script "works for one item and fails for all of them".

- **Enumerate every copy before declaring a third-party patch global.** Patching a library's built-in default (a dead API host, a retry count, a timeout) in one virtualenv leaves every other interpreter's copy untouched, and the next person picks the stale one because a single-item smoke test happened to succeed — it took a code path that did not use the library at all.
  ```bash
  for p in ~/.venv/bin/python3 ~/.pyenv/versions/*/bin/python3 /usr/bin/python3; do
    [ -x "$p" ] && { echo "== $p"; "$p" -c "import <pkg>; print(<pkg>.__file__)"; }
  done
  ```
  then `grep -n "<patched literal>"` inside each reported path's parent directory. Record which copies were patched and which were deliberately left.
- **Prefer the interpreter the pipeline already runs on.** Introducing a new one creates a second copy of every dependency to drift independently — which is precisely how the first copy went stale. Point new wrappers at the same venv as their neighbouring jobs.
- **Validate with the real target script at real batch size**, not by importing the library and not with a one-item run. The interpreter needs *every* import the target uses: the one that has the market-data SDK may lack the scraping library, and a single-item run may never touch the branch that needs it.
- Legacy system interpreters (`/usr/bin/python3` plus `~/Library/Python/*/site-packages`) hold their own copies of user-installed packages. Treat them as a trap: they satisfy `import` and still carry the stale default.

## 4. Reap mirror copies, and watch free space before long writes

Cheap analysis against a multi-GB database runs on a copy (`VACUUM INTO`, `cp`). Those copies land in temp directories, are easy to forget, and are as large as production:

- **Delete the copy in the same card that made it**, and assert the directory is clean afterwards. A leftover pair of ~14 GB mirror databases took the volume to ~130 MB free while other cards were still writing to the production database — an unowned orphan is a live hazard for every subsequent write, not merely disk hygiene.
- **Check free space before a long write** and sweep for orphans when it is low:
  ```bash
  df -h
  find /var/folders -maxdepth 4 -name '*.db' -size +1G 2>/dev/null
  ```
  Confirm the writer is gone (no pid, empty `-wal`) before removing, then re-verify the production artifact's row counts to show nothing was corrupted mid-write.
- **`DELETE` does not reclaim disk.** Row count drops while the file keeps its size until a repack (`VACUUM`), which needs its own approval and free space. Reporting "deleted N rows" beside an unchanged file size invites the conclusion that nothing happened.

## 附录：DB Backup Strategy (Script Job)（迁移自 SKILL.md，2026-10-17）
### DB Backup Strategy (Script Job)

当 cron 任务是 DB 全量备份时，频率和复杂度需要根据数据可重拉性来决定。

#### 备份频率决策矩阵

| 场景 | 推荐频率 | 理由 |
|------|----------|------|
| **数据可重拉**（API 源，如 Tushare/<vendor_a>） | **每月** | 丢失后跑管线即可恢复（6小时全量），每日全量是过度设计 |
| **数据不可重拉**（本地生产数据、用户输入） | **每日** | 丢失不可恢复 |
| **数据源稳定+管线自动**（上述环境） | **每周或每月** | 备份只是"最后一道防线"，日常增量数据由每日管线保证 |

**规则**: 如果管线能自动重拉全量历史，则备份频率可以大幅降低。每月1份全量+保留4份足够。

#### SQLite `.backup` 超时陷阱

6.9GB 的 <db_file> 在外置盘（通过 symlink 访问）时，`.backup` 可能因为**外置盘休眠**而挂起数十分钟，导致 cron 超时：

| 症状 | 根因 | 诊断 |
|------|------|------|
| `Script timed out after 3600s` | 外置盘 `<DATA_VOLUME>/` 被 macOS 磁盘休眠（`pmset disksleep`） | 查询 `pmset -g \| grep disksleep` |
| `exit code 1` 配合 `authorization denied` | macOS TCC 沙箱阻断 cron 对外置盘的 sqlite3 访问 | 用 `/usr/bin/sqlite3` 直接访问目标路径 |
| 只输出 `=== DB 备份开始 ===` 后退出 | `PRAGMA integrity_check` 或 `stat` 失败导致 `set -e` 退出 | 在 integrity_check 前检查 DB 文件可访问性 |

**修复**: 改用 `set -euo pipefail` 保护 integrity_check 环节，或移除外置盘检测逻辑（简化脚本，只备份到内置盘）。

#### 备份脚本简化模式

从每日双写（外置盘+内置盘）改为每月单写（内置盘）时，可以安全移除：

```diff
- set -e                        # 太严格，外置盘TCC失败直接退
- EXT_MOUNTED=0
- [ -d "<DATA_VOLUME>" ] && EXT_MOUNTED=1  # 外置盘检测不可靠
- mkdir -p "$EXT_BACKUP_DIR"                # 双写
- find ... -mtime +30 -delete              # 外置盘清理
+ # 精简后: integrity_check → .backup → 保留最近4份
+ CHECK_RESULT=$(sqlite3 "$DB" "PRAGMA integrity_check;" 2>&1)
+ if [ "$CHECK_RESULT" != "ok" ]; then exit 1; fi
+ sqlite3 "$DB" ".backup '$BACKUP_FILE'" || exit 1
+ ls -t | tail -n +5 | xargs rm -f         # 保留4份月备份
```

**etl_runs 日志**: 备份完成写入一行 `INSERT INTO etl_runs ...` 即可，无需 cron_push_log（备份日志不频繁）。

**参考实现**: `~/.hermes/scripts/db_backup_monthly.sh` — 每月1号03:00执行，保留4份，推送到微信失败通知。

