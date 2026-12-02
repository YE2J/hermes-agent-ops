---
name: hermes-memory-providers
license: MIT
title: "Hermes 长时记忆 provider 管理（评估/切换/自托管可行性）"
description: "Use when 问记忆系统效果/换 provider/自托管，或要清理·删减·作废 hindsight 记忆内容。"
tags: [hermes, memory, supermemory, hindsight, provider, self-host]
---

# Hermes 长时记忆 Provider 管理

用户常问「记忆系统用得怎么样」「能不能换记忆方案」「自托管记忆服务」。这些操作围绕 `config.yaml` 的 `memory:` 段和 `~/.hermes/hermes-agent/plugins/memory/<name>/` 下的 provider 插件。

## 架构速览

- 配置：`config.yaml` → `memory:` 段（`provider` / `flush_min_turns` / `write_approval` / `memory_char_limit` / `user_char_limit`）
- 内置 provider 插件（2026-08 实测）：`supermemory`、`hindsight`、`honcho`、`mem0`、`byterover`、`retaindb`、`holographic`、`openviking`
- 暴露工具随 provider 注册（如 `supermemory_search/store/forget/profile`）
- API key 存 `~/.hermes/.env`；provider 专属配置可放 `~/.hermes/supermemory.json` 等
- 本地默认记忆 = `~/.hermes/memories/MEMORY.md` + `USER.md`（与 provider 并存，均每轮注入）

## 评估流程（先实测再下结论，禁止凭印象答）

1. **看配置**：`grep -A 10 -i "memory" ~/.hermes/config.yaml` 确认 provider 与参数
2. **用暴露工具实测**：对 provider 工具发不同查询，观察返回质量（相似度、内容完整性）
3. **直接调 SDK 看云端真实结构**（工具层可能掩盖问题）：Hermes venv 在 `~/.hermes/hermes-agent/venv/bin/python`，`import supermemory`（或 hindsight 等 SDK）查 documents.list / 原始响应字段——工具返回空 ≠ 云端无数据，先排查字段映射
4. **统计存储明细**：文档数、类型分布（full_session / explicit_memory）、正文完整度、最近写入时间
5. **对照本地 MEMORY 冗余度**：provider 注入内容与本地记忆重复时是双份上下文浪费

## 已知 Provider Quirks（实测 2026-08）

### supermemory（云端 api.supermemory.ai）
- **搜索空正文根因**：插件读 `item.memory` 字段；云端 `full_session` 类型条目只有 `summary` 无正文 → `search_mode=hybrid` 命中大量 `content` 为空的条目（只有相似度分数，对模型不可用）
- `search_mode=semantic/fulltext` 对中文查询返回 400（仅 hybrid 可用）
- `auto_capture` 每 `flush_min_turns` 轮把整个会话 POST `/v4/conversations` → 生成 full_session 摘要（无正文，检索价值低）
- SDK 坑：`add` 用 `content=` 关键字参数；`documents.list` 用 `container_tags=`；`delete` 用位置参数 id
- 评估结论（2026-08-16）：一周仅 6 条文档、搜索空正文严重 → 建议关 auto_capture + 修 summary fallback，或换 provider

### hindsight（vectorize-io/hindsight，20k★，MIT）
- Hermes **已内置 provider**（`plugins/memory/hindsight/`），默认云端 `api.hindsight.vectorize.io`，可配自托管 `base_url`
- 客户端：retain / recall / reflect；自托管 = Docker Compose / pip bare metal / embedded DB；embedding 默认走云端 API
- 支持平台：Linux x86_64+ARM64 / macOS arm64 / Windows（Intel Mac 用 slim 版）
- 切换成本低：`hermes memory setup` 填 key 即可，无需写集成代码

## 自托管硬件可行性清单（先查硬件再推荐）

记忆服务栈 = 引擎 + 数据库 + embedding 推理，推荐前必须核：

| 检查项 | 门槛 | 反例 |
|:-------|:-----|:-----|
| Docker 支持 | 群晖官方 Docker 套件**仅 x86** 型号（Plus/Value 系列） | play 系列（DS218play 等 ARM 机型）无 Docker，社区 hack 不稳 |
| 内存 | 建议 4GB+（1GB 连引擎+DB 都吃力，本地 embedding 至少 2GB+） | DS218play 仅 1GB 焊死 |
| CPU 架构 | x86_64 兼容性最好；ARM64 部分服务可跑 | RTD1296 (A53) 即使架构支持也带不动 |

**结论案例**：用户 DS218play（RTD1296 + 1GB + 无 Docker）无法自托管 hindsight/supermemory；可行替代 = Hindsight 云版 / Mac(Apple Silicon) 自托管 / x86 NAS。

## 切换 provider

- `hermes memory setup`（交互式，含 key 探测与连接验证）
- 换 provider 后**需新会话生效**，要告知用户
- 最简回退：删 `memory.provider` 或改回默认本地 memory

## Pitfalls

- **Lazy-install 死循环（memory.provider 指向未安装的 provider）**：当 `memory.provider=hindsight` 但 runtime venv 中 `import hindsight` 失败时，Hermes 每次启动/命令都触发 `installing hindsight-all`（~400MB+，含 torch/mlx-metal 等 210 包）。后果链：安装超时 → 与正在运行的 `hermes update` 抢锁 → exit 2 "Another Hermes update is already running" → updater 僵尸进程卡住 → 后续所有 hermes 命令（doctor/memory status/pm install）全部 exit 2。**`HERMES_DISABLE_LAZY_INSTALLS=1` 挡不住它**：生产树 `tools/lazy_deps.py` 是个无条件的 `stop_for_relaunch()` shim，不读这个变量；该旗还会永久跳过 pm venv sync。别把它当止血方案——真正止血 = 修好依赖环境（`hermes pm repair`）+ 等更新进程结束。
  - **根治优先 `local_external`**：插件只对 `_LOCAL_MODES={"local","local_embedded"}` 调 `_ensure_local_runtime()`；`local_external` 走纯 HTTP（`hindsight_client`，本就自带），`is_available()` 直接 True，**永不进入懒安装分支**，代价是 daemon 要自己起/保活。完整步骤、pg0 死锁修法、launchd 保活与冷备时机见 `references/hindsight-runtime-ops.md`
  - 若坚持 `local_embedded`：`uv pip install --python <runtime-venv>/bin/python3 hindsight-all` 前**必须 dry-run**——实测会卸载 opentelemetry 系列等 8 个 Hermes 依赖，且下次升级会再次打断排查标志：`grep "installing hindsight-all" ~/.hermes/logs/agent.log` 反复出现 = 死循环已触发
- **auto_capture 污染（2026-08-17 实测）**：诊断/运维会话中调用 retain 或触发 auto_capture（flush_min_turns=6），每条观察都会沉淀为记忆条目，形成「诊断→retain→更多噪音→再 retain」自强化循环。排查故障时应避免用记忆工具，或排查完逐条 PATCH 软删除（见下）
- **observation 类型不可直接 PATCH 软删除**（2026-08-17 实测，2026-09-15 再次验证并补齐方案级陷阱）：`PATCH /memories/{id}` 对 observation（consolidation 派生的）返回 400；只有 world/experience 可作废。正确路径：先 invalidate 上游 world/experience 源 → 派生 observation 被自动剪除
  - **方案级陷阱（2026-09-15 实测 60/60 全中）**：「无 memory_links + 无派生子观测」这个筛选条件**结构上等价于「是 observation」**——用它挑「零副作用候选」必然 100% 全落在唯一不可作废的那层。做清理清单必须显式叠加 `fact_type in ('world','experience')`
  - **invalidate 只是部分可逆**：unit 本体/召回/原文可逆，**派生子观测物理删除不可恢复、links 重算非恢复**；单条操作的 churn 会扩散到全库。详见 `references/hindsight-curation-and-cleanup.md`
  - 想「不再记录瞬时流水」用 `retain_mission`（全模式）+ `observations_mission`；`retain_custom_instructions` 需 mode=custom 是死配置，`directives` 只管 reflect —— 四个旋钮的源码证据见同一参考文件
- **过期事实的正确处置是「改写」而不是「作废」**：值变了（模型 ID 换版、待办已完成、fallback 已统一）用 `PATCH {"text":…}` 就地改写。作废会让整条推理链消失；而**保留原文的作废条目仍可能被带出并投毒下游会话**（实测：机器人照库里旧断言自报已下线的模型，用户据此怀疑换版失败）。已 `invalidated` 的条目**禁止**直接改 text（400 `Cannot edit an invalidated memory; revert it to 'valid' first.`）→ 须 `valid` → `text` → `invalidated` 三步。`text` 改写会**连带剪除派生 observation 与 links**（改完父项后子项 404/从 list 消失 = 预期行为，别重试或当丢数据报警）。
- **改库前先整库 pg_dump**：Hindsight 数据在 `~/.pg0`/`~/.hindsight`，**在 HERMES_HOME 之外 → 不在官方 full-backup zip 内**。一条命令：`bash ~/.hermes/scripts/memory_snapshot.sh --hindsight`。清单按**断言语义**分类（现在时断言 vs 引述「曾自报有误」vs 待办流水），别按关键词命中数或用户看到的条数下单；验收必须**翻页扫全库**（`/memories/list` 键名是 `items`、正文是 `text`、`total` 才是真数，只扫首页 = 假通过）+ 真跑一次 recall。详见 `references/hindsight-curation-and-cleanup.md` §7–9。
- **不要把「工具搜索返回空」当结论——先查字段映射（`item.memory` vs `summary`）**
- Hermes venv 是 `~/.hermes/hermes-agent/venv/bin/python`，SDK 不一定在你默认 python
- **Runtime venv 无 pip**：`~/.hermes/installs/<hash>/environments/<hash>/venv/bin/` 没有 pip 命令，装包必须用 `uv pip install --python <venv>/bin/python3 <pkg>`。`hermes pm install <pkg>` 依赖 `pm/uv.lock`，updater 中断后 uv.lock 缺失也会失败——此时 uv 是唯一路径
- **Updater 僵尸进程**：`hermes update` 被中断（kill/超时/并发）后，`_update_takeover.py` + `update_finish.py` 进程可能卡住不写 `result.json`，导致后续所有 hermes 命令报 "Another Hermes update is already running"。修复：`ps aux | grep -E "update_takeover|update_finish"` 找到 PID → `kill <pid>` 释放锁。检查 `request.json` 中 `pm_receipt.outcome` 判断包同步是否已完成（ok = 只需杀进程，不需重跑）
- 云 provider 与本地 MEMORY 高度重复时，注入上下文双份浪费，评估时业务域重复度
- **写侧纪律：沉淀一条长期事实前先 recall，命中就不主动写**（自动捕获已覆盖时主动 retain 会造出同一事实两份，检索互相竞争）；写完若发现自动捕获已抄了同一事实，用 `PATCH state=invalidated` 作废冗余那条（可回滚，**绝不用 DELETE**）。⚠️ **「recall 的 top-k 没浮出新条目」≠ 没写进去** —— 库内上万条时重排会把新条目压出 top-k，必须走库级三件套（embedding 非空 + `search_vector @@ plainto_tsquery` + API recall 带 limit）判定。详见 `references/hindsight-curation-and-cleanup.md` §7
- 环境差异（key 未配、包未装）不是 provider 本身的问题——先按 setup 流程修再评估

## 参考

- `references/supermemory-audit-2026-08.md` — supermemory 审计全流程：命令、响应结构、根因定位
- `references/hindsight-curation-and-cleanup.md` — **清理/删减/作废记忆**必读：类型约束、部分可逆性、churn 业务域、源头止血四旋钮（含源码行号与回滚命令）
- `hermes-trace-scrub` — 把某个主题从 Hermes 本地**全部层**抹掉（记忆库 + transcript + 投递台账 + 日志 + 缓存 + 备份）
- `references/hindsight-selfhosting.md` — Hindsight 概览 + Hermes 集成 + DS218play 硬件结论
- `references/hindsight-runtime-ops.md` — **运行时/升级恢复必读**：pg0 状态死锁修法、`local_external` 架构、独立 venv 部署、launchd 保活（禁 KeepAlive）、冷备时机、alembic 单向棘轮
- `references/hindsight-verification-and-debugging.md` — 部署后验证与排障：健康检查、recall 判据、绕过插件层的 REST 诊断
