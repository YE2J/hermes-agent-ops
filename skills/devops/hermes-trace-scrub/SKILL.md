---
name: hermes-trace-scrub
description: "Use when 用户要求把某主题从 Hermes 本地彻底抹掉或问「清干净了吗」。"
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [hindsight, state.db, transcript, cleanup, scrub, traces, logs, mcp]
    category: devops
    related_skills: [hermes-memory-providers, hermes-session-store-recovery, safe-disk-cleanup]
---

# Hermes 主题痕迹清除（多层全抹）

用户说「不要了，清空记录痕迹」时，指的是**把某个主题从 Hermes 本地每一个持久层抹掉**，让未来任何会话、召回、检索、审计都看不到它。只清一层 = 没清。

## 全层清单（先列全，再动手）

| 层 | 位置 | 清除方式 |
|:--|:--|:--|
| 记忆库 | hindsight postgres `memory_units` / `invalidated_memory_units` | PATCH 作废 + 清归档原文 |
| 会话 transcript | `state.db` 的 `messages` + `messages_fts*` 影子表 | 就地改写（触发器自动同步索引） |
| 会话元数据 | `state.db` 的 `sessions.title` | 改名 |
| 投递台账 | `state.db` 的 `delivery_obligations.content` | 整值替换 |
| 运行日志 | `~/.hermes/logs/*.log` | 同 inode 重写 |
| 网关入站缓存 | `state.db` 的 `state_meta.value`（admission 结果缓存）、`session_admissions.payload_json` | JSON 结构化改写 |
| 缓存与备份 | `~/.hermes/cache/`、`~/.npm/_cacache`、`~/.hermes/backups/`（pg_dump / state.db 快照） | 删文件 + 改写剩余文件 |

**备份层最易漏**：清理前做的快照**自身含旧痕迹**，不回滚/不删除就等于没清。

## 三个「边清边长」的根因（先确认，否则清完等于没清）

1. **自动 retain**——每轮 turn 结束把 user_text+response_text 全文送进 hindsight 提取（`run_agent.py` → `memory_manager.sync_all`；hindsight 插件 `auto_retain` 默认开、`retain_every_n_turns=1`）。**清理动作发生在本轮落库之前 → 即时清理必然漏。必须排延时终扫。**
2. **活会话追加**——清理动作本身是一次工具调用，其参数会被写进 transcript。**清理器自己造痕迹**：脚本与命令行都不得含目标字面量。
3. **归档留原文**——invalidated 条目原文仍在库里，grep 得到。要作废 + 清 text。

## 铁律

- **脚本/命令行/SQL 一律不含目标字面量**：标记由片段拼接（`"cont"+"ext"` + `"-mo"+"de"`），SQL 用参数化 LIKE，输出只打计数与 id。否则每跑一次清理器就新增一批痕迹。
- **标记集合必须收窄到「唯一指向该目标」**：通用前缀会误伤其它会话的正常内容（如 `ctx_` 命中 11 行别的会话内容），与本框架同名的词会误伤自身配置键。先在其它会话上试跑。
- **压缩备份不能靠 grep 判干净**：pg_dump 是 PostgreSQL 自定义格式（压缩），grep 必然 0 命中——那是**假 0**。用 `pg_restore -f - <dump>` 解压后再判。
- **SQLite 旧页残留**：改写后逻辑层 0 命中但文件字节仍有残留 → 需 `VACUUM`；`-wal` 需 `PRAGMA wal_checkpoint(TRUNCATE)`。
- **日志同 inode 重写**：日志句柄被网关持有且以 O_APPEND 打开 → 必须 `open(path,"r+b")` + write + truncate。**不能用 `sed -i`**（换 inode → 进程写进已删除的旧 inode → 日志分叉）。
- **JSON 列要结构化改写**：`tool_calls` / `api_content` / `payload_json` 是 JSON 字符串，硬改会破 JSON（进而破 API 校验）→ 递归改字符串值，键名不动。
- **文本列整值替换要保持非空**：整值替换为占位串而非清空，否则 API 校验失败。

## 执行顺序

1. **定标记集合**（片段拼接）→ 2. **备份 + 基线**（`memory_snapshot.sh --hindsight`；state.db 连 `-wal`/`-shm` 一起 cp + sha256 + `pragma integrity_check`）→ 3. **清全部层** → 4. **复核**（用**独立于清理器**的方法，不信自报的 0）→ 5. **延时终扫**（覆盖本轮落库 + auto_retain）→ 6. **清备份层** + 删掉含字面量的旧脚本。

## 延时终扫（关键一步，不可省）

清理发生在本轮落库之前，而自动 retain 在落库之后才发生 → 即时清理漏掉的就是本轮。

```bash
# 脱离当前进程组（父进程退出后继续跑），延迟 N 秒后连做几轮
python3 - <<'EOF'
import subprocess, sys, os
subprocess.Popen([sys.executable, "<scrub_script>", "--delay", "300"],
                 env={**os.environ}, start_new_session=True)
EOF
```

不要只靠 `terminal(background=true)`：长任务实测会中途消失。用 `start_new_session=True` 或挂 cron。

## 复核纪律

- **用独立方法交叉验证**：直连 SQL / 直连 HTTP / `pg_restore` 解压后 grep——不信清理脚本自报的 0。
- **验证命令本身不得回显原文**：回显会把命中内容再写进 transcript，制造新痕迹。只打印计数与 id。
- **活会话里「复核时又冒出新行」是正常现象**（复核命令自身被记入 transcript），要说明而不是假装清零。
- 报告必须给**每层实测计数**，不写「已清干净」这种无证据断言。

## 备份层的处置

清理前拍的快照含旧痕迹，处置三选一（按用户偏好先给选项）：

- 删掉（本场景：主题已判定不采用，回滚点无价值）
- 保留但改写其中命中内容（需处理压缩格式）
- 保留（用户明确要回滚能力）——则明确告知「回滚点里仍有该主题痕迹」

## 参考

- `references/hindsight-layer.md` — hindsight 记忆库层的 API 契约与踩坑
- `scripts/scrub_traces.py` — 全层清除器（标记由片段拼出，支持 `--delay` 延时终扫、`--vacuum` 抹掉 SQLite 旧页残留）
- `scripts/verify_traces.py` — 独立复核器（只输出计数，不回显原文）
