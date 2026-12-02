---
name: hermes-session-store-recovery
description: "Use when Hermes 报 deleted_wal、要判断某会话是新会话/分支/压缩续接，或要诊断/瘦身会话库 state.db。"
version: 1.0.0
license: MIT
---

# Hermes 会话库（state.db）故障诊断与恢复

覆盖：`session_persistence_failed:deleted_wal`、`:replaced`、`:disk`、库损坏/内容疑似丢失，以及会话库维护（prune / optimize / optimize-storage）前的安全评估。

## 铁律（每次生效）

1. **不写不删生产库**：不要覆盖 `~/.hermes/state.db`，不要删它的 `-wal` / `-shm`。`state.db.retired-wal-*/`、`state.db.pre-update-emergency-*.bak` 是取证与回滚物，先只读；清理由用户点头后再做。
2. **结论分级**：每条结论标「已验证（附命令输出）」或「⚠️ 未验证」。**没复现出来的机制不许写成结论**——本类故障里"看起来最像的原因"经常经不起复现，如实写"只定位到事件类别，未定位到具体进程"。
3. **报错连发 ≠ 多个故障**：代际丢失后该进程内是**粘性**拒写（`_db_wal_generation_lost` 一旦置位不再清除），一个事件会让该进程之后每个回合都失败，直到重启该运行时。多轮"无回复"是一个事件的后果。
4. **改生产数据前先出 runbook**：备份 → 分步验证命令 → 回滚点，用户批准后同批执行并贴真实输出；不接受"应该安全"。

## 回答形状（本用户偏好）

① 一句话结论（是/不是数据丢失，是否要现在动手）→ ② 机制（带代码位置，不贴代码）→ ③ 事件时间线表（时间 / 触发方式+pid / 同时段运行时事件）→ ④ 影响（库是否完好，附实测证据）→ ⑤ 建议表（列＝动作 / 目的 / 风险前提 / **我的倾向**，推荐项排第一）→ ⑥ 明确"需要你回答的那一件事"＋默认动作。表格优先、大白话先讲、技术细节后置；不要先抛代码。

## 诊断步骤

1. **先认错误码，再动手**。`deleted_wal` = 本 handle 打开时记录的 `(st_dev, st_ino)` 与当前路径下的 `state.db-wal`/`-shm` 不一致（被删或被换）；`replaced` = 主文件 `state.db` 本身被换（走 `StateDbReplacedError`，不是本类）。判定在 `hermes_state.py` 的 `_halt_if_db_generation_changed` / `_wal_generation_was_lost`，捕获落在 `capture_retired_wal_generation`。
   ```bash
   cd ~/.hermes/hermes-agent && grep -rn "<错误码关键字>" --include=*.py hermes_state*.py hermes_cli/ | head
   ```
2. **确认库本身是否完好**（这决定"要不要救数据"）：
   ```bash
   ~/.hermes/hermes-agent/venv/bin/python - <<'EOF'
   import sqlite3, os
   p=os.path.expanduser('~/.hermes/state.db')
   c=sqlite3.connect(f"file:{p}?mode=ro", uri=True)
   print(os.path.getsize(p), c.execute("PRAGMA journal_mode").fetchone(),
         c.execute("PRAGMA quick_check").fetchone(),
         c.execute("select count(*) from sessions").fetchone(),
         c.execute("select count(*) from messages").fetchone())
   c.close()
   EOF
   ```
3. **清点取证物与体量**：`ls -la ~/.hermes/state.db*`；逐个读 `state.db.retired-wal-*/manifest.json`（`trigger` = `halt`|`close`、`main.mode`、`path_generation_at_capture`：空 `{}` 表示路径下当时**没有** sidecar，有值表示被换成了新 inode）。
4. **取未被落库的内容**（最常被忽略的一步）：`~/.hermes/sessions/<session_id>.jsonl` 存的就是写库失败时转存的消息；网关侧另有 `pending_messages/pending-*.json`。JSON 里带 epoch `timestamp`，可还原属于哪个事件。
5. **对齐时间线**（见下节陷阱），把每个事件钉到"同时段谁在启动/退出"：`desktop.log` 的 `[boot] Hermes backend is ready`、`Ignoring stale Hermes backend exit (SIGTERM)`、`[updates] launched posix hand-off`；`logs/update_receipts/*.json`；`gateway-starts.log`（epoch）；`logs/update.log`。
6. **排除法（先排除，再下结论）**：
   ```bash
   python3 -c "import yaml,os;c=yaml.safe_load(open(os.path.expanduser('~/.hermes/config.yaml')));print(c.get('sessions'),c.get('database'),c.get('checkpoints'))"
   ```
   `sessions.auto_prune=false` → 直接排除自动 prune+VACUUM 假设；`database.journal_mode` 未设 → 排除 DELETE 降级；再看 `state_meta` 的 `last_auto_prune`/`last_vacuum` 与 `PRAGMA freelist_count/page_count`。嫌疑犯要一个个划掉，而不是停在"大概是 VACUUM"。
7. **要动库就先沙盒预演**：`HERMES_HOME=/tmp/<sandbox>` 下拷 `state.db` + `config.yaml` + `.env`，用仓库自带解释器起 holder（`SessionDB()` 长连）与短命 CLI 进程，别拿生产库试。配方与查询陷阱见 `references/state-db-forensics.md`。
8. **判断"上游是否已修"**：`hermes update` 的"N commits behind"是它的检查结果，本地 remote-tracking ref 可能是旧的——先 `git fetch origin main` 再 `git log --oneline HEAD..origin/main`，否则会得到空列表并误报"无修复"。结论要写清缺失的那些提交是否真的与本问题相关（同类问题常有"看着像、其实全是不相干模块"的情况）。

## 会话身份与血统判定（新会话 vs 分支）

用户问「这是新会话还是分支」时，**不要看侧栏的树形缩进**——它只表示「有可见的父会话」。判定只看 `sessions.model_config` 标记：

| 标记 | 类型 | 消息起点 |
|---|---|---|
| `_branched_from` | `/branch`（别名 `/fork`）真分支 | 父会话完整副本 |
| `_reset_from` | `/new` 等重置后的**新会话** | 空，不继承历史 |
| 父行 `end_reason='compression'` | 压缩延续链 | 延续 |
| `_delegate_from` | 子代理运行记录（不进侧栏） | — |

```bash
sqlite3 -header -line ~/.hermes/state.db <<'SQL'
SELECT id, parent_session_id,
       json_extract(model_config,'$._branched_from') AS branched,
       json_extract(model_config,'$._reset_from')     AS reset_from,
       end_reason,
       datetime(started_at,'unixepoch','+8 hours') AS started_cst
FROM sessions ORDER BY started_at DESC LIMIT 5;
SQL
```

- 手动重置的父会话 `end_reason='session_reset'`（自动重置才带具体 reason）；是否自动看 `gateway_routing.entry_json` 的 `was_auto_reset`/`auto_reset_reason`（该表**没有** `session_id` 列）。
- 桌面侧栏把「父会话也在可见列表里」的行缩进并画 `└─ `/`├─ `（`flattenSessionsWithBranches()` + `SessionStatusDot.branchStem`）；UI 里字面「分支」只是 ⋮ 菜单的动作项。
- 详情、取证命令与答法模板见 `references/session-identity-lineage.md`。

## 时间线对齐（最容易踩的坑）

同一个事件在四处用**四种时钟**记录，不换算就会得出"差 8 小时"的错误因果：

| 来源 | 时基 |
|---|---|
| Python 日志（`agent.log` / `errors.log` / `gateway.log`） | 本机时区（CST） |
| `desktop.log`（Electron 主进程） | ISO-8601 `...Z`（UTC） |
| `state.db.retired-wal-*/manifest.json` 与目录名 | UTC |
| `gateway-starts.log` | epoch 秒（无时区信息） |

先把全部换算到本机时区再排事件，别按字符串直接比时间。

## 影响与恢复

- 库完好（`quick_check`/`integrity_check` = ok）时**不需要救数据**：损失面只是那几轮未落库的回合，内容在 `sessions/<id>.jsonl`。
- `retired-wal` 产物**多数不可用于恢复**：主文件大于上限（512 MB）时 `main.mode = header_only`，包里只有 100 字节 header + WAL 拷贝，`hermes sessions recover --source ... --inspect-only` 需要的是 `mode = copied` 的完整副本。别对用户承诺"能从这些目录恢复"。
- 常见善后：重启受影响的运行时（桌面后端/网关/CLI）即可恢复写入；再评估是否需要瘦身/清理（见建议表）。

## 维护窗口（`optimize-storage` / `prune` 等**重写库**的命令）

这类命令要求独占访问，Hermes 会在检测到写者时拒绝执行。正确流程与四道硬约束：

1. **停机顺序固定**：退出桌面 App（它的后端进程也持库）→ `hermes gateway stop`（cron ticker 随网关一起停）→ `lsof ~/.hermes/state.db* | awk 'NR>1{print $1,$2}' | sort -u` **必须为空**才继续。不要用 `--force` 绕过门禁。结束后 `hermes gateway start` + 重开 App，并用 `hermes doctor` 确认没有残留 holder。
2. **交给独立进程执行，但不要用 `launchctl submit`**：submit 建的任务会被 launchd **反复重启**（`launchctl print gui/$(id -u)/<label>` 的 `runs` 会一路增长，退出即被重新拉起）。若脚本里含「退出 App」这一步，用户看到的就是**反复闪退**，且每轮都会重跑备份。一次性任务要么用 plist + `KeepAlive=false` + `launchctl bootstrap`（跑完 `launchctl bootout`），要么在脚本首行加锁文件（幂等门禁：锁在则直接退出）。
3. **备份显式带 `-k 0`**：`hermes backup` 默认 `-k 3`（只保留最新 3 个 zip），多轮重跑会静默剪掉最早那份——「保留首轮重写前快照」的计划会落空。要固定回滚点就 `hermes backup -k 0`，并立即 `unzip -l <zip> | grep state.db` 校验它真的含库。
4. **重写前的真正可回滚物**：`~/.hermes/state.db.pre-update-emergency-*.bak`（桌面更新器改库前拍的整份库，GB 级）；`state-snapshots/*-pre-update/` **不含** state.db（超 1 GiB 上限被跳过），不要当成回滚点。
5. **窗口期间禁止任何人再开 App**：App 一启动就新起后端进程持库，正是拒绝机制要防的场景（重写中途多一个写者）。脚本应含「若 App 又起来就再退出」的守卫，并提前明确告知用户不要点图标。

## 被问「释放空间 / 磁盘清理」时：先量，再答

**不要顺着提问的前提回答**——「XX 占空间了吧」经常不成立。先用 `du -sh <具体路径>` 把候选对象量出来，再给「项 / 大小 / 判断」表 + 推荐套餐。

| 对象 | 本机实测 | 判断 |
|---|---|---|
| kanban 全库（`~/.hermes/kanban.db` 3.0M + `~/.hermes/kanban/` 7.1M，含 archived 卡 + worker 日志 + 附件） | **约 10 MB** | 清 kanban 对空间**无意义**；`hermes kanban gc` 只删 30 天前的 `task_events` 与 worker 日志（`--event-retention-days`/`--log-retention-days` 默认 30，**无 dry-run**），为空间不值得做、为整洁可做，且会减少审计痕 |
| `~/.hermes/backups/` | 每份 pre-update zip 约 1 G | 其中 `.incomplete.zip` 是**失败产物 = 纯垃圾**，可先删 |
| `~/.hermes/state.db.pre-update-emergency-*.bak` | 各约 1 G | 见上「重写前的真正可回滚物」：删了就失去该次更新的回滚点，需用户点头 |
| `profiles.bak-*` / `state-snapshots/` | 0.5 G 级 | 旧事故副本与过期快照（快照本就**不含** state.db）；确认对应事故已闭环后可清 |
| `cache/uv`、`cache/scratch` | 各数百 M | uv 缓存删了会重下；scratch 是临时区，可清 |
| `hermes-agent/`、`profiles/`、`installs/` | GB 级 | **不要动**（源码与运行数据） |

执行纪律：删除不可逆 → 先给选项表让用户批准；保留最新一份**完整**备份并先验完整性（`unzip -l <zip> | grep state.db`），记录删除清单 + sha256；结束后给删前/删后 `df` 对比，并把「删除备份降低回滚能力」作为风险明写。磁盘余量充足时**直接告诉用户「不紧张、不必为空间做这件事」**，比动手清更诚实。

## 建议表模板（按此列给）

| 动作 | 目的 | 风险/前提 | 我的倾向 |
|---|---|---|---|
| 停机窗口内 `hermes sessions optimize-storage`（＋ prune 旧会话） | 库瘦身、`-wal` 高水位下降 → 关闭/检查点窗口变短 | 必须先停桌面/网关/cron 全部写者 + 先 `hermes backup -k 0`（默认 `-k 3` 会剪掉旧 zip） | 推荐（实测 1.05G→406M，回收 62%） |
| 更新/后端重启之后，把其他运行时也重启一遍 | 避免新旧运行时同时持库 | 无 | 推荐 |
| 清理遗留的 emergency `.bak` 与 `retired-wal-*` 目录 | 省磁盘 | retired 产物无恢复价值（见上），但需用户确认 | 可选 |
| `database.journal_mode: delete` 遏制 | 没有 WAL 就不会被换掉 | 失去并发读写；Hermes 拒绝对已有 WAL 库在线降级，要停机手动切 | 不推荐 |
| 挂 `scripts/wal_inode_monitor.py` | 下次发生直接抓到换代的进程 | 低开销常驻 | 若再犯就上 |

## 读取历史会话内容（用户说「参考会话 <id> 的内容」时）

会话正文在 **state.db**，不在 `~/.hermes/sessions/`：后者只有写库失败时转存的零星 `.jsonl`，按它去找一个会话通常会"文件不存在"。

1. **先用 id 后缀查表定位**（id 形如 `20260926_173239_57ab28`，全量唯一；按后缀模糊匹配足够）：
   ```bash
   sqlite3 -header ~/.hermes/state.db "select id, source, datetime(started_at,'unixepoch','localtime') st, title from sessions where id like '%<后缀>%';"
   ```
   同一时间点附近会有多个会话（标题相同、带 `#2` 后缀）——用 title 与时间双侧对齐，别拿错那一个。
2. **提正文，先只取人话（不含工具输出与 reasoning），并按需截断**，否则一个长会话会把上下文吃光：
   ```bash
   sqlite3 -json ~/.hermes/state.db "select id, role, substr(coalesce(content,''),1,2000) c from messages where session_id='<id>' and role in ('user','assistant') order by id;"
   ```
   需要取证时再单独拉 `role='tool'` 的行（`tool_name` + `content`），不要把两批混在一起读。
3. **压缩交接受善**：首条 user 行常常是 `[CONTEXT COMPACTION …]` 交接单，不是用户指令——引用时不得把它当"用户说的话"。
4. `session_search(query='<session id>')` 可能返回 0 条——那不代表会话不存在，直接查库为准；`messages` 表同样**没有** `created_at`/`updated_at`，`sessions` 只有 `started_at`（REAL epoch）+ `last_activity_at`，写 SQL 前先 `.schema sessions`。

## 会话在 UI（侧栏/会话页）里看不到时：先证明存在，再解释过滤

用户说「我在 Hermes 看不到本对话」时，**不是数据丢失**。按两步走：

1. **CLI 是权威，UI 只是过滤器**：
```bash
hermes sessions list | head          # 当前会话就排在第一行，带完整 ID
sqlite3 -header ~/.hermes/state.db "select id, source, datetime(last_activity_at,'unixepoch','localtime') la, title from sessions order by last_activity_at desc limit 5;"
```
   ⚠️ `~/.hermes/sessions/sessions.json` 不是会话列表——它自述为 gateway routing 的 LEGACY MIRROR（把 `agent:main:<platform>:...` 映射到 session id）；拿它找会话会得出「没这个会话」的错误结论。
2. **机制（源码已验证）**：ACP（Coze 桥接）会话的 `source='acp'`，而 `web/src/pages/SessionsPage_sources.tsx` 把 `acp` 放进 `AUTOMATION_SESSION_SOURCES`（与 `cron`/`tool`/`webhook` 同类）；`SessionsPage.tsx` 的默认分类是 `useState<SessionFilterCategory>("chats")`，分类为 chats 时下发 `{excludeSources: AUTOMATION_SESSION_SOURCES}` → **ACP 会话在默认「对话」列表里被排除**，只有切到「自动化」或「全部」才出现。桌面端嵌入的是同一套页面。

**给用户的三条路（表格，推荐第一）**：① UI 顶部把分类从「对话」切到「自动化 / 全部」；② `hermes sessions list` / `hermes sessions show <id>`；③ 导出可读版 md（适合用户直接阅读，也便于贴群）。

**导出配方（不要把整个会话塞进上下文——工具行长且占 90% 字符）**：

```python
rows = con.execute("select id, role, content, tool_name, tool_calls, timestamp "
                   "from messages where session_id=? order by id", (sid,)).fetchall()
# 只写 role in ('user','assistant') 的 content；assistant 行的 tool_calls 只取 function.name
# 打印成一行「⚙ 工具调用 N 次：name1, name2...」，tool 行的 content 一律不导出
```

实测尺度参考：一个含多次长协作文档的会话 = 6 条 user / 98 条 assistant / 138 条 tool，全量 292k 字符，只导人话仅 28k 字符。

**不要为了让会话出现在「对话」里而改 `AUTOMATION_SESSION_SOURCES`** —— 那是源码改动（升级会被覆盖），且会把真正的自动化会话（cron/webhook）混进对话列表。如实解释过滤规则即可。

## 按主题清除转录内容（撤痕用，非故障处理）

当一次评估/调研被判定为「不采用」、用户要求清掉痕迹时，转录层是最容易漏的一层——它不只存在于 `messages.content`。

**转录实际会落到哪几张表**（清点时逐表查，别只查 messages）：

| 位置 | 装了什么 |
|---|---|
| `messages.content` | user/assistant 正文、tool 结果 |
| `messages.tool_calls` | 工具名与参数 JSON——**参数里常带目标字面量** |
| `messages.api_content` | 送给模型的旁路载荷（与 content 并存） |
| reasoning 字段 | 模型思考文本，可能复述目标名 |
| FTS / trigram 索引 | 由触发器与正文同步（`messages_fts_update` / `messages_fts_trigram_update` 等） |
| `state_meta.value` | 网关准入快照，单条可达 MB 级，内含首条用户消息与记忆上下文 |
| `session_admissions.payload_json` | 原始准入载荷 |
| `delivery_obligations.content` | 投递台账的待发/已发正文 |

**改写用 UPDATE、别 DELETE**：源码支持就地改写，且 FTS / trigram / 显示身份 / 转录修订等触发器会在 UPDATE 时自动同步索引。逐表 UPDATE 后再 `PRAGMA wal_checkpoint(TRUNCATE)` + `VACUUM`，否则旧字节留在已释放页。

**自污染陷阱（关键）**：每次工具调用的参数都写进本会话 transcript——清理命令里带目标名，等于边清边长。标记必须片段拼接（`A = "cont" + "ext"`）+ 参数化查询（`LIKE ?`），脚本、注释、复核命令都不写完整字面量。清理后必须再跑一次延时终扫。

**字节层 ≠ 逻辑层**：逻辑命中 0 之后，文件字节里可能仍有残留（已释放页、WAL 未 checkpoint）。汇报时分开报，别用单一「已清零」覆盖两者。

跨层清单与清理流程见 `hermes-memory-maintenance` 的 `hermes-memory-maintenance` 的 `references/topic-scrub-procedure.md`；本层的具体查询与改写配方见 `references/transcript-scrub.md`。

## 接手另一个会话的在办任务（用户说「在这里继续会话 <id> 的任务」）

不要只把对话正文读完就当接过了——正文是历史，**在办状态在磁盘上**。固定五步：

1. **定位并判「还活着」**：`select id,source,title,message_count,tool_call_count,datetime(last_activity_at,'unixepoch','+8 hours') la,archived,end_reason from sessions where id like '%<后缀>%'`。`archived=0` 且 `last_activity_at` 就在几分钟内 = 仍在跑，可接手。
2. **读任务档，不读 transcript 猜**：`ls -t ~/.hermes/tasks/*.md | head`，取该会话落的最新档；档里的 TASK-HEADER（目标/交付物/闸门/验收）就是合同，比对话更权威。
3. **只捞结论、不重放过程**：`select substr(content,1,700) from messages where session_id='<id>' and role='assistant' and length(content)>200 order by timestamp desc limit 6` —— 长回复多是结论段，短回复多为中间态（「等 X 席」这类）。工具行一律不读。
4. **清点仍在产生副作用的东西**（漏了会双跑/重复劳动）：`hermes kanban list | tail`（哪些卡 running/done）、`ps aux | grep -o 'kanban task t_[0-9a-f]*' | sort -u`（worker 进程是否真活着，卡面 running 不等于进程在）、`hermes cron list | grep -A3 <推送类任务>`、以及投递台账里 `state!='delivered'` 的行。
5. **汇报形状**：进度表（哪些已交付/在跑，附体量与时间）→ 我已在做的**独立复核结果** → 下一步等你批的动作 → 一句话声明本轮是否碰了生产文件。

纪律：接手后**重新验证前任会话里的关键断言**——转录里的「已验证」是前任的自述，代码类断言（返回签名、常量调用点、正则行为）当场用 `grep -n` / `--help` 复跑，不直接继承结论。

## 陷阱

- **侧栏的树形缩进（`└─ `/`├─ `）或界面上的「分支」字样都不能证明「这是分支会话」**：缩进只表示有可见父会话，重置续接／真分支／压缩延续都长这样。判定只看 `model_config` 标记（`_branched_from` vs `_reset_from`）与消息是否从空开始；只有截图时先取 DB 再逐行对齐，不得凭 UI 断言。
- 别把桌面后端的"重启"读成用户操作：`Ignoring stale Hermes backend exit (SIGTERM)` 是 app 已经换过后端之后才收到的旧进程退出通知，说明新旧两个运行时曾同时持库。
- macOS 上 `iter_deleted_sqlite_sidecar_holders()` 恒返回空（holder 扫描是 Linux-only），所以"打开前拒绝"那道守卫在 macOS 不会响；你看到的报错来自**进程内身份比较**。写结论时不要引用错守卫。
- `state.db` 可能很大且 FTS 索引占大头：用 `SELECT name, sum(pgsize)/1048576.0 mb FROM dbstat GROUP BY name ORDER BY mb DESC LIMIT 8` 拿真实占用，再谈瘦身收益。
- 只读库里 `messages.timestamp` 是 **epoch float**、`sessions` 主键叫 `id`（不是 `session_id`）、没有 `created_at` 列——直接照常识写 SQL 会连错两次，细节见 references。同库的 `delivery_obligations` 主键是 **`obligation_id`**（没有 `id` 列）、会话列叫 `session_key`（不是 `session_id`）；`state='abandoned'` 的行已超重试窗口，进程内永不自愈，只能在汇报里点出来由用户决定是否人工补发。
- 在 terminal 里做后台对照实验不要用 `&`：改用 `execute_code` 里的 `subprocess.Popen`，可同时拿到 stdout 与退出状态。

## 参考
- `references/state-db-forensics.md` — 常用查询/路径/日志抽取片段、manifest 字段解读、排除法清单
- `references/session-identity-lineage.md` — 新会话/分支/压缩续接/子代理判定表、血缘取证命令、桌面侧栏渲染链、本类问题答法模板
- `references/wal-generation-guard.md` — 守卫机制细节、平台差异、恢复工具动词表、**未复现的成因变体清单（不得当成结论）**
- `scripts/wal_inode_monitor.py` — 0.3s 轮询 `-wal/-shm` inode，变更即快照进程表，用于抓"谁换了代"
