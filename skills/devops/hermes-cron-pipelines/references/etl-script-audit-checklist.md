# ETL Script Audit Checklist

A re-usable checklist for auditing a cron-driven Python ETL script that reads from an external API and writes to SQLite. Use as a reference when a user asks you to "review," "audit," or "inspect" a data-pipeline script.

---

## 1. API Key / Credential Security

- [ ] Key files stored with `0600` permissions (owner-only read/write)
- [ ] Key read via `open(f).read().strip()` with length/format validation
- [ ] No key ever printed to stdout/stderr or logged
- [ ] Key rotation / dual-key support present (round-robin between multiple keys)
- [ ] Error message on missing key exits cleanly (not crashing with traceback)

## 2. Shell Wrapper Script

- [ ] Uses `set -euo pipefail` for strict error handling
- [ ] Pre-flight check: verifies Python script exists (`[ -f "$SCRIPT" ]`) before running
- [ ] Pipe protection: uses `|| true` on piped commands to prevent `set -o pipefail` silent exits
- [ ] Captures `PIPESTATUS[0]` immediately after piped command (e.g., `$PYTHON script.py 2>&1 | tee -a log`)
- [ ] Uses `trap cleanup EXIT` to remove temp files
- [ ] Resolves script directory via `${BASH_SOURCE[0]}` for portability
- [ ] Log rotation: daily file (`job_YYYYMMDD.log`) or `newsyslog` config (not unbounded single-file append)
- [ ] Stderr redirected: `2>&1 | tee -a`
- [ ] Exit code propagated correctly

## 3. Python ETL Core

- [ ] Schema alignment: `PRAGMA table_info()` column list matched against INSERT column list (no `total_inflow`/`total_outflow` dangling references)
- [ ] `data_source` handling: not hardcoded in a way that erases other sources' origin tags
- [ ] `INSERT OR REPLACE` PK exists and is correct — verified against actual table schema
- [ ] `last_insert_rowid()` / `lastrowid` captured correctly from cursor, not from a separate `execute()` call
- [ ] Uses `etl_helpers.etl_run()` context manager or equivalent for run tracking
- [ ] Uses `etl_runs` table for status (not writing to orphan files like `failed_dates.txt`)
- [ ] Idempotent: re-running the same date produces no duplicates and no data loss
- [ ] Partial-failure safe: if the script dies mid-batch, re-running recovers correctly

## 4. Error Handling & Resilience

- [ ] HTTP request timeout set (not relying on system default)
- [ ] Retries with backoff for transient API failures
- [ ] Rate limiting: respects API provider request limits (sleep between batches)
- [ ] Graceful degradation: if primary source fails, tries fallback (or reports clearly)
- [ ] API error response bodies not leaked to log (may contain secrets)

## 5. Ops & Monitoring

- [ ] Dry-run mode (`--dry-run` flag that skips INSERT and prints summary)
- [ ] Meaningful per-stock progress output (not just "ok" or empty)
- [ ] Final summary line: `total=X ok=Y fail=Z elapsed=Ts`
- [ ] Log timestamp format present and consistent
- [ ] No orphan files written but never read (check all `open("...", "a")` calls)

## 6. Cron Integration

- [ ] Cron schedule avoids overlap with other jobs writing to same DB (≥1h gap recommended)
- [ ] Script path in crontab matches actual filesystem location
- [ ] STDOUT redirect in cron entry matches log file path
- [ ] Delivery mode chosen correctly (`origin` for user-facing, `local` for silent ops)
- [ ] If consolidating into daily morning report: output is parseable by aggregator script

## 7. Cross-Pipeline Coordination

- [ ] Multiple cron jobs writing to the same table use staggered schedules
- [ ] Compound PK `(entity_code, date, data_source)` considered if per-source rows are needed
- [ ] OR separate pipelines update disjoint column sets via UPSERT/MERGE
- [ ] Downstream queries know which `data_source` to filter on

---

## Quick-Reference: Common DB Schema Mismatches

| Symptom | Likely Cause |
|---------|-------------|
| `sqlite3.OperationalError: table <fund_flow_table> has no column named total_inflow` | INSERT lists column that doesn't exist in `PRAGMA table_info()` |
| `sqlite3.OperationalError: table <fund_flow_table> has 27 columns but 29 values were supplied` | INSERT value count exceeds actual column count |
| `data_source` flips between '<vendor_a>' and '<vendor_b>' on re-run | `INSERT OR REPLACE` overwrites entire row including metadata |
| `last_insert_rowid()` returns 0 or wrong run_id | Used in a separate `execute()` call instead of `cur.lastrowid` |
| `failed_dates.txt` has 100s of lines but script never reads it | Orphan file — written to but never consumed |
| Script takes 3x expected time on Monday | API rate limiting after weekend backfill backlog; no break between batches |

## 附录：Python ETL Script Antipatterns（迁移自 SKILL.md，2026-10-17）
### Python ETL Script Antipatterns

**🔴 Schema mismatch between INSERT and actual table columns.**
The INSERT statement references columns that don't exist in the table. SQLite throws `OperationalError` at runtime, the script crashes, and the cron logs show an opaque failure.
- **Fix**: Before the INSERT, run `PRAGMA table_info(table_name)` and diff the column set against the INSERT column list. Use `INSERT INTO t (col1, col2) VALUES (?, ?)` with only known-good columns.

**🔴 Hardcoded `data_source` in INSERT OR REPLACE erases origin info.**
`INSERT OR REPLACE` replaces the *entire* row. If one pipeline sets `data_source='<vendor_a>'` and another sets `data_source='<vendor_b>'`, the second run overwrites the first's data_source tag. Downstream queries can no longer tell which source originally provided the data for each column.
- **Fix**: Use a **MERGE / UPSERT** strategy for partial updates: `SELECT` existing data → `UPDATE` only the fields you fill → preserve the original `data_source`. Or maintain separate rows by `(entity_code, date, data_source)` with a compound PK.

**🔴 `last_insert_rowid()` used in a separate `execute()` call.**
```python
conn.execute("INSERT INTO etl_runs (...) VALUES (...)")
conn.execute("UPDATE etl_runs SET finished_at = ... WHERE rowid = last_insert_rowid()")
```
SQLite's `last_insert_rowid()` is connection-scoped and returns the rowid of the *most recent successful INSERT on that connection*. If any other insert happened between the two execute calls, the `WHERE` matches the wrong row or 0. This is a latent bug — it usually works in testing because no other inserts compete in a simple script.
- **Fix**: Capture `lastrowid` from the cursor object immediately after the INSERT:
  ```python
  cur = conn.execute("INSERT INTO ...")
  run_id = cur.lastrowid   # ← correct
  ```
  Or better, use `etl_helpers.etl_run()` which handles this correctly.

**🟡 Writing to a file that is never read.**
Pattern: `with open("failed_dates.txt", "a") as f: f.write(failed_date + "\\n")` — but the file is only ever written to, never read back by any code path. The file grows unbounded and serves no purpose, creating confusion about intent.
- **Fix**: Either (a) read it back before the next run to skip retried dates, (b) use `etl_runs` table instead, or (c) remove the write entirely.

**🟡 `print()` as the sole logging mechanism.**
`print()` goes to stdout, which cron captures. But there's no structured context (timestamp, log level, run_id). Debugging a crash requires correlating print output with the failing stock/date.
- **Fix**: Use `etl_helpers.etl_run()` context manager which provides `run.log(msg)` with timestamps, run_id linking, and auto-log-tail capture.

**🟡 No dry-run mode.**
Every invocation hits an external API and mutates the database. There's no way to preview what would be inserted or skipped.
- **Fix**: Add `--dry-run` flag. When set, skip `INSERT` calls and print a summary line instead: `[DRY-RUN] would insert N rows for YY-MM-DD`.

**🔴 "Yesterday-Only" incremental collection trap — `< TODAY` never reaches the current day.**

When an incremental data collection script queries the `trade_cal` (or equivalent) for "the latest date strictly less than today" (`cal_date < TODAY`), it **permanently** lags one day behind — even if the upstream API has already published today's data by the time the cron runs.

**Concrete example (discovered 2026-07-16):**

```python
# <sector_flow_collector>.py — Tushare <vendor_c> sector <fund_flow>

def get_prev_trade_day():
    # Finds the PREVIOUS trade day, never today
    cur.execute("SELECT cal_date FROM trade_cal WHERE cal_date < ? AND is_open = '1' ...", (TODAY,))
    return row[0]   # ← returns yesterday

# Main logic at 18:45:
target_date = get_prev_trade_day()   # = 20260715 (yesterday)
latest_in_db = 20260715
need_fetch = target_date > latest_in_db   # False → SKIP
```

Result: **today's data (20260716) is never fetched**, even though the vendor's intraday flow data is available by 17:00–19:00 and the cron runs at 18:45. The script runs every day but never catches up.

**Variant — `= TODAY` with late-published data**: A related but distinct trap. Instead of `< TODAY`, the script uses `= datetime.now()` but the upstream API publishes data **after** the cron's scheduled time. Example: <margin_table> script ran at 18:35 and fetched `20260723`, but Tushare's margin data wasn't published until 19:00+ — so it wrote 0 records. Next day it still only looks at `= TODAY`, so it writes 0 again forever. The data sits available but is never collected.

**Detection**: Cron log shows `✅ YYYYMMDD: 写入0条` repeatedly for consecutive days. Tushare API direct query confirms data exists for those dates.

**Fix pattern — gap-fill via trade_cal walk**: Instead of always fetching `datetime.now()`, start from the DB's latest record and walk `trade_cal` forward to find the first unfilled gap:
```python
latest = get_latest_date(conn)   # MAX(event_date) from target table
today = datetime.now().strftime('%Y%m%d')
   
# Walk trade_cal from latest+1 to today, find first missing gap
target = None
rows = conn.execute("""
    SELECT cal_date FROM trade_cal
    WHERE cal_date > COALESCE(?, '00000000')
      AND cal_date <= ? AND is_open='1'
    ORDER BY cal_date
""", (latest, today)).fetchall()
for row in rows:
    d = row[0]
    have = conn.execute(
        "SELECT COUNT(*) FROM target_table WHERE event_date=?",
        (d,)
    ).fetchone()[0]
    if have < expected_count:
        target = d
        break
```
This ensures the script always finds and fills the earliest gap, regardless of when the cron ran or how many days were missed. Each run fills one day; subsequent runs advance to the next gap.

**Root cause:** The author assumed data is never ready on the same day, or designed for a "process yesterday's data tomorrow morning" workflow. But the actual data readiness window overlaps with the cron's runtime.

**Fix patterns (choose one):**

| Approach | Code change | Risk |
|----------|------------|------|
| **Try today first** | Add a second query: `SELECT cal_date FROM trade_cal WHERE cal_date <= TODAY AND is_open = '1' ORDER BY cal_date DESC LIMIT 1`. Try today first; if the API returns empty, fall back to yesterday. | Low — idiomatic retry pattern |
| **Dual fetch** | Call the API for both `TODAY` and `get_prev_trade_day()`. Accept whichever returns non-empty (or union them). | Low — slightly more API calls |
| **Explicit cron date** | Remove auto-detection entirely; cron passes the target date as `--date 20260716`. Script no longer guesses. | Medium — cron schedule must be updated when market data readiness changes |

**Detection:** For any `no_agent` cron script that uses `< TODAY` or `< date('now')` in its date selection logic, check whether the upstream data source is actually ready by the cron's scheduled time. If it is, the strict-less-than is silently losing the current day.

**Where it hides:** Look for these patterns in incremental data scripts:
```sql
WHERE cal_date < date('now')           -- ← strict less-than, never today
WHERE event_date < ?                    -- ← strict less-than passed via parameter
cal_date < TODAY                        -- ← same pattern in Python
```

**The correct general pattern** for incremental data collection when the cron runs AFTER data is published:

```python
# Try today first, fall back to previous trade day
today_str = datetime.now().strftime('%Y%m%d')
target = trade_cal_query("cal_date <= ? AND is_open = '1'", (today_str,))
```


## 附录：Post-Import Safeguards Pattern（迁移自 SKILL.md，2026-10-17）
### Post-Import Safeguards Pattern

After importing data, add layered safeguards to catch silent failures. The `<sector_flow_collector>.py` fix combined five specific checks:

| Safeguard | What it catches | Implementation |
|-----------|----------------|---------------|
| **Gap detection** | Tushare skipped a trading day (partial backfill) | Query `trade_cal` between `latest_db` and `target_date`, count gaps. Warn if >1 missing |
| **Fallback chain** | Today's API data not yet ready | Try `TODAY` first; if API returns 0 rows and no `--date` was passed, re-try `get_prev_trade_day()` |
| **Row-count validation** | API returned partial/truncated data | After insert: if `cnt_s > 0 and cnt_s < 300`: warn "expected ~382, got {cnt}" |
| **`--date` override** | Manual backfill or cron schedule change | `argparse --date YYYYMMDD` bypasses auto-detection entirely |
| **Log-the-fix** | Silent skip (no-one notices the data is 1 day behind) | Print target, latest, and gap count to stdout — cron captures it |

**Sequence in a well-guarded script:**
```python
# 1. Auto-detect or accept --date
if args.date:
    target = args.date
else:
    target = get_target_date(pro)  # try today first

# 2. Gap warning
warn_if_gap_exists(latest_db, target)

# 3. Skip if nothing to do
if target <= latest_db: raise SystemExit(0)

# 4. Fetch
cnt = fetch_and_save(pro, target, ...)

# 5. Fallback if today empty
if cnt == 0 and not args.date and target == TODAY:
    cnt = fetch_and_save(pro, fallback_date, ...)

# 6. Row-count sanity check
if 0 < cnt_s < 300:
    print(f"WARNING: only {cnt_s} rows (expected ~382)")
```

