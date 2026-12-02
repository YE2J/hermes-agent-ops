# Consolidated Cron Delivery Pattern — 每日晨报

## 问题

多个 cron 同时 `deliver: origin` 推送到微信时触发 iLink 30s cooldown 限流。散列调度（方案B）只能缓解不能根治，且用户被多轮消息轰炸。

## 方案

**1 条晨报 = N 个 cron 的聚合结果。**

### 架构

```
cron A (00:00, deliver: local)  ─┐
cron B (00:10, deliver: local)  ─┤
cron C (03:00, deliver: local)  ─┤
cron D (08:30, deliver: local)  ─┤
...                              ─┤
                                  ├──→ ~/.hermes/cron/output/<id>/YYYY-MM-DD_HHMMSS.md
                                  │
                                  ▼
          ~/.hermes/scripts/<morning_report>.sh
                    ↓ no_agent=true, deliver=origin
          每天 10:00 一条微信推送
```

### 脚本要点

**路径**: `~/.hermes/scripts/<morning_report>.sh`

**核心逻辑**:
1. 遍历各 cron 的 output 目录，取最新一份 `.md` 文件
2. 用 `grep` / `sed` 抽取关键摘要行（不读全文）
3. 输出结构化文本，作为 cron 的交付内容

**macOS 兼容注意事项**:
- 不用 `grep -oP`（macOS 原版 grep 不支持 Perl 正则）
- 不用 `set -euo pipefail`（`grep` 无匹配返回 1 会中断脚本）
- 用 `|| true` 兜底 grep 的退出码
- 用 `echo` 和 `set -u` 替代 `set -euo pipefail`
- 路径用 `~` 展开，不用绝对路径

### 注册 cron job

```bash
hermes cron action=create \
  name="每日晨报推送" \
  schedule="0 10 * * *" \
  script="<morning_report>.sh" \
  no_agent=true \
  deliver=origin
```

### 各 cron 的 output 目录映射

| 数据源 | job_id (前12位) | 提取字段 |
|--------|----------------|---------|
| 行情采集 | `fda7975b8524` | ✅ 写入总结行 |
| 资金流（业务示例） | `209c43908019` | 更新条数、日期范围、数据源 |
| DB 备份 | `df2e4b24d5f8` | 备份完成行 |
| 估值状态 | `8260f871c2c8` | 失败任务数 |
| CSRC 案例 | `2e89791a416c` | 总案例数 |
| 热门板块（业务示例） | `29f36877421b` | 是否昨日更新 |
| Coze/Hermes 日报 | `quant_shared/` | 日报文件是否存在 |

### Cron job 生命周期

- **Active jobs** are listed in `~/.hermes/cron/jobs.json`
- **Historical output** persists in `~/.hermes/cron/output/<job_id>/` even after a job is removed from jobs.json
- The scheduler only runs jobs from `jobs.json`; output directories are never auto-cleaned
- When checking "did this cron run", check BOTH `jobs.json` (active) AND `cron/output/` (history)

## 附录：Async Retry Queue with Exponential Backoff（迁移自 SKILL.md，2026-10-17）
### Async Retry Queue with Exponential Backoff

**⚠️ 2026-07-03: This pattern is now DEPRECATED for morning reports.** The single-script approach is simpler — one Python script queries the local DB directly, no pending queue, no retry crons. The retry queue pattern is preserved for cases where delivery genuinely depends on channel availability (e.g., pushing pre-generated content to an unreliable API).

**Problem:** If a single push attempt fails, LLM-driven retries within the same cron run *reset* the iLink server cooldown — each retry consumes a new allowance, extending the penalty window.

**Solution:** Separate data collection from delivery. Use a **pending queue** that collects reports locally. Dedicated retry crons with exponential backoff attempt delivery at safe intervals.

**Architecture:**

```
07:00 → no_agent script → collect data → save to pending/ (deliver: local)
07:02 → no_agent script → health check → if healthy: push pending report (deliver: origin)
08:00 → retry cron #1    → health check → if healthy: push still-pending report
09:00 → retry cron #2    → exponential backoff check
```

**Pending queue directory layout:**

```
~/.hermes/delivery/pending/
  ├── 2026-07-02_晨报.md             ← report awaiting delivery (remains until .abandoned)
  ├── 2026-07-02_晨报.retry_count     ← retry attempt counter (0, 1, 2, 3)
  ├── 2026-07-02_晨报.first_attempt   ← epoch timestamp of first retry
  ├── 2026-07-02_晨报.abandoned       ← abandoned after ≥3 retries
```

**⚠️ CRITICAL: Do not mark `.done` before delivery confirmation.**

Cron delivery with `no_agent=true` is **asynchronous** — the script writes stdout, the cron framework attempts delivery *after* the script exits. The script cannot know whether the push succeeded. Therefore:

- **NEVER** move or delete the `.md` file inside the delivery script — the file stays in pending regardless of delivery outcome
- Track retry attempts via `.retry_count` (incremented after each output) and `.first_attempt` (timestamp of first attempt)
- The delivery script outputs `[SILENT]` and exits 0 when: (a) no pending file exists, (b) channel unhealthy, (c) not yet time for next retry (backoff not met)
- When the channel recovers, the retry cron finds the same `.md` file, performs a health check, and attempts delivery with the next backoff interval
- After 3 failed attempts, rename to `.abandoned` — the report is genuinely lost

**Consequence of premature `.done` marking:** The script marks the report as done, the delivery fails (rate-limited), and the retry cron scans pending — finds nothing — silently skips. The report is lost forever.

**Backoff schedule:**

| Retry # | Min interval | Next cron |
|---------|-------------|-----------|
| 0 | — | Initial push at 07:02 |
| 1 | 30 min | 08:00 |
| 2 | 60 min | 09:00 |
| 3+ | 120 min | Abandoned after 3 failures |

**Delivery retry script** (`scripts/delivery_retry.sh`):

```
# Find oldest pending report
LATEST=$(find "$PENDING_DIR" -name "*_晨报.md" -print0 | sort -z | head -1)
# Check health — exit [SILENT] if not healthy
# Check retry count — exit [SILENT] if ≥3
# Check backoff interval — exit [SILENT] if too soon
# Output report to stdout → cron delivers to WeChat
```

The script uses `[SILENT]` for three distinct skip reasons: no pending report, channel unhealthy, or not yet time for the next retry. This keeps the retry window clean without spam.

**When the channel recovers**, the async queue drains naturally — the first healthy retry cron pushes the oldest pending report and starts cooldown. Subsequent crons skip because the pending directory is empty.

See `scripts/delivery_retry.sh` for the complete implementation.


## 附录：Consolidated Daily Delivery Pattern（迁移自 SKILL.md，2026-10-17）
### Consolidated Daily Delivery Pattern

When multiple cron jobs all have `deliver: origin` pushing to the same platform (especially WeChat), rate limiting is inevitable even with staggered schedules. The **consolidated delivery** pattern solves this by aggregating all cron outputs into a single daily push.

**⚠️ 2026-07-03: This pattern is superseded for morning reports by the v5 self-contained Python approach** (single-script self-contained Python approach). The consolidated pattern works when you have many independent pipeline crons that each produce a small piece. But when the morning report's data all lives in one local DB, a single Python script is simpler and more reliable — no pending queue, no retry crons, no aggregation step.

**Pattern:**

1. **Keep individual cron jobs as `deliver: local`** — they run, produce data, but don't push
2. **Create a single aggregation script** that reads the latest output from each cron job's `~/.hermes/cron/output/<job_id>/` directory
3. **Register ONE cron job** at the user's preferred morning time with `deliver: origin` — this single push carries all the information

**Script structure (bash):**
```bash
#!/bin/bash
# <summary>.sh — Cron: "0 10 * * *", no_agent=true, deliver=origin

# Helper: get latest file for a cron job
latest_cron() { ls -t "$HOME/.hermes/cron/output/$1"/*.md 2>/dev/null | head -1; }

echo "📋 Daily Summary"

# Read each cron's latest output
stock=$(latest_cron "fda7975b8524")
[ -n "$stock" ] && grep -E "total|written|success" "$stock"

# ... repeat for each cron job ...

echo "—— Details saved locally"
```

**Key design decisions:**
- **`no_agent: true`** — deterministic, fast, no LLM cost
- **Script parses existing output files** — doesn't re-run the pipelines, just reads their last output
- **Single `deliver: origin`** — only one push per day, won't trigger rate limiting
- **Output includes source paths** — user knows where to find the full report

**Concrete example:** `~/.hermes/scripts/<morning_report>.sh` aggregates 7 cron sources (stock quotes, <fund_flow>, DB backup, valuation, CSRC cases, hot sectors, daily reports) into one WeChat message at 10:00 daily.

See `references/consolidated-delivery-pattern.md` for the full script and step-by-step setup.

