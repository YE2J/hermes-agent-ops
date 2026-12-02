---
name: hindsight-memory-scrub
description: "Use when 用户要求清除某话题或项目的记忆痕迹。"
version: 1.0.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [hindsight, memory, cleanup, state.db, transcript, scrub]
    category: devops
    related_skills: [hermes-memory-providers, hermes-memory-maintenance, weixin-delivery-loss-recovery, hermes-memory-maintenance]
---

# 记忆痕迹彻底清除（hindsight + state.db + 日志）

清理不是「删掉就完事」——有三个机制会让痕迹自己长回来。逐条实测契约见下。

> **本 skill 刻意不含任何具体项目名**（目标标记一律用片段拼接或泛称描述）。
> 原因：skill 会被 <PRIVATE_BACKUP_REPO> cron 推送到 GitHub 镜像，字面量一旦写进来就等于对外发布。

## 三个"边清边长"的根因（先确认，否则清完等于没清）

| 根因 | 机制 | 位置 | 对策 |
|:--|:--|:--|:--|
| **自动 retain** | 每轮 turn 结束把 user_text+response_text 全文送进 hindsight 提取 | `run_agent.py:918` → `memory_manager.sync_all` | **必须排延时终扫**（本轮落库+提取完成后再清一次） |
| **活会话追加** | 清理动作本身是一次工具调用，其参数会被写进 transcript | state.db `messages` | 同一终扫覆盖；脚本自身**不得含目标字面量** |
| **归档留原文** | invalidated 条目原文仍在库里，grep 得到 | hindsight `state=invalidated` | invalidated→valid→改text→再invalidated |

## hindsight API 契约（实测 2026-10-28）

| 事项 | 契约 | 证据 |
|:--|:--|:--|
| 单条作废 | `PATCH /v1/default/banks/{bank}/memories/{id}` body `{"state":"invalidated","reason":...}` | `DELETE /memories` 是**清库禁用**，不可用 |
| observation | **不可直接 curate**（HTTP 400 "only world/experience facts can be curated"）；必须作废其**源 fact**（`source_memory_ids`） | observation 从源 fact 派生，源死则派生清 |
| 已 invalidated 改 text | HTTP 400 "Cannot edit an invalidated memory; revert it to 'valid' first" → 必须 **invalidated → valid → 改text → 再invalidated** | |
| **list 端点默认只返回 valid** | 不带 `state` 参数时 total 恰为 valid 数，已 invalidated 的条目**完全不出现** | 扫归档必须显式再拉 `state=invalidated` |
| 观测 | `state=archived` 返回 HTTP 400（该 state 不存在） | 只有 valid / invalidated |

## state.db transcript 就地改写

- **可行**：源码注释明写支持 `an in-place rewrite (prompt expansion, multimodal context, a redaction)`；触发器 `messages_fts_update` / `messages_fts_trigram_update` 会同步索引。
- **改写后** `display_order`/`display_identity` 被置 NULL → 读路径 `_ensure_display_order` / `_reconcile_display_orders` 回填，无需手工补。
- **FTS 是 contentless 外部表**（`content='messages_fts_src'`，而 `messages_fts_src` 是 VIEW over messages）→ 改 messages 即改索引源，改写后 FTS/trigram/fts_src 三处计数都要复核。
- **列分工**：
  - `content` → 整值替换为占位串（**保持非空**，否则 API 校验失败）
  - `tool_calls` / `api_content` → **JSON 结构化改写**（保持 JSON 合法、函数名不变），不能正则硬改（会破 JSON）
  - `reasoning` / `reasoning_content` / `reasoning_details` → 子串级改写（保留形状与 thinking 非空）
- `delivery_obligations` 无触发器，只改 `content` 列不动状态机字段。

## 运行日志

- 日志句柄被网关进程持有且以 **O_APPEND** 打开 → 必须**同 inode 重写**（`open(path,"r+b")` + write + truncate）。
- **不能用 `sed -i`**：换 inode → 进程继续写进已删除的旧 inode → 日志分叉。

## 标记集合必须收窄（否则误伤）

用**指向目标项目唯一**的标记，先在其它会话上试跑再定：

| 标记形态 | 判定 |
|:--|:--|
| 通用前缀（如工具名前缀 `xxx_`） | ❌ 太宽 —— 实测命中其它会话 11 行正常内容（`_run_reference`、`context_length_cache` 等） |
| 与本框架配置键同名（如 `context_mode` 这类 Hermes 自身配置键） | ❌ 太宽 —— 实测命中其它会话 5 行 |
| 紧凑写法 / 仓库全名 / 组织名 | ✅ 其它会话 0 命中，可安全用 |

**脚本自身不得含目标字面量** → 标记由片段拼接（`"cont"+"ext"` + `"-mo"+"de"`），SQL 一律参数化，日志只打计数不打原文。

## 备份也要清

清理前做的快照**本身含旧痕迹**，会留在磁盘上：
- pg_dump 是 **PostgreSQL 自定义格式（压缩）** → `grep` 必然 0 命中，**不能据此认为备份干净**；验证要用 `pg_restore -f - <dump> | grep`。
- state.db 备份（含 `-wal`/`-shm`）同理，含旧 transcript。
- 清理完成后，把这些含痕迹的备份**删掉**（回滚点已无用），或至少改掉其头部说明文字。
- 快照头部的 `trigger:` 说明文字也要改 —— 它常含项目名。

## 执行顺序

1. **快照备份**：`bash ~/.hermes/scripts/memory_snapshot.sh --hindsight --note "..."`（pg_dump 整库）+ state.db 连 `-wal`/`-shm` 一起 cp + `shasum -a 256` + `sqlite3 pragma integrity_check`。
2. **即时清理**：hindsight 作废+清档 → state.db 改写 → 日志同inode重写。
3. **复核**：用**独立于脚本**的方法交叉验证（直连 SQL / 直连 HTTP / `pg_restore` 解压），不信脚本自报的 0。
4. **延时终扫**（关键）：`subprocess.Popen(..., start_new_session=True)` 起脱离进程组的后台进程，`delay=240s`、`rounds=3`、间隔 60s。理由：自动 retain 在本轮落库后才发生，即时清理必然漏。
5. **收尾**：删掉含字面量的旧版脚本与含痕迹的备份；scratch 目录 24h 自动 prune。

## 纪律

- 清理范围只针对**目标话题**；其它会话的正常内容一律不动。
- 不伪造"已清干净"：报告必须给**每层实测计数**（hindsight valid/invalidated、messages/fts/trigram/fts_src、log 行数、备份命中数）。
- 活会话里"复核时又冒出新行"是**正常现象**（复核命令自身被记入 transcript），要说明而不是假装清零。
- 压缩格式的备份不能靠 grep 判断干净 —— 用解压后的内容判定。
