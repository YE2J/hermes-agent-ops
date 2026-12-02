# Append-Only Time-Series Page Pattern

> 2026-10-17 从 SKILL.md 下沉；原文逐字节搬迁，未改写。

## 附录：Append-Only Time-Series Page Pattern（迁移自 SKILL.md，2026-10-17）
### Append-Only Time-Series Page Pattern

For pages that accumulate daily/weekly entries (e.g., fund-flow trackers, daily reports):

- Add a new section at the bottom: `## YYYY-MM-DD — [Status Signal] Title`
- Status emoji: `🚀` (recovered/resumed), `⚠️` (stale), `✅` (fresh), `🔴` (broken)
- First line: bold status summary with duration
- Include comparison with prior period data
- The `updated:` frontmatter gets bumped regardless

⚠️ **Patch-tool caveat for append-only pages:** When multiple log entries contain overlapping text strings (e.g., "收盘", "资金流（业务示例）: 🟢", "数据管线总览"), `patch`'s fuzzy matching may match the wrong occurrence (error: "Found 2 matches"). Mitigations:
  - **Add more surrounding context lines** in `old_string` to make the match unique
  - Use `replace_all=true` when the pattern should apply to all occurrences
  - For critical formatting fixes near the end of a file, use `read_file` + `write_file` (full overwrite) instead of `patch`
  - **Prefer `patch` for additions** (appending new content after a unique anchor) over modifications to existing repeated text

🔴 **`replace_all=true` on append-only pages with repeated section headers causes silent content duplication.** If the file has N identical section headers (e.g., a "数据管线总览" table that appears after every date section), `replace_all=true` appends the new content after EVERY occurrence, multiplying it N times. The duplicates appear in the middle of the file — easy to miss in a diff.
  - **Detection**: Check file line count after the update; if it increased by more than expected, grep for the new section header to count occurrences
  - **Cleanup**: `re.findall(entry_pattern, content)` → keep only the last match → `re.sub()` the rest with only the first match removed. See 2026-07-24 llm-wiki cron session for the exact Python fix pattern
  - **Prevention**: Use the LAST unique paragraph/table row of the file as the anchor — guaranteed singular by file position even if identical text appears earlier

🔴 **Always discover DB schema before querying in cron mode.** Column names differ from expectations — never guess. Run:
  ```bash
  sqlite3 db.db "PRAGMA table_info(table_name);"
  ```
  Known mismatches in this user's `<db_file>`:
  - `<price_table>`: column is `date` (not `event_date`)
  - `<fund_flow_table>`: column is `date` (not `event_date`), values in **元** (convert to 亿 via `/100000000.0`)
  - `<index_table>`: column is `event_date` (not `date`)
  - `<valuation_table>`: column is `run_date` (not `batch_date`)
  - `stock_name_map` exists; `stock_basic` does NOT — use `entity_code` + `stock_name`
  - `<margin_table>`: `event_date` is YYYYMMDD format (integer), 2-3 trading days behind (weekend delay)
  Cross-check every new table against these patterns before writing queries.

For status-dashboard pages that show latest state (e.g., daily market dashboard):

- Rewrite the entire page each time
- Keep a "data pipeline status" table near the top showing all source dates
- Track standing issues (stalled days, recent recovery)

