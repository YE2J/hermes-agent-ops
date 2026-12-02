# 技能库自动写入治理（curator / background review）

技能库不是只有你会写。**判据先行：任何「我的改动被覆盖了」或「库是干净的」结论，都必须落到 ledger + 磁盘 sha 上，不能凭印象。**

## 一、三种写入来源，各自的开并不是同一个

| 来源 | 何时发生 | 开关 | 关键限制 |
|:-----|:---------|:-----|:---------|
| 定时 curator walk | 按 `curator.interval_hours` 周期跑 | `hermes curator pause` / `resume` | **pause 只停定时 walk** |
| 会话内 background review fork | 会话里做过修复/写档后被实时吸收 | 无独立开关 → 只能靠 write_approval 拦 | 不写 `.curator_state` |
| 手动 / agent `skill_manage` | 你或 worker 显式调用 | `skills.write_approval` | 开了以后自己也变成提案 |

### 🚨 `hermes curator status` 的「last run Nd ago」不代表没在写

定时 walk 与实时吸收是**两条机制**，status 只统计前者。实测 status 报「2d ago」的同时 ledger 里 25 分钟前有写入 → **判据是 ledger 的 `ts`，不是 status**。看到 status 清白就下结论「没被动过」= 假阴性。

## 二、想止血，用 write_approval，不要用 pin / pause

### ✅ 治本开关：`skills.write_approval: true`

```bash
hermes config set skills.write_approval true     # 顶层 config 只走 CLI
```

- 机制（源码位置）：`tools/skill_manager_tool.py` 调 `wa.evaluate_gate(wa.SKILLS)` + `wa.stage_write(wa.SKILLS, ...)`；`tools/write_approval.py` 定义 `SKILLS = "skills"`，与 `MEMORY/USER` 是同一套机制（memory 段的先例已验证）。
- 效果：**任何来源**的 skill 写入降级为 pending 提案，`write_approval_commands.py` 里已有 skills 子系统的审批命令，完整子命令集以源码为准：`Use: pending, approve <id>, reject <id>, diff <id>, approval <on|off>`（`tui_gateway/methods_tools.py`）。
- **闸门开着时改 skill 只走 `skill_manage`**（它内部过闸门）；直接用 `patch`/`write_file` 写 skill 文件是绕闸门，不得做。
- 代价（必须提前告知用户）：**你自己改 skill 也要用户批准**，会多一步。

### ⛔ `pin` 挡不住内容改写

`tools/skill_manager_guards.py` 的 `_pinned_guard` docstring 原文：**"Pin only guards DELETION; patches/edits stay allowed."** 且 pin 只对 agent-created（usage 记录里有 provenance）的 skill 可用，`created_by=None` 的装上会 `rc=1`（报 only agent-created skills participate）。→ pin 是防误删的，**不是**防改写防线；把 pin 当内容防线写进方案属纸面防线。

### ⛔ `pause` 只停定时 walk

会话内的 background review fork 照写不误（见上表）。用它止血 = 没止。

## 三、审计与还原：ledger + blob

- **台账**：`~/.hermes/skills/.curator_ledger.jsonl`，每行含 `actor` / `ts` / `session_id` / `before[]` / `after[]`（每项 `sha256` + `path`）。归属某次改动先看这三字段，再排人工侧（各 profile `logs/agent.log`）。
- **内容还原**：blob 库在 **`~/.hermes/.curator_backups/blobs/`**，按 sha 取回全文（近 7 天条目实测 100% 覆盖）。据此可以对每条写入做**全文 diff**，判定「改了哪一行、是预期还是非预期」。
- **⚠️ 别查错目录**：`~/.hermes/skills/.curator_backups/` 是**另一回事**——那里只有周级整树 `skills.tar.gz` 快照（keep=5），没有 blob。查错目录会得出「无法还原」的假结论并误驳别人的取证。
- **窗口有限，别拖**：ledger 有大小上限（约 5MB），超限 trim 会连带 `gc_blobs` 删除旧 blob → 老条目内容先不可还原。审计要趁着还在窗口内做。
- **多 home 盲区**：每个 profile 与 `<PRIVATE_BACKUP_REPO>` 各有一份 ledger。先列全再谈覆盖：

```bash
find ~/.hermes -maxdepth 5 -name .curator_ledger.jsonl
```

只查主库 = 只覆盖一个 home，会得出「干净」的假结论。

- **回滚入口**：`hermes curator rollback --list` 查看条目，再按条目回滚（不删任何东西）。

## 四、验收三面（缺一面不算完成）

1. **台账增量**：窗口内 `actor=curator` 的条目逐条列出（改了什么文件）。
2. **内容 diff**：blob 取回的 before/after 全文 diff（改了什么行）。
3. **磁盘 sha 基线**：对 `~/.hermes/skills` 全树做 sha256 基线快照并入例行巡检——它回答的是另一个问题：「这次写入是预期内的还是非预期的」。没有基线时，第 1、2 面只能事后归属，不能事前报警。

## 五、汇报分寸

- 报「谁写的」必须有 ledger 字段支撑；报「改了内容」必须有 blob diff；两样都缺就标 ⚠️ 未验证，不得写成「被 curator 改过」。
- 打开 write_approval 属**生产配置变更 + 影响 agent 自身权限**，必须先给选项表并等用户点头，不要自行开闸。
- **需要用户动手时，交付一段可整块复制的命令块**：每行一条 slash 命令 + 每行一句理由（用户明确要求过这个格式）。命令语法先核源码/`--help`，不要凭印象写——用户会直接粘贴，敲不通就是白费一轮。

## 六、审批工作流：precheck → 放行 → 落盘核验

**agent 没有审批通道**：闸门只认用户在会话里敲的 slash 命令。所以交付形态是

```
/skills approve <id1>
/skills pending
/skills reject <id2>
```

每行一条 + 一行理由；不要用散文描述「你可以批准 X」——用户要的是能直接粘贴的东西。

### 放行前两道 precheck（读 `~/.hermes/pending/skills/<id>.json`，不读 summary）

1. **锚点还在不在**：逐 op 取 `old_string`，对目标文件测 `old_string in content`。锚点失效的 op 会半途失败或静默跳过；多 op 提案里**只要有一个 op 锚点失效，就整条驳回后重提**，不要「先批了再说」。
2. **两条 pending 是否撞同一锚点**：同一文件、同一 `old_string` 的两条只能批一条，否则同一段教训被插两遍。取舍：留内容更全/带版本号更新的一条，另一条把独有段落并入新提案重提。
3. **编号会不会插乱**：文档按 `## N.` 顺序编号时，两条提案各带自己的 `## 12.`——先批的那条落盘后，后一条会插出重复编号。按编号顺序串行批，或让后一条改用续号（`## 13.`）并同时更新锚点。

### 落盘核验：ledger 的 after sha ≠ 落盘证据

批完必须三查，缺一不算落地：

```bash
shasum -a 256 <被改文件>                                  # 与 ledger 该条 after[].sha256 逐位比
python3 ~/.hermes/scripts/skills_sha_baseline.py check     # 全树增量：新增/变更/删除清单
grep -c '<新增小节标题或独有句子>' <被改文件>                # 内容层命中
```

- **ledger 记了 before/after sha 也可能根本没落盘**：实测存在 entry 的 `after` sha 在磁盘上从未出现（磁盘仍等于 `before`）→ 结论只能写「记账有、写入无（未定因）」，不得写成「已写入」。判据就是**磁盘 sha 与 after 相等**。
- **基线对账会连你自己会话期的写入一起列出**（含 `.bak` 备份、`__pycache__`）：逐条归属——baseline 增量 + ledger 最近条目 + cron `last_run_at` 窗口 + 自己的操作。无法归属的按**非预期写入**上报，给出时刻与排除项（如「该时段只有一个数据类 cron 跑过」），不要吞掉。
- **拒绝类动作不产生记忆写入**：用 `MEMORY.md`/`USER.md` 的 sha 逐位未变，作为「确实没写进去」的证据，而不是只看 pending 目录空了。

## 七、批量提案与放行的机制细节（会卡住大改动的几条硬限制）

### 一个 batch 最多 20 个 op

`tools/skill_manager_batch.py:16` `_BATCH_MAX_OPS = 20`。超过就整条拒绝（`operations is capped at 20 ops`）。
所以「一次把 30 处改动塞进一个提案」不可行——按**中间态安全性**分批，而不是按 20 个一组硬切：

- 同一文件里的增删有先后依赖时，先做「加内容」再做「删内容」：先写 `references/`，再削正文。
  中途失败时状态是「多出来的文件」而不是「悬空指针」。
- 每个 batch 内部是原子的（快照 → 逐 op 应用 → 任一失败全量回滚）；**跨 batch 不原子**，
  前一批准过了、后一批失败，就会停在中间态。所以每批的验收要独立可判，不要「最后一起看」。

### approve 失败 ≠ 没批过

`write_approval_commands.py::_approve` 只在**成功**时 `discard_pending`；失败时把原因塞进
`Failed:` 行并**保留** pending 文件。所以队列里还有那条提案，可能是：

| 现象 | 真实状态 | 判别方法 |
|---|---|---|
| pending 文件在，目标文件没变，ledger 无新条目 | ① 从没批过 ② 批了但应用失败 | 回放该 op：锚点是否还唯一匹配、`current + delta` 是否越过体量上限 |

这条与「ledger after sha ≠ 落盘证据」是同一类陷阱：**没有落盘证据时，不要把「没落盘」直接归因成「没人批」**。

### `approve all` 会把你没打算碰的提案一起放行

background review 会在会话过程中不断生成 `origin=background_review` 的提案，它们的 `summary`
看起来都跟当前话题相关，但常常**互相冲突**（改同一段 `old_string`、写同一个 `references/` 文件）。
`/skills approve all` 全部应用，后应用的覆盖先应用的。**一律按 id 逐条批**，并在批之前先跑
第六节那两道 precheck（锚点还在不在、两条是否撞同一锚点）。

### 需要自己造一条大提案时（payload 大到没法经过一次工具调用）

可以直接落 pending 记录，schema 与闸门自己写的一致（`tools/write_approval.py::stage_write`）：

```json
{"id":"<8位hex>","subsystem":"skills","action":"batch","summary":"…",
 "origin":"foreground","created_at":<epoch float>,
 "payload":{"action":"batch","operations":[{"action":"patch","name":"<skill>","old_string":"…","new_string":"…"}]}}
```

落盘到 `~/.hermes/pending/skills/<id>.json`，文件名主干必须等于 `id`（`get_pending` 按 id 找文件）。
两条硬约束：

1. **用 3.10+ 的解释器**跑 `tools.write_approval`——它用了 `X | Y` 联合类型，系统 python3.9 会
   直接 `ImportError`（`unsupported operand type(s) for |`）。本机可用
   `~/.hermes/hermes-agent/.venv/bin/python`（3.14）。
2. **交付前先跑真实形状校验**，别让用户在审批时才撞墙：
   ```python
   from tools.skill_manager_batch import _validate_batch_ops
   from tools.skill_manager_tool import _op_shape_error
   _validate_batch_ops(ops, None, tool_error)      # → (names, None) 才算过
   ```
   并且**先自己回放一遍 ops**（本 skill 无「预演」概念，做法见
   `hermes-agent-skill-authoring` skill 的 near-limit surgery 流程第 5 步；该 skill 属 `agent-skill-toolkit` 仓，未随本仓分发）。

> 这条通道只是「把提案交给闸门」，不是绕过闸门：批准后仍走 `apply_skill_pending` → `skill_manage`，
> 真实校验与原子回滚照跑。但它绕过了 `stage_write` 的摘要/来源标记，所以 `summary` 必须自己写准，
> 并在交付时告诉用户这条是你手工造的。

### `file_path: "SKILL.md"` 是合法值

`_validate_file_path` 允许 `parts[-1] == "SKILL.md"` 且层级为 1–2，所以 patch op 可以显式带
`file_path: "SKILL.md"`。副作用：`_patch_skill` 里 `if not file_path:` 才跑 frontmatter 校验，
带了这个字段就**跳过**结构校验。想要那层校验就省略 `file_path`（正文 patch 的默认语义）。
