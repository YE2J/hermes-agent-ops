# iLink Rate Limit Fix — Design Summary

## Problem
iLink rate limiting (30s cooldown) blocks morning report WeChat pushes. Root cause: DNS transient failure → 5 gateway retries → iLink server-side rate limit → subsequent cron runs reset cooldown → lock.

| Metric | Count |
|--------|-------|
| Rate limit hits in logs | 91 |
| Preceding DNS failures | 148 |

## Architecture

```
07:00 → no_agent script → collect data → save to pending/ (deliver: local)
07:02 → health check → if healthy: push pending (deliver: origin), else cache
08:00 → retry #1 (30min backoff) → health check → push if healthy
09:00 → retry #2 (60min backoff) → health check → push if healthy
12:00 → cleanup expired markers
```

## New Scripts (in `scripts/`)

| Script | Purpose |
|--------|---------|
| `ilink_health.sh` | Pre-flight: DNS + TCP + recent rate-limit check. Exit 0/1/2/3 |
| `delivery_retry.sh` | Pending queue drainer with exponential backoff |
| `dns_harden.sh` | Daily DNS pre-cache for macOS launchd environments |
| `cleanup_delivery.sh` | Expire old markers, alert on ≥3 abandoned reports in 7 days |

## Priority

| Item | Priority | Status |
|------|----------|--------|
| Pre-flight health check | P0 | ✅ `ilink_health.sh` + `delivery_retry.sh` |
| Async retry queue | P0 | ✅ `delivery_retry.sh` + cron entries |
| DNS caching | P1 | ✅ `dns_harden.sh` |
| Email fallback | P1 | ⬜ Needs msmtp + config |
| Gateway auto-recovery | P2 | ⬜ Future |
| Telegram fallback | P3 | ⬜ If configured |

## Key Design Decisions

- **Stop hammering cooldown**: Try once per cron tick, never retry in-loop
- **`[SILENT]` suppression**: `no_agent=true` scripts output `[SILENT]` when unhealthy → cron skips delivery
- **Exponential backoff over fixed intervals**: 30min → 60min → 120min → abandon at 3 retries
- **Pending queue FIFO**: Oldest report gets delivered first when channel recovers

## 附录：Pre-Flight Health Check Pattern（迁移自 SKILL.md，2026-10-17）
### Pre-Flight Health Check Pattern

Before any `deliver: origin` cron pushes to WeChat, run a **pre-flight health check** to avoid wasting retry quota on a dead channel. This prevents the cascade: DNS dead → 5 retries → iLink rate limited.

**Health check script** (`scripts/ilink_health.sh`):

Three-layer check returning a numeric exit code:

```bash
# Returns: 0=healthy, 1=DNS failure, 2=TCP failure, 3=rate-limited recently
HEALTH_EXIT=$("$HOME/.hermes/scripts/ilink_health.sh")
```

| Exit code | Meaning | Action |
|-----------|---------|--------|
| 0 | ✅ Healthy | Proceed with delivery |
| 1 | ❌ DNS failure | Skip WeChat, cache for retry cron |
| 2 | ❌ TCP failure | Skip WeChat, cache for retry cron |
| 3 | 🔴 Rate-limited recently | Defer for ≥15min; stop hammering |

**The `[SILENT]` suppression pattern:** When a `no_agent=true` script detects an unhealthy channel, output exactly `[SILENT]` and `exit 0`. The cron system sees empty/trivial stdout and **suppresses delivery entirely** — no push attempt, no failed send log:

```bash
#!/bin/bash
# retry script stub
HEALTH_EXIT=$("$HOME/.hermes/scripts/ilink_health.sh")
if [ "$HEALTH_EXIT" -ne 0 ]; then
  echo "[SILENT]"
  exit 0
fi
```

**DNS caching hardening for macOS launchd:** The gateway process may use a different DNS context than the terminal (`launchd` vs interactive shell). Pre-cache DNS records daily at 00:00:

```bash
# ~/.hermes/scripts/dns_harden.sh — pre-cache key hosts
for HOST in ilinkai.weixin.qq.com api.openai.com api.deepseek.com; do
  dig +short "$HOST" | grep -E "^[0-9.]+$" > "$CACHE_DIR/$(echo $HOST|tr '.' '_')_dns_cache.txt"
done
```

The health check script falls back to cached IPs when real-time DNS fails. This gives a second chance before declaring a DNS failure.

See `scripts/ilink_health.sh` and `scripts/dns_harden.sh` for the complete implementations.

