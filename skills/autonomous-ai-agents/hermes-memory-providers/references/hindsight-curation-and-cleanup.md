# Hindsight 记忆清理与作废语义（2026-09-15 批量清理实测）

回答「hindsight 里有什么该删」「能不能清掉过期记忆」这类问题前**必读**。以下全部本机实测（bank=hermes, local_embedded）。

## 0. 一句话
**清理前先看 `fact_type`。** observation 层不可 curation，而「零副作用」筛选会精准挑出这一层——这是最容易踩的方案级陷阱。

## 1. 类型约束（最重要，方案缺陷都出在这）

- **只有 `world` / `experience` 可作废**；`observation` 一律 HTTP 400：
  ```
  Memory '<id>' is a observation; only world/experience facts can be curated.
  Observations are derived and regenerate from their sources.
  ```
- **陷阱（2026-09-15 实测 60/60 全中）**：筛选条件「无 `memory_links` + 无派生子观测」**结构上等价于「是 observation」**——拿它挑「零副作用候选」，结果必然 100% 落在唯一不可作废的那一层。
  - 正确清单口径：`fact_type in ('world','experience')` **叠加**文本/时间判据，再人工复核
  - 实测对照：A/B 类候选中「world/experience 且零副作用」= **0 条**
- **清 observation 的唯一路径 = 作废其上游源**（源被 invalidate → 派生观测自动剪除）。
  实测：作废 8 条 world/experience 源，连带清除 4 条无关清单里的 observation。

## 2. PATCH 语义与真实可逆性

`PATCH /v1/default/banks/{bank}/memories/{id}`，body `{"state":"invalidated","reason":"..."}`（HTTP 200）：
移入 `invalidated_memory_units`、排除召回、**剪除 links 与派生子观测**；`{"state":"valid"}` 可回滚。

**但只是部分可逆**（单条实测，2026-09-15）：

| 维度 | 可逆? | 实测 |
|---|---|---|
| unit 本体 text/tags/metadata/state | ✅ | 24 字段中 21 个与备份逐位一致；embedding 重算 cosine 0.9978 |
| 召回排除 | ✅ | invalidate 后 recall 0 命中；revert 后恢复 |
| 原文 documents/chunks | ✅ | 全程保留（纪律要求，必须断言） |
| **派生子观测** | ❌ | **物理 DELETE，revert 不恢复**（仅 reconsolidation 生成改写版顶替） |
| **links** | ❌ | 重算非恢复：89→70（丢 28 / 增 9 / 42 条 weight 变化） |

**churn 是非局部的**：单条 revert 即触发全库 reconsolidation（links +545）；批量作废 8 条实测 links **净 +3,788**。批量前必须把 churn 计入代价，并逐批记录实测值。

端点提醒：单条 memories 端点**只有 GET/PATCH，没有 DELETE**。**两个危险端点，卡内应明令禁止**：
- `DELETE /v1/default/banks/{bank}/memories?type=<world|experience|observation>` — 按类批量删除
- `DELETE /v1/default/banks/{bank}/memories`（不带任何 query）— **清空整库**，OpenAPI 原文：*"Clear memory bank memories… This is a destructive operation that cannot be undone. The bank profile (disposition and background) will be preserved."* 前者只删一类，后者**删光全部记忆**——后者才是真正会丢资产的端点。

### 2.1 改写一条已作废的 memory：三步固定顺序

`PATCH` 的 `text` 字段在 `state != valid` 时被拒，HTTP 400：
```
Cannot edit an invalidated memory; revert it to 'valid' first.
```
正确顺序（每步单独 PATCH）：**① `{"state":"valid"}` → ② `{"text":"新内容"}` → ③ `{"state":"invalidated","reason":"…"}`**。只做 ②+③ 会失败并留下「已 valid 但内容没改」的半成品状态。

### 2.2 改 `text` 不是无副作用的编辑

`UpdateMemoryRequest.text` 的官方描述即写明：*"New fact text. **Re-embeds the memory, drops its derived observations and links, and triggers re-consolidation.**"* 三重副作用：

| 副作用 | 后果 |
|---|---|
| 重新嵌入 | 向量变化，召回相关性重新计算 |
| **剪除派生子观测** | 派生 observation 被物理 DELETE（与 invalidate 同性质，不可用 revert 恢复） |
| 触发重整合 | 全库 reconsolidation → links churn（非局部） |

**推论：改写一条父记忆会连带清掉它的 observation 孪生**——这既是「清掉过期派生噪音」的手段，也意味着「只想改个字」会付出不可逆代价。批量改写前把 churn 计入代价并逐批记录。

**表结构坑（实测）**：`memory_units` 表**没有 `state` 列**——作废不是改标志位，而是把整行搬进 `invalidated_memory_units`。因此 `select … where state=…` 直接报 `column does not exist`；要核「作废前后」必须查两张表（`count(*) from memory_units where id in (…)` 应为 0，`invalidated_memory_units` 应 +N）。

**小批量实测口径（2 条 experience 源）**：派生 observation **自动剪除 1 条**（符合文档行为）；`documents` 保留（断言用）；`memory_links` 649,137 → 649,040（**净 −97**，即 links 被物理剪除，不可由 revert 恢复）。→ 哪怕只作废 2 条也要记账：churn 是常态、不是异常。

## 3. 源头止血：选对旋钮（源码实证）

想「不再记录瞬时状态/过程流水」时，四个机制里只有两个管用：

| 机制 | 生效范围 | 结论 | 源码证据 |
|---|---|---|---|
| `bank config.retain_mission` | **retain 抽取，全模式生效** | ✅ **主开关** | `engine/retain/fact_extraction.py:1187` `_retain_mission_preamble()`（注入 user message，刻意不进缓存的 system prompt） |
| `bank config.observations_mission` | consolidate 巩固 | ✅ 二道防线 | `engine/consolidation/consolidator.py:2802`；`prompts.py:15-17` `_MISSION_PRIORITY_NOTE`（mission 优先于 processing rules） |
| `bank config.retain_custom_instructions` | 仅 `retain_extraction_mode="custom"` | ❌ 默认 concise 下是**死配置** | `fact_extraction.py:1093-1104` |
| `POST /directives` | **仅 reflect** | ❌ 对源头无效，别用 | `engine/memory_engine.py:11341` `[REFLECT …] Loaded N directives` |

写入与回滚：

```bash
# 写入
curl -s -X PATCH http://127.0.0.1:9177/v1/default/banks/hermes/config \
  -H 'Content-Type: application/json' \
  -d '{"updates":{"retain_mission":"只记定稿结论/决策与理由/配置口径/判例/承诺与规则；不记进行中进度、一次性流水、临时待办","observations_mission":"只保留长期价值的 observation"}}'
# 回滚（null = 清除 override 的 tombstone，恢复 DEFAULT_*）
curl -s -X PATCH http://127.0.0.1:9177/v1/default/banks/hermes/config \
  -H 'Content-Type: application/json' \
  -d '{"updates":{"retain_mission":null,"observations_mission":null}}'
# 回读验证
curl -s http://127.0.0.1:9177/v1/default/banks/hermes/config
```

⚠️ 写入式 E2E（真跑一次 retain 看是否被过滤）会污染生产库，且 revert 仅部分可逆 → 默认不做，标「具长期效果，未验证」。

## 4. 操作纪律（每次清理都照做）

0. **先交批准再落盘**：把「哪条 / 原文 / 拟改为何 / 为何」列成表给用户，未得明确批准不写库（含改字与 `hindsight_retain`）。批量清理要意识到**用户批准的“N 条”是逻辑条数，物理行数通常更多**（见 §7）。
1. **清单口径**：`fact_type in ('world','experience')` + 到期判据；**人工逐条复核**（关键词筛会误杀仍有效的待办——实测过「verify-seat4 待决定」这种日期旧但语义活的条目）
2. **备份必含**：目标 unit 全字段 + **links 全列** + **派生子观测行**
   （历史事故：只备份 unit、未备份 links，291 行边永久丢失）
   - **实测坑（2026-10-12）**：`memory_links` 的列名**不是** `source_id`/`target_id`；照猜写 `\copy ... where source_id::text in (...)` 会报 `column does not exist`，而**多条 `\copy` 串联时 psql 会继续执行后面的语句** → links 备份静默产出 **0 字节空文件**（md5 = 空文件哈希 `e3b0c442…`），直到事后 `wc -l` 才发现，此时源已作废、边已剪除，**不可补**
   - 真实列名（别再猜）：`from_unit_id` / `to_unit_id`，另有 `link_type` / `entity_id` / `weight` / `created_at` / `bank_id`
   - 纪律：备份脚本**第一步先 `\d memory_links` 取真实列名**；写完立刻断言 `wc -l links.jsonl`（或与 `select count(*)` 对账）**> 0**，断言必须在 PATCH 之前通过，否则停手不上报不继续
3. **分批 ≤20**，每批断言：活库消失数 / 归档表 +N 且 reason+ts 齐全 / 召回 0 命中 / 原文在 documents 保留 / **churn 实测值记录**
4. 任何非 2xx 或断言不符 → **停手上报**，不要顺手扩范围、不要自行 revert 重试
5. 库在持续写入（实测本对话期间 8447→8671，同一天漂移数百条）→ 基线要当下冻结，不能沿用旧快照

### 5.1 改库前的备份闸门（库在官方 zip 覆盖之外）

Hindsight 数据实体在 `~/.pg0` / `~/.hindsight`，**在 HERMES_HOME 之外 → 不在 Hermes full-backup zip 内**（记忆 provider 插件未声明 `backup_paths()`）。因此任何 text 改写 / 作废**前先整库 pg_dump**：

```bash
bash ~/.hermes/scripts/memory_snapshot.sh --hindsight   # MEMORY/USER 快照 + 整库 dump（已接线）
bash ~/.hermes/scripts/hindsight_backup.sh              # 只整库；自定义格式，留最近 5 份
```

脚本可拄的要点（避免重踩）：连接参数从 `~/.pg0/instances/<instance>/instance.json` 读 `port/username/database/password`（**不要写死**，升级会换版本目录）；pg_dump/psql 二进制在 `~/.pg0/installation/<ver>/bin/`，**不在 PATH**；`--format=custom` 产出后用 `pg_restore --list <dump>` 验可读（断言 TOC Entries 与 TABLE DATA 行数 > 0）、再断言体积 > 1MB 并记 sha256。只跑 `pg_dump` 不验 `pg_restore --list` 的备份不算备份。

另：`memory_snapshot.sh` 原设只覆盖 `memories/MEMORY.md` + `USER.md` 两个文件——**它拓拓着告知“已快照记忆”，却完全不含 Hindsight 库**；靠 `--hindsight` 才齐。单跑旧脚本后去改库 = 无回滚点。

## 5. 实测基线模板（2026-09-15）

```
memory_units=8,671 / invalidated_memory_units=16 / memory_links=399,610 / documents=169
类型分布: world 3,737 / observation 2,976 / experience 1,946
DB: postgresql://hindsight:hindsight@127.0.0.1:5432/hindsight（psql 在 ~/.pg0/installation/18.1.0/bin/）
```

## 6. 不推荐的路线（已证伪，别重走）

| 路线 | 为何不可行 |
|---|---|
| 给旧条目打 tag 再按 tag 过滤召回 | `UpdateMemoryRequest` **无 tags 字段**，API 层写不进 tag |
| 用 `query_timestamp` 做时间窗过滤替代删除 | 只微调排序，召回集大小不变（18→18 条） |
| 删「库内近似重复副本」省空间 | 召回端已有近似去重（重复占位仅 0–5%）；且 obs↔world 配对是**架构双写**（observation 侧 document_id 全空、world 侧全有），不是冗余 |

## 7. 改写而非作废：REST 内容编辑面（实测 2026-10-25）

**选型判据**：事实本身错 / 已无价值 → 作废（§2）；**事实没错、只是值变了**（模型换版、待办已完成、配置已统一）→ 改写 `text`。两种错用都有代价：误作废会连带杀掉派生子观测与 links（不可恢复）且让「我们曾以为 X」这条推理链消失；误保留会让旧断言继续随 recall 注入，**下游 agent 会拿它当权威依据**（实测：机器人照库内旧模型断言自报，用户因此怀疑换版失败）。

`PATCH {"text": …}` 的官方语义（openapi 原文摘要）：*"Re-embeds the memory, **drops its derived observations and links**, and triggers re-consolidation."* →
- 改写后它的派生 observation 从 list 消失、单条 GET 变 **404** = **预期行为**，不是丢数据，别重试或报警。
- churn 与作废同级（重嵌入 + 全库重整合）→ **不可当作“安全编辑”批量使**；仍按 §4 分批与断言。
- 要「改写 + 退役」两头占：不能一步，须 `{"state":"valid"}` → `{"text":"…"}` → `{"state":"invalidated","reason":"…"}` 三步（已作废条目改 text 直接 400）。

**一条逻辑断言在库里是 N 行**：同一句断言按「源 session × fact_type」展开（实测“改 2 条断言”落到 4 行物理条目：2 个 observation 子项 + 2 个 experience 主项）。关键词命中更多：`qwen3.7-plus` 全库 30+ 行命中，其中真正的“现在时断言”只 4 行，其余是**引述历史的正当记录**（性能对照、榜单选型、漂移排查事实）——这些该留，删了反而丢掉证据链。
→ 定清单前先按**语义分类**：现在时断言（改/废） vs 引述“曾自报 X 有误”（留） vs 已完成待办的流水（改写为完成态）。

**发现接口面用 openapi，不要猜也不要只翻插件源码**：`curl -s http://127.0.0.1:9177/openapi.json` 可列全部 path+method，请求字段看 `components.schemas.UpdateMemoryRequest`（可用字段：`text/context/occurred_start/occurred_end/fact_type/entities/resolve_entities/state/reason`，**无 tags**）。

## 8. list 分页与“0 残留”验收（假通过高危点）

`GET /v1/default/banks/<bank>/memories/list?limit=1000&offset=N` 返回 `{items, total, limit, offset}`：
- 键名是 **`items`**（不是 `memories`）、正文字段是 **`text`**（不是 `content`）。猜错不报错，只是静默拿到空列表——**看起来就像“已清干净”**。
- `limit` 有上限，`total` 才是真总数（实测 total=19,143 而首页只回 3,000）。断言“0 残留”必须 `while offset < total: offset += len(items)` 翻页扫完全库；只扫首页 = 假通过。
- 扫描判据要同时看 `state` 与句式：排除 invalidated 后，自己写的「已完成（曾断言 X）」记录仍会被关键词命中而误报。判据写成「含旧值 **且** 为现在时断言」，并在输出里带上 `state/fact_type/前 80 字`供人工复核。

**四面验收（缺一不算闭环）**：① 全库分页 0 残留；② 用被污染的原问题真跑一次 recall（比扫库更贴下游：看旧断言是否仍被召回，并确认返回了正确现值）；③ 端到端——在**当初出错的那个会话**上追加一问（带旧历史 + 记忆注入是最坏场景）；④ 断言 `MEMORY.md`/`USER.md` 的 sha256 与动手前逐位一致（证明只改了库、没顺手改文件记忆）。
