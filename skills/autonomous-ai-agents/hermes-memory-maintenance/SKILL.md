---
name: hermes-memory-maintenance
description: "Use when 用户要压缩/清理/查看 Hermes 记忆预算(MEMORY/USER PROFILE)或记忆备份。"
version: 1.3.0
author: Hermes Agent
license: MIT
platforms: [macos, linux, windows]
metadata:
  hermes:
    tags: [memory, backup, compression, hermes-config, budget]
    category: autonomous-ai-agents
    related_skills: [hermes-memory-providers, hermes-memory-providers, hermes-trace-scrub]
---

# Hermes 记忆预算维护

管理 MEMORY（personal notes，上限 4500 字符）与 USER PROFILE（上限 3000 字符）两个常驻记忆预算：备份、审计、压缩、恢复。

## 铁律（用户强制，2026-08-23 确立）

**每次压缩/删除 MEMORY 或 USER PROFILE 内容前，必须先完整备份当前记忆，确认备份成功后才允许执行任何变更。**

1. 导出完整快照到 `~/.hermes/backups/memory/memory_<YYYYMMDD_HHMMSS>.md`（内容 = 系统提示中注入的全部条目原文，逐条列出，含条目编号）
2. 用 `date +%Y%m%d_%H%M%S` 生成时间戳文件名
3. 确认 write_file 返回 verified 后才动 memory 工具
4. 压缩后再写一份 post-compression 快照对照

### 补充铁律：**任何**记忆写入前先快照（2026-10-11 新增）

上述铁律只覆盖「压缩/删除」。实测 `~/.hermes/memories/` 里的自动备份是**不定期**的（最近两次为 `MEMORY.md.bak.20260809_173643` 与 `backup_20260913_231626`），所以**单条 add 也常常没有即时回滚点** —— 2026-10-11 归档 MOA 闸门条目即如此，只能事后补备份。

**动作固定为脚本，不靠记性**：

```bash
bash ~/.hermes/scripts/memory_snapshot.sh --note "<本轮要写什么>"      # MEMORY + USER
bash ~/.hermes/scripts/memory_snapshot.sh --only memory --note "..."    # 只 MEMORY
bash ~/.hermes/scripts/memory_snapshot.sh --hindsight --note "..."      # + 整库 pg_dump Hindsight
```

- **改 Hindsight 库内容必加 `--hindsight`**：不带该 flag 的快照**只拍 `memories/MEMORY.md` + `USER.md` 两个文件**，而 Hindsight 数据实体在 `~/.pg0`/`~/.hindsight`（HERMES_HOME 之外，**不在官方 full-backup zip 内**）。只跑旧脚本就去改库 = 拿着“已快照记忆”的说法而无回滚点。脚本已接线（实测 2026-10-25）：`--hindsight` 会调 `~/.hermes/scripts/hindsight_backup.sh`（从 `~/.pg0/instances/<inst>/instance.json` 读连接参数、`pg_dump --format=custom`、断言体积与 sha256、留最近 5 份）。

- 输出 `~/.hermes/backups/memory/memory_<YYYYmmdd_HHMMSS>.md`（两份全文 + 字节/字符/条目数/sha256 元数据）；同秒重复调用自动加 `_1/_2` 后缀不覆盖；不自动删除历史快照。
- 脚本已实测（2026-10-11）：元数据 sha256 与现网文件逐位一致（MEMORY `ba6bdc00…27f1`、USER `f028374e…e1d6`）；字符数/条目数取 live 文件实测，非估算。
- **顺序铁律**：先快照 → 再调 memory 工具。禁止先 stage 或写入再补快照（那时改前状态只存在于 8/9 月旧快照里）。

### 写入后验收三件套（2026-10-11 实测口径）

批准落盘后不要只看「成功了」——按三条硬证据复核：

1. **逐字比对**：把提交的 `content` 与磁盘条目做 `disk == submitted` 字符串比较（含全角/半角与括号），不靠肉眼；
2. **算术闭环**（只新增时）：`改前字符 + 3×新增分隔符数 + Σ新增条目字符 == 改后字符`。例：`2214 + 3 + 231 = 2448` = 磁盘实测 → 精确吻合即证明**既有条目逐字未动**（比逐条目视更可靠）；
3. **sha256 留档**：写入后 sha256 与快照里的「改前 sha256」并列记录，作为回滚锚点。

> ⚠️ 审批只发生在写入**前**（staged → 用户批准 → 落盘），落盘后**没有机制自带的二次校验**——第 1、2 条是手动补的，不是自动化。

## 标准流程（PM 模式：方案过目 → 用户确认 → 执行）

1. **备份先行**（见铁律）
2. **审计分类**：每条目分三档
   - 🔴 保留：行为红线、运维命脉（cron ID）、进行中项目的活跃状态
   - 🟡 压缩为指针：细节有兜底（报告/skill），记忆里只留结论+红线+指针
   - 🟢 删除：完全重复，或有文件兜底
3. **验证兜底（关键，防指针悬空）**：压缩为指针前必须实际验证目标存在且含细节
   - skill 兜底：`find ~/.hermes/skills -name SKILL.md | grep <名>` 确认存在，再 grep 关键规则词确认细节真的在里面
   - 报告兜底：`ls` 文件存在
   - 本项目教训：#5 代码评审5维校验压缩为"详见skill hermes-memory-providers, hermes-trace-scrub"后 grep 发现 skill 无该定义 → 指针悬空，需补进 skill 或恢复原文
4. **方案过目**：表格列出每条 现状/操作/压缩后/省字符/退路，用户确认后才执行（用户拒绝"先斩后奏"）
5. **执行**：memory 工具批量 operations
6. **压缩后快照 + hindsight_retain**：被压缩条目的完整原文 retain 进 Hindsight（与文件备份形成双保险）

## 记忆工具陷阱

- **批量 all-or-nothing**：memory operations 数组任一条 old_text 不匹配 → 整个批次回滚，零条生效（本次实测：old_text 写"查重"、原文是"查重复"，一字之差导致 10 条全部回滚）。每条 old_text 必须与原文完全一致且唯一；失败后从报错 current_entries 核对原文再重发。
- **"详见skill X"指针悬空**：skill 里没有细节 = 空指针。压缩到 skill 前先 grep 验证；若悬空，把细节补进 skill（长期）或从备份恢复原文。
- **区分条目类型，删除风险不同**：
  - 行为红线（如"单模型模拟多角色→必须MOA/Kanban"）——用户 3 次以上纠正过，删前必须明确提示，让用户在知情下决定
  - 进行中项目的活跃状态（如"待拍板 A/B/C"）——删了丢决策上下文，保留
  - 用户自评"前期不熟悉Hermes导致的画像"类条目（沟通偏好、环境事实）——有兜底可删，但提示每条的兜底位置
- **估算省字符 vs 实际**：方案里的省字符数是估算，实际以 memory 工具返回的 usage 为准。
- **写入审批闸门下的"成功"是假成功**：`{staged: true}` 只代表提案入队，磁盘一个字节都没变；不读盘核验就宣布完成 = 虚构执行结果（诚实铁律下的硬违规）。
- **pending 提案的内容以 JSON 为准**：`~/.hermes/pending/memory/<id>.json` 里有完整 `content`/`operations`，用户问「到底要改成什么」时读它，不要凭记忆复述。
- **数提案数量要把单条形态算进去**：pending 记录有两种形态 —— 批量的 `payload.operations` 数组，和单条的 `payload.content` + `payload.action`（**没有** `operations` 数组）。只数 `payload.operations` 会漏掉单条形态的那一批 → 对账时「几批」与「几个写操作」两个数字都对不上。按「批数」与「写操作数」两个口径分别报，别让一个数掩盖另一个。
- **提案内容可能被同一 skill 已落盘的正文覆盖**：落盘前先 grep 目标 skill 的正文，同一件事已写进 skill 的就别再写进 MEMORY（双份真相源，且 MEMORY 预算更贵）。反过来，MEMORY 里已有等价条目时也别再落一条新的。

## 写入审批闸门（`memory.write_approval: true` 时）

配置开启后，`memory` 工具的每次写入（add/replace/remove/batch）**都不落盘**，只返回 `{success: true, staged: true, pending_id}`，提案写到 `~/.hermes/pending/memory/<id>.json`。

- **用户问「我要批准什么？」= 汇报没写清，直接给逐字对照**：不要复述机制或让他自己去 `/memory pending` 翻。出一张表：`现在是（原文逐字）` → `批准后（新文逐字）`，**只把改动的那几处加粗**，再补两行——① 明确列出**不会发生**的事（不碰哪个文件 / 不新增不删除条目 / 不碰某个口子）；② 批准命令原文（`/memory approve`）。用户会把「批准」理解成一次全量授权，让他确认的必须是**差异**，不是新全文。
- **staged ≠ applied**：禁止对用户说"已改好/已落盘"。汇报必须含三项：pending_id、磁盘现状（实测字数 + sha256，证明未变）、批准方式（对话框发 `/memory pending`，可逐条 approve 也可攒到最后一次批）。
- **两边核对**：改前读一次文件（`len(raw)`、`raw.count('§')`、sha256）并存快照到 `~/.hermes/backups/memory/`；用户批准后再读一次确认字数/条目数真的变了。
- **队列里有历史 pending**：`ls ~/.hermes/pending/memory/` 列一遍，标明哪些是本次产生、哪些是陈的，但不要替用户决定批准哪些。
- **一条一 stage，pending 清单滚动维护**：每轮回复把 `旧→新` 的 pending_id 清单列出来，用户最后统一批准。
- 备份文件与 sha256 快照是这里唯一的回滚手段（pending 提案被 discard 即消失）。
- **批准入口是斜杠命令，不是弹窗**：用户说"我批准了"不等于队列被消费——先 `ls ~/.hermes/pending/memory/` + 读盘 sha256 核实，再回复。实测过"用户以为批完、pending 一个没少、磁盘字节未变"（点错了别的审批弹窗）。核实后把命令原文写给他：查看 `/memory pending`、批准 `/memory approve <id>`、一次全批 `/memory approve all`、反悔 `/memory reject <id>`。实现位置：`hermes_cli/write_approval_commands.py` → `tools.memory_tool.apply_memory_pending`。
- **用户已经在对话里明确批准后，不必再让他手输 slash 命令**：直接调同一个 handler 即可落盘（**与 `/memory approve` 走完全相同的代码路径，不是绕过闸门**）：
  ```python
  import sys; sys.path.insert(0, "~/.hermes/hermes-agent")
  from hermes_cli.write_approval_commands import handle_pending_subcommand
  from tools import write_approval as wa
  from tools.memory_tool import load_on_disk_store
  print(handle_pending_subcommand(wa.MEMORY, ["approve", "<pending_id>"], memory_store=load_on_disk_store()))
  ```
  返回 `Approved N memory write(s).` + 每条改动前原文。**必须用 Hermes venv 的 python**（`~/.hermes/hermes-agent/venv/bin/python3.11`）：系统 python3 是 3.9，不支持 `X | Y` 注解语法，导入即 `TypeError: unsupported operand type(s) for |`。
  - 提案 JSON 里的 `matched_entry` 是**锁定锚点**：批准时精确替换该条，不会误伤同句的其他条目。批准前先核 `matched_entry` 与磁盘原文逐字一致且唯一。
  - 批准后提案从 `~/.hermes/pending/memory/` 移除，仍在则说明没批准成功。
- **字符数 ≠ 字节数（中文条目）**：MEMORY.md 条目含中文，UTF-8 下 1 汉字 = 3 字节。**算术闭环必须用字符数**（`len()`），拿 `wc -c` 做字节核对会差出几倍，误判为"文件被改坏"。
  - ⚠️ `wc -m -c -l` 一次给三个数时 **`-c` 覆盖 `-m`**，拿到的是字节数不是字符数——字符数要单独跑 `wc -m` 或直接 `len()`。字节数偏大时先查自己是不是把 `-c` 和 `-m` 放进了同一条命令，**别归因成「LANG 不是 UTF-8」**：那会让一次命令拼接错误被当成环境问题排查半天。
  - 精确口径：条目用 `\n§\n` 连接，故 `len(raw) − Σlen(条目)` 恒等于 `3×(n−1)`；改写单条时 `改后字符 − 改前字符` 应恰好等于 `新条目字符 − 旧条目字符`。
  - **末尾换行**：MemoryStore 写盘会去掉文件末尾换行（未写入的 USER.md 同样无尾换行）。字节差比预期少 1 属正常，**不是本次编辑的副作用**——判定前先拿同口径的另一份文件对照。
  - 条目数用 `raw.count('§')` 口径（§ 分隔符），**条目数 = `raw.count('§') + 1`**（分隔符比条目少一个）；不要用"非空行数"（会多算，把 16 条数成 31 条，误报"条目数变了"）。
- **一条消息只允许一条 slash 指令时，用 `/memory approve all` 一次清队列**：多条 pending 按创建顺序应用。已经 stage 成「先 replace、后 remove」的成对操作会自然收敛（先改写、再把改写后的条目删掉，净效果＝删除）；顺序反了则是 `remove` 先成功、`replace` 报一条 `Failed: …no match`，最终状态**仍然是删除**——复核时按此解释成对的 replace+remove，不要当故障报。批量前先只读打印队列顺序（`tools.write_approval.list_pending("memory")` 的 id/action/created_at），把预期结果告诉用户，再让他发那一条命令。
- **用户说「不要进 MEMORY、可以进 hindsight」时**：这是两件事——① 对该条 stage `remove`；② **当场执行 `hindsight_retain`**（这句话就是该次 retain 的批准，不必再问一遍）。retain 后必须 `hindsight_recall` 回读验证命中才算写完（外部写入不回读＝未验证）。顺手查一份同主题的旧 hindsight 条目：新事实常已取代它（例如「兜底仅为静态备用」已被「兜底已改」取代），如实提示用户「要不要补一条 supersede」，不要留着旧条目让未来的会话按错的读。
- **批准后逐条复核，不只看字数**：① 每条改写与裁定文本**逐字**比对（`a == b`，不靠肉眼）；② 每条删除项做"应已消失"检查；③ `raw.count('§')` 与首尾片段确认格式没坏；④ 条目数/字数/字节/sha256 前后对照。全文替换与批量操作都可能顺带吃掉相邻条目。
- **用户可能顺手把队列里的陈 pending 一起批掉**：最终字数与"本轮模拟值"的差值 = 那条陈条目的字数 + 分隔符数（`3×(n−1)`）。复核时把差值归因写清，别当 bug 报。

### 破坏性 op 必须带 matched_entry（条目指针），写死 old_text 的裸 patch 会被拒（2026-11-01 实测）

官方 memory 处理器对 **replace / remove 这类破坏性 op** 要求每个操作附带 `matched_entry` —— 即该条目在批准时的**完整原文**。缺指针时 apply 直接拒绝：

> `This destructive pending write predates entry pinning and cannot be verified`（`tools/memory_tool.py:363`）

- **正确做法：先钉指针、再 apply** —— 先调 `tools.memory_tool._pin_matched_entries(store, payload)`（`tools/memory_tool.py:64`，内部走 `store.resolve_batch_entries`，`tools/memory_tool_store.py:546`，逐条填 `matched_entry`），再调 `apply_memory_pending(payload, store)`。
- **add op 不是破坏性，不需要指针**，可直接进 batch。
- 排障提示：手写 `old_text` 的裸 patch 被拒时，先看报错是不是这条 pinning 报错，别误判成「old_text 与原文不一致」再白白重试。

### 预算闸门卡的是字符不是 token：别为省空间改英文（2026-11-01 实测）

`memory_char_limit` / `user_char_limit` 按 **`len()` 字符数**判定，与 token 无关。同义内容**英文版字符数是中文版的 1.71–2.55 倍**（本轮多条草稿实测区间）——把条目翻成英文不仅不省预算，反而显著变长。中文正文就是预算最优解。

### 预算上限以 config.yaml 为准，头部百分比会滞后（2026-11-01 实测）

- `memory.memory_char_limit = 5500`（**不是 4500**）、`user_char_limit = 3000`（`config.yaml:376-377` 逐字实测）。
- MEMORY/USER **头部的百分比与字符数展示可能滞后**，别拿它判断「还能批几条」；判定前用 `len(open(...).read())` 现算，或按 `Σ条目净字符 + 3×(条目数−1)` 闭环复核（`tools/memory_tool_store.py` 的 `ENTRY_DELIMITER="\n§\n"` 口径）。

## 容量治理模式（超限时的完整处置）

MEMORY 超 `memory_char_limit` 时，先跑**三通分类**，再谈扩容。扩容是最后手段，不是第一手段。

### 三层内容路由（决定「压缩」到底压成什么）

| 内容性质 | 落点 | 判据 |
|---|---|---|
| 环境/事实 | 留 MEMORY | 路径、端口、配置值、版本号、行为约束、高频速查 |
| 方法论/流程/踩坑清单 | 下沉 skill | 多步骤配方、判据表、复现步骤 |
| 一次性细节 | 进 Hindsight | 单次结论、长清单、召回即用的原始记录 |

**下沉前必须先证明目标 skill 文件真的会收到这段内容**——不是「skill 目录里有这个 skill」，而是「这段内容真的进了那个文件的某个小节」。用「唯一锚点 + 纯追加」写入，落完 grep 目标文件确认新增小节命中，**再去改 MEMORY 侧的指针**。顺序反了就是指针悬空。

### 扩容决策（先压后扩，扩了要说清触发条件）

三条同时满足才谈扩容，且必须写明触发条件：

1. **压缩空间已用尽**——三通分类跑完，该下沉的已下沉、该进的 Hindsight 已进，剩下的都是环境事实类；
2. **有具体触发条件**，不是「空间不够」——例如「每轮新增 N 条以上环境事实」「占用连续 M 次 >X%」「某高频任务反复需要同一条事实」；
3. **代价已业务域**——扩容是**每轮每会话的固定成本**（`MEMORY.md` 全量注入 system prompt），不是一次性开销 → 报「扩到 X 后每轮多付约 Y token」。

不扩情景下也要给出**压缩后的最终占用预估**，与扩容情景并列对比，让用户选。

### 方案侧的算术也要闭环（落盘前）

方案表里写的**目标字符合计**必须由脚本按行重算，别信手写的总数——手写合计与逐行求和不符时，执行者会照着错的合计判断「还差多少」，把该压的没压。算术在**批准前**复算，能省一整轮返工。

判据写法（禁自比 / 禁引用不存在的值 / 禁编码操作要破坏的不变量）见 `kanban-orchestrator` 的「判据的三个必禁形态」一节。

## 逐条过模式（用户要求"逐条过"时的输出格式）

用户可能先要一整张总表（编号/原文/建议/可省字数），再改口"逐条过"——两种都要能出：总表建全局取舍，逐条拍板。逐条格式：

1. 标题 `第 N 条 / 共 M 条`，下面贴**原文全文**（不要只给摘要，用户是看着原文做保留/删除/改写决定的）
2. 一句话我的建议 + 这条护住什么（为什么不能整条删）
3. 编号选项表：**①（推荐）必须排第一**，列 `选项 | 内容（含改写后的完整文本，可直接落盘） | 字数 | 净省`；覆盖 推荐改写 / 更激进改写 / 保留原样 / 整条删除 / 你自填 五项
4. 结尾一句"我的倾向：①（理由）"
5. 用户回编号 → stage → 报 pending_id → 进下一条

- 字数用脚本实测（`len(s)`），不要口算；合并两条时把"原合计 vs 合并后"都列出来给净省。
- **合并/迁移选项会顺带吃掉后面的条目**：合并生效后明确说"第 X 条已被本次合并吸收，过到它时跳过"，否则会出现重复处理。
- **跨文件重复（MEMORY ↔ USER）优先提"合并/迁移"**，不要单侧删除：同一规则分居两处时，将来改一处必漏一处。迁移到 USER 前先算 USER 的剩余预算，超 80% 就同时给 USER 的精简建议。

### 取证先行（下删除/改写建议前先查，不凭印象）

- **"重复"必须实测**：删除建议的前提是"别处有正本"。先 `hindsight_recall` 查同义记录（实测过召回 3 条、其中 1 条与本条一字不差）、读 USER.md 对应条目，再下结论；建议里写清正本在哪。查不到正本就标 ⚠️ 丢失风险，让用户在知情下决定——**不要为了凑"可省字数"把风险略去**。
- **规则类条目的机制要读源码核实**：例如"user-owned = frontmatter 无 `created_by: agent`，`hermes curator adopt <name>` 是唯一入口"来自 `hermes_cli/curator.py` + `tools/skill_manager_guards.py`。核实后写成判据，比照抄一份会变的名单耐用。
- **环境事实类条目常与现网漂移**：改/删前读一遍活的配置（如 `config.yaml` 的 `auxiliary.vision`），常发现记忆里是旧值。这种"删除"其实是删过期事实——如实说明，别让用户以为自己删掉了有效配置。
- **条目来源可查但要诚实**：`grep -rl '<句子片段>' ~/.hermes/backups ~/.hermes/memories/backup_*` 能定位它最早出现在哪个快照（例：08-23 快照无、09-13 快照有 → 这期间写入）。查不到原始那一轮对话就直说"更精确来源无记录"，不要编。
- **先分清记忆住在哪一层，再谈 token 成本**：MEMORY/USER 渲染进 **system prompt**（`tools/memory_tool_store.py`），而 Hindsight 召回内容包成 `<memory-context>` 挂在**用户消息**上（经 `api_content` sidecar 上线）。两者的成本行为相反——system prompt 层的内容不进 MOA 参考席（参考层整段丢弃 system prompt），改它省不到 MOA 的钱；召回块才会被每席复制、逐轮累积。有人问「某条记忆是不是很费 token」时先做这个分层判定再给建议，**不要顺着前提去改记忆**（业务域命令见 `hermes-review-fleet` 仓的 `moa-multi-model-review` skill）。
- **引用记忆原文只认 live 文件**：grep 会同时命中 `~/.hermes/memories/MEMORY.md` 与 `backup_*/`、`*.bak.*` 快照。报行号、字数、哈希一律取 live 文件；备份只能作为「历史版本」引用并显式标注，否则会给出过期原文与错行号（历史来源可写成「原文见 `backup_<时间戳>/MEMORY.md:<行>`」）。

### 改写原则（改写选项怎么写）

- **判据 > 硬编码名单**：会变的清单（哪些 skill 属某类、哪些模型/档位可用）换成可现场查的判据 + 查询命令，既省字又不会过期。
- **阈值/日期写全年份**（`至2026-09-20`），记忆被单独读到时不会像过期文本；到点类判据保留"到期复核"钩子。
- **删自证式描述**（"实测可用""细节已存 hindsight""已迁入某文件"），保留可执行事实：路径、命令、判据、失败现象。

### 收尾（全部拍完后）

1. 把 pending 的最终内容**套回原文模拟**（脚本 join 后 `len()`，不要口算），报"原 N 条/X 字 → 裁定后 M 条/Y 字"，并标明是模拟值、批准后须再实测复核。
2. 出一张裁定台账：`# | 裁定 | pending_id | 结果(字数)`，用户对着它一次批完。
3. 列出"需用户点头的尾巴"：降级转存 hindsight（**不擅自 retain**）、队列里非本次产生的历史 pending。
   - 例外：用户明确说「这条可以进 hindsight」时即视为授权，直接 retain（见上方闸门小节）。
4. 模拟值必须可复现：文件条目以 `\n§\n` 连接，因此 `len(raw) − Σlen(条目)` 恒等于 `3×(n−1)`。复核时用同一 join 方式重算——模拟与实测应逐字相等；不等就先查"陈 pending 被一起批"与"工具重排了分隔符"这两种成因。

### 作用域：MEMORY 只管本 profile

`~/.hermes/profiles/<name>/memories/` 与默认 profile 各自独立。**要让 worker/orchestrator 也遵守某条纪律，必须写进它们会加载的 skill（如 `devops/kanban-worker`）或卡 body——光写自己的 MEMORY 无效**；两边都写才叫生效，改完报 size + sha256 前后变化作证据。

## Hindsight 库清理（curation）——能力边界与铁律

实测 2026-09-15（bank=hermes，API `127.0.0.1:9177/v1/default/banks/hermes`，pg0 实例 `psql postgresql://hindsight:hindsight@127.0.0.1:5432/hindsight`、二进制在 `~/.pg0/installation/<ver>/bin/`）。**先查能力边界再设计删除方案，否则方案会在执行时整体不可行。**

### 硬边界（实测，勿凭印象）

| 事实 | 后果 |
|---|---|
| 单条 memories 端点只有 **GET/PATCH，无 DELETE** | 逐条处理只能走 `PATCH`；`DELETE /memories?type=` 是**清空整库**且不可撤销，严禁用于删单条 |
| `PATCH {"text": …}` 可就地改写，但官方语义含 **"drops its derived observations and links, and triggers re-consolidation"** | **改写与作废 churn 同级**，不是“安全编辑”；改完其派生 observation 从 list 消失 / 单条 GET 变 404 = 预期行为，别重试或当丢数据报警 |
| 已 `invalidated` 的条目**不可再改 text**（400 `Cannot edit an invalidated memory; revert it to 'valid' first.`） | 要“改写 + 退役”只能三步：`state:valid` → `text` → `state:invalidated` |
| **只有 world/experience 可被 curation**；observation 返 HTTP 400 `… is a observation; only world/experience facts can be curated. Observations are derived and regenerate from their sources.` | **observation 层（派生层）无法手工作废**；要清只能清其**上游源**（源作废→派生观测自动剪除） |
| 接口面不要猜 | `curl -s http://127.0.0.1:9177/openapi.json` 列全部 path+method，请求字段看 `components.schemas.UpdateMemoryRequest`（可用：`text/context/occurred_start/occurred_end/fact_type/entities/resolve_entities/state/reason`） |
| **只有 world/experience 可被 curation**；observation 返 HTTP 400 `… is a observation; only world/experience facts can be curated. Observations are derived and regenerate from their sources.` | **observation 层（派生层）无法手工作废**；要清只能清其**上游源**（源作废→派生观测自动剪除） |
| `PATCH state='invalidated'` 是 soft-retire，官方描述称 Reversible | **实测仅部分可逆**：unit 本体可回（24 字段 21 个逐位一致、embedding 重算 cosine≈0.998），但**派生子观测被物理 DELETE、revert 不恢复**；links 重算而非还原（89→70：丢28/增9/42 条改 weight、created_at 全刷新）；且 revert 触发全库 reconsolidation（links +545） |
| `UpdateMemoryRequest` 无 `tags` 字段 | 「打标签再按 tag 过滤召回」路线不可行 |
| `DELETE /memories?type=` 是按类批量删除 | **危险端点**，写进卡内禁令 |
| **`DELETE /v1/default/banks/{bank}/memories`（不带 query）是清空整库** | OpenAPI 原文 *"This is a destructive operation that cannot be undone"*；带 `?type=` 只删一类，不带则**删光全部记忆**——两个都要写进卡内禁令 |
| **已 invalidated 的 memory 不能改 `text`** | HTTP 400 `Cannot edit an invalidated memory; revert it to 'valid' first.`；固定三步：`state:valid` → `text` → `state:invalidated` |
| **PATCH `text` 会剪除派生 observation 并触发全库重整合** | 官方描述即写明 *"Re-embeds the memory, drops its derived observations and links, and triggers re-consolidation"*；「只想改个字」也有不可逆代价 |
| recall 返回顶层键是 `results`、条目类型字段是 `type`（不是 `fact_type`） | 解析踩坑点 |
| **`memories/list` 默认只返回 `state=valid`** | 归档条目（`invalidated`）不在默认结果里 → 只查默认列表会得出「残留 0 条」的**假阴性**。清点残留必须显式分别请求 `state=valid` 与 `state=invalidated` 各扫一遍 |
| recall 支持 `types` / `tags`+`tags_match` 过滤（实测生效）；`query_timestamp` 只微调排序、**不能**当时间过滤 | 零删除替代路线的真实边界 |

### 铁律

- **先选「改写」还是「作废」，再动手**：事实本身错/已无价值 → 作废；**事实没错、只是值变了**（模型换版、待办已完成、配置已统一）→ 改写 `text` 为完成态。误作废会连带杀掉不可恢复的子观测与 links、并丢掉“我们曾以为 X”的推理链；误保留则会让旧断言继续随 recall 注入，**下游 agent 呰它当权威依据**（实测：机器人照库内旧模型断言自报，用户据此怀疑换版失败）。
- **用户批准的条数是逻辑条数，物理行数通常更多**：同一句断言按「源 session × fact_type」展开（实测“2 条断言”= 4 行）；而关键词全库命中的进一半是**引述历史的正当记录**（性能对照、榜单选型、排查事实），这些该留。定清单前按语义分类：现在时断言（改/废）、引述“曾自报 X 有误”（留）、已完成待办的流水（改写为完成态）。
- **“已清到 0 条”必须翻页扫完全库**：`GET /memories/list` 返回 `{items,total,limit,offset}`，键名是 `items`（不是 `memories`）、正文是 `text`（不是 `content`）——猜错不报错、只是静默拿到空列表，**看起来就像已清干净**。`limit` 有上限而 `total` 才是真数（实测 total 19,143、首页只回 3,000）。验收另需真跑一次 `hindsight_recall`（比扫库更贴下游）+ 在出错那个会话上追加一问做端到端，并断言 `MEMORY.md`/`USER.md` 的 sha256 与动手前逐位一致（证明只改了库、没顺手改文件记忆）。
- **深度语义单一来源**：作废/改写/partly-reversible/churn 的完整实测口径见 `hermes-memory-providers` 的 `hermes-memory-providers` 的 `references/hindsight-curation-and-cleanup.md`（本节只留“会改变行为”的硬边界，不重建副本）。

- **「零副作用」≠「该删」**：`无 memory_links + 无派生子观测` 这个筛选条件**结构上等价于「是 observation」**（派生层天然无链接、无子孙）——恰好命中唯一不可作废的一层。下清单前必须**同时按 `fact_type` 分层**，只对 world/experience 下 PATCH。
- **先分类型再谈方案**：`select fact_type, count(*) from memory_units group by fact_type` 是设计任何清理方案的第一步。
- **备份必须含 `memory_links` 全列**（from/to/type/entity/weight/created_at/bank）：历史事故（2026-09-14）级联删 291 行 links 且未备份，官方 restore 不恢复边。
- **可删的判据是内容时效性，不是副作用等级**：关键词筛出的「过期候选」常混着规则（如归档流程）、活跃待办（"待用户决定"）、偏好与口径——**逐条人工判过再删**，或先出清单让用户扫一眼；宁可少删。
- **库在持续写入**（实测本对话本身被写入：8447→8483→8517→8659，约 +400/日），验数只比「操作前后」增量，别拿旧快照当基线；`pg_stat_user_tables.n_live_tup` 是估算值，真值用 `count(*)`。
- **关键 API 事实先实测再写进卡**（HTTP 状态码 + 错误原文），让 worker 卡内的判据可执行；发现非 2xx 必须停手上报（停工纪律）。

### 源侧止血 > 事后清理

`retain_mission` / `observations_mission`（bank config，实测可写且立即出现在 `GET /config`）用于写入抑制指令（如「只记录长期价值事实：定稿结论/决策/口径/判例/规则；不记录进行中进度、过程流水、临时待办」）。`retain_custom_instructions`（默认 null）与 `directives`（默认空）是另外两个候选旋钮。

实测污染形态（就是事后要人工逐条改写的东西）：「剩余待办：④…⑤…」「X 待用户批准」「有意保留 Y（可选择性改为 Z）」这类**过程条目被当成 world 事实写入**，任务一完成它们立即变成过期权威，且会随 recall 注入下一轮会话、被当成已确认事实引用（与“旧模型 ID 断言带偏机器人”同一机制）。故清理时必须连这类条目一起改写为完成态，不能只改“硬事实”那几条。

查污染面（一次跑完再定清单）：
```bash
curl -s "http://127.0.0.1:9177/v1/default/banks/<bank>/memories/list?limit=1000&offset=0" | \
  python3 -c "import sys,json;d=json.load(sys.stdin);print('total',d['total']);\
  [print(m['id'][:8],m.get('fact_type'),m.get('state'),(m.get('text') or '')[:70]) for m in d['items'] if any(k in (m.get('text') or '') for k in ('待办','待用户','可选择性','有意保留'))]"
```

**改配置前先读源码确认该机制注入的是哪个 pipeline（retain 抽取 / consolidate / reflect）——只有作用于抽取或巩固的才真能止血**；只进 reflect 提示词的对源头无效。改前备份 `GET /config` 与 `GET /directives`，并给出回滚命令。observation 层的存量噪音按设计只能靠清上游消除，故源侧止血是唯一可持续解法。

## 主题撤痕（清掉某主题在所有层的痕迹）

当某个评估结论是「不适合、不引入」，用户要求「清空记录痕迹」时，**只回一句「没装」是不够的**——评估本身会留下下载缓存、探针脚本、会话转录、记忆条目、日志与快照。撤痕是独立的一类工作，流程与命令见 `references/topic-scrub-procedure.md`。

三条最容易踩的（详见 reference）：

- **清点必须双查**：默认 list 只给 `valid`，残留判定要用显式 `state=valid` + `state=invalidated` 各扫一遍，否则报「0 残留」是假阴性。
- **清理器会污染自己**：每次工具调用的参数都写进本会话 transcript，命令里带目标字面量 = 边清边长。标记必须**片段拼接 + 参数化查询**，脚本、注释、复核命令都不写完整字面量。
- **压缩格式的备份 grep 必然 0 命中**：PostgreSQL custom format dump 是压缩的，必须解开后再查，否则会给出「备份干净」的假象。

## 恢复路径

被删除/压缩的原文可从：
- `~/.hermes/backups/memory/memory_<时间戳>.md`（完整快照，含编号）
- Hindsight retain（若有）
- 项目报告 docs/ 与 skill references

## References

- `references/memory-compression-2026-08-23.md` — 首次压缩实战记录：A+B 合并方案、15 处变更、5维校验指针悬空修复、条目删除清单
- `references/topic-scrub-procedure.md` — 主题撤痕全流程：标记集选取、逐层清理（安装/缓存/记忆/会话/日志/备份）、假象分辨（压缩备份、字节残留、二进制巧合）、延迟终扫
- 多 Agent 执行记忆/技能治理（worker 只能出草稿的机制原因、卡位设计、pin→dry-run→apply 落盘通道、skill 唯一锚点纯追加、副本同步矩阵、落盘后可断言的自检清单）→ 跨仓文档，未随本仓分发
