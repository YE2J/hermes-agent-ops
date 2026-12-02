# Coordinating Multiple Pipelines Writing to the Same Table

> 2026-10-17 从 SKILL.md 下沉；原文逐字节搬迁，未改写。

## 附录：Coordinating Multiple Pipelines Writing to the Same Table（迁移自 SKILL.md，2026-10-17）
### Coordinating Multiple Pipelines Writing to the Same Table

When multiple cron jobs write to the same SQLite table (e.g., `<fund_flow_table>` from both `<vendor_a>` and `<vendor_b>` pipelines):

1. **Stagger cron schedules** — leave ≥1h gap between jobs that write to the same table. SQLite's WAL mode handles reads fine, but concurrent writes can deadlock.
2. **Use separate `data_source` values** — and accept the partial-overwrite limitation, or
3. **Use a compound PK** `(entity_code, date, data_source)` so each source gets its own row, then merge at query time with `COALESCE` or priority ordering.
4. **Verify column alignment** before deploying a new pipeline — run `PRAGMA table_info()` and diff your INSERT's column list.

#### ⚠️ PK Transition Constraint: Stop Old Before Starting New

If the table's PK is `(entity_code, date)` **without** `data_source`, then `INSERT OR REPLACE` from two different pipelines will **overwrite each other's rows entirely** — including the `data_source` tag. This is not a bug; it's how `INSERT OR REPLACE` works when PKs collide.

**This means you cannot safely run two pipelines concurrently writing to the same (entity_code, date) scope if the PK doesn't include data_source.**

Correct transition when switching sources:

```
Step 1: DISABLE (comment out) the old source cron first
Step 2: Wait one cycle to confirm no new writes from old source
Step 3: Enable the new source cron
Step 4: Verify new data has correct data_source tag
Step 5: Keep old script file (only disable cron launch) for fallback
```

**Do NOT dual-run.** If you must validate the new source without stopping the old one, write them to disjoint date ranges (old source writes history, new source writes today) or use different PK values.

