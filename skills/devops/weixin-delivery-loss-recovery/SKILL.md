---
name: weixin-delivery-loss-recovery
description: "Use when 用户说没收到消息/要手动问进度。查投递台账并补发丢失内容。"
version: 1.3.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [weixin, gateway, delivery, state-db, recovery]
    category: devops
    related_skills: [hermes-cron-pipelines, hermes-session-store-recovery]
---

# 微信投递丢失：诊断与补发

## When to Use

- 用户说「没收到消息」「只收到半句」「我都要手动问进度」；
- 怀疑某轮最终回复未送达（尤其该轮工具轮次多、耗时超过 5 分钟）；
- 排查 cron 推送静默丢失（weixin 渠道）。

## 症状

用户反馈「只收到半句，后面没消息了」「已经很多次，我都要手动问进度」。典型形态：**一轮对话里，中途的插话（interstitial，带 tool_calls 的 assistant 文本）送达了，而该轮的最终报告（`finish_reason='stop'`）没送达** → 用户以为任务还卡着，实际早已干完。

## ⚠️ 第一现场必查：iLink 主动推送条数上限（2026-11-09 实测）

**用户说「推了大概 9 条，后面就推不到了」→ 极可能就是这个，不是丢包、不是投递台账问题。**

腾讯 iLink 协议对**每条用户入站消息**只允许约 **10 条**主动推送；超限返回
`ret=-2` + `errmsg=prepare failed`。**用户再发一条任意消息即重置该额度**——所以现象是
「补一句就恢复」，很容易被误判成偶发网络抖动。

⚠️ **官方 Hermes 文档（`docs/user-guide/messaging/weixin`）未披露此限制**——只写了单条 4000 字符、
分片、prepare failed 排障。别指望在官方文档里查到。

| 项 | 实测值（2026-11-09） |
|---|---|
| 症状日志 | `[Weixin] send failed to=…: iLink sendmessage session not ready: ret=-2 errcode=None errmsg=prepare failed — the user must send the bot a message first (or re-pair)` |
| 上游佐证 | 腾讯 `openclaw-weixin` issue #81 / #202；Hermes upstream issue #46529（未修）、PR #94175「stop live replies from silently exhausting iLink contexts」（**closed 未合并**） |
| 本机放大器 | ① 微信**不支持消息编辑** → 每次插话/进度/心跳都是**独立一条**气泡；② 插件注册 `display_tier="low"`，但**全局 `display.interim_assistant_messages: true` 会盖掉 tier**（解析优先级 `display.platforms.<plat>.<key>` → `display.<key>` → tier → 全局默认） |
| 已落地修复 | `display.platforms.weixin.interim_assistant_messages: false` + `display.platforms.weixin.long_running_notifications: false`（写在 `config.yaml` 的 `display.platforms.weixin` 下，**升级不丢**；配置缓存按文件签名失效，**下一回合即生效、无需重启网关**） |

**已生效后的气泡账**（微信不支持编辑 → 每条都占额度）：插话 0 + 心跳 0 + 工具进度 0（`run_turn_progress` 对不能编辑的平台**直接跳过**）+ 最终报告 1～2 条（本地 `_split_text_for_weixin_delivery` 阈值 2000/1800）。**回合内最多 2 条**，远离 10 条墙。

⚠️ **别把「用户补一句就恢复」当成交付成功的证据**——它只说明额度重置了，不说明先前那条报告送到了。

## 第一步：查台账（不要靠日志 tail 猜）

`state.db` 的 `delivery_obligations` 表就是投递台账，**丢失内容的全文就存在这里**，可直接取回补发：

```sql
-- 未送达的行（含全文）
SELECT obligation_id, state, attempts, created_at, updated_at,
       substr(coalesce(last_error,''),1,120), length(content)
FROM delivery_obligations
WHERE state != 'delivered' ORDER BY created_at DESC;

-- 取回某条的完整原文
SELECT content FROM delivery_obligations WHERE obligation_id='<id>';
```

字段：`state` ∈ `pending / attempting / delivered / failed / abandoned`；`attempts` 为已花掉的尝试次数。

## 第二步：补发

- **首选**：把 `content` 原文在下一条回复里重新贴给用户（会话此时活跃，能出得去）。
- 若该条已被后续工作取代，则给**合并版最新进度**而非机械重放（用户要的是进度，不是旧文）。

## 根因：iLink 会话会过期，而重试预算只有 3 次

机制（读源码 `hermes-agent/gateway/delivery_ledger.py` 得到，非推测）：

| 机制 | 细节 |
|---|---|
| `MAX_ATTEMPTS = 3` | 退避重试，但 `retry_not_before()` 在 `attempts >= MAX_ATTEMPTS - 1` 时返回 `None` —— **最后一次额度被刻意留给「网关重启后的 boot sweep」**（注释原文：`leaving one attempt keeps it recoverable by the boot sweep after a restart, which is a real recovery signal`） |
| 实测后果 | 一条回复失败重试 2 次（约 3 分钟内）后落 `failed`，**进程内再不会自动重投**；只剩 `hermes gateway restart` 能花掉最后一次额度重投 |
| 微信侧错误 | `iLink sendmessage session not ready: ret=-2 … the user must send the bot a message first (or re-pair)` |
| 触发条件（相关性证据，非实测 TTL） | 失败样本的最终消息均落在**用户最后一条消息之后约 7~9 分钟**；同轮内早于该窗口的插话与短回复均 `delivered`；cron 在不活跃时段（07:05、18:35）同样失败 |

**推论（本 skill 的核心用法）**：**长回合（工具轮次多、耗时超过约 5~8 分钟）的最终报告处于高风险区**——它生成时用户早已静默，iLink 会话已过期。带 tool_calls 的短插话发得早，所以能到；**最终报告越长越晚，越容易整条丢**。

## 每轮开头的标准动作（低成本，必须做）

1. 查 `delivery_obligations` 是否有 `state != 'delivered'`（尤其 `failed`）的行；
2. 有 → 把全文取回，在本轮回复里补发（或给合并版最新进度）；
3. 顺手确认本次会话最近一条 assistant 消息是否 `stop` 且已送达；
4. **crоn 层也要扫**（聊天回复的台账看不到 cron 推送）：

```bash
sqlite3 ~/.hermes/cron/executions.db "
SELECT job_id, substr(started_at,1,16), delivery_outcome FROM executions
WHERE delivery_outcome='failed' AND started_at >= '<上次会话时间>' ORDER BY started_at DESC;"
```

一句话报「这期间错过 N 条：任务名×次数，要看哪条就展开」——不要逐条粘全文。

此动作已实际救回过丢失的报告（用户催「汇报进度」时，内容原封不动躺在台账里）。

### 会话保活属于用户使用习惯，不做通道改造（已定策）

用户可能长期不给 bot 发消息（忙、用桌面端）。这**不是待修故障**，不要反复提议“请每天发条消息保活”或改通道架构。正确的处置是降低“没送达”的伤害面：

| 事实 | 含义 |
|---|---|
| 投递失败 ≠ 数据丢失 | cron 任务的产物在 `~/.hermes/cron/output/<job_id>/`（no_agent 每日一份 md）。推送没到只丢「送达」这一环 |
| 但 `remove` 会删该目录 | 删 job 会连带删 `output/<job_id>/`（`executions.db` 行保留）→ 想留档先 `cp -a` |
| 默认 push 继续保留 | 会话活着时自然送达，不必改 `deliver` |
| 断言前先验证 | 不能说「推送失败=数据没采到」；去产出表 `max(event_date)` 和 `output/` 找证据再说 |

## 降低复发（我方纪律）

- **长回合要把结论提前说**：关键结论用插话（interstitial）先报一次，别把全部内容压到最后一条 —— 插话送达率高得多。
- **最终报告控制在短篇**，细节落盘到文件并把路径给它；丢了也可由用户一句话取回。
- **不要用「分很多条长消息」硬碰**：会话过期与消息长度无关，实测 1532~2439 字符均可正常送达，失败的两条是 1634/2439 字符 —— **长度不是原因，时机才是**。

## 恢复窗口：≤ 24 小时（2026-10-10 实测修正，推翻本 skill 初版的推断）

⚠️ **初版断言「重启网关即可自动重投 failed 行」不完整**。实测：`failed` 行（10-09 19:08 创建）在**26.5 小时后**（10-10 21:37）重启网关，**没有被重投，而是直接变成 `abandoned`**。

精确机制（源码 `gateway/delivery_ledger.py`，常量已实测）：

```python
MAX_ATTEMPTS = 3
STALE_AFTER_SECONDS = 24 * 60 * 60    # 24 小时
_RETENTION_SECONDS = 7 * 24 * 60 * 60  # 7 天后清行
_MAX_ROWS = 500

# boot sweep 认领循环：
if _owner_alive(owner_pid, owner_started_at):
    continue                                        # 活跃网关仍拥有此行，不动
if attempts >= MAX_ATTEMPTS or (now - created_at) > STALE_AFTER_SECONDS:
    # → state='abandoned'，**不重投**
    continue
# 否则：花掉保留的最后一次额度重投
```

| 结论 | 内容 |
|---|---|
| ✅ 有效恢复 | **重启发生在失败后 24 小时内** **且 `attempts < MAX_ATTEMPTS`** → boot sweep 花掉一次额度重投，内容会带前缀 `♻️ Recovered reply — the gateway restarted during delivery, so this may be a duplicate:`（常量 `RECOVERED_MARKER`） |
| ❌ 无效恢复 | **超 24 小时** **或额度已用尽** → 直接标 `abandoned`，**永不重投**（内容只能靠人工从 `content` 列取回补发） |
| 行存活期 | `abandoned` 保留至 7 天（`_RETENTION_SECONDS`）后 prune，上限 500 行 |

**⚠️ 24 小时只是必要条件之一 —— 每次认领都在花那 3 次额度。** boot sweep 每认领一次就 `attempts += 1`，而总预算只有 `MAX_ATTEMPTS = 3`。实测：一条 `session not ready` 行在**同一天内经历多次重启后** `attempts` 达 3，在紧随其后的那次重启中被判 `abandoned` —— 此时距它创建仅约 **7.6 小时**，**远在 24h 窗口内**。

> **✅ 2026-10-11 已修（本地补丁 D5-A，`gateway/delivery_ledger.py`，boot 路径 `sweep_recoverable`）**：认领时的扣分改为
> `budget_spend = 0 if (is_reconnect_only(last_error) or is_session_dead(last_error)) else 1`
>
> - **会话死类**（`session not ready` / `session timeout`）：重启**不再扣预算**（重启本来也救不了它——只有用户新消息能复活会话，预算必须留给入站重投）
> - **重连类**（`send_path_degraded`）：同样不扣
> - **其他真实失败**（内容/权限等）：**仍然扣 1 次**（行为未变）
> - `MAX_ATTEMPTS` 与 `STALE_AFTER_SECONDS(24h)` 两个 abandon 判据保留 → 不会无限堆积
>
> 修法依据（实测）：22 条 `abandoned` 全是 `session not ready` 且**结伴阵亡**（18 条同在 `10-04 19:00:07`、2 条同在 `10-10 21:37:32`、1 条在 `10-11 15:19:23` = 当天一次重启）→ 证明是 **boot 批量事件**在烧预算，而非按投递计划重试。修前 reconnect 路径 `sweep_failed_for_runtime` 本来就正确（用 `retry_not_before` 过滤、对 `session not ready` 返回 `None` 而跳过）；**只有 boot 路径漏了这一步**。
>
> **验证方法（可复用，比读代码硬）**：插 1 条带 `last_error` 的测试行（owner = 当前 gateway 进程戳）→ 重启一次 → 看 `attempts` 是否变化。会话死类应**保持 0**（旧代码必然为 1）；验后删测试行并与表级备份逐行比对。实测：boot 确实认领（`updated` 变化 + 投递日志）而 `attempts` 保持 0 ✅
>
> 因此下面的「不要反复重启」纪律，**现仅适用于非会话死类失败**。

→ **行动规则（会话死类失败已不适用）**：非会话死类失败不要为了「试试能不能补投」反复重启网关，每次重启都花掉三次里的一次。要恢复就一次到位，或走入站重投 / 人工补发。下手前先看还剩几次：
```sql
SELECT obligation_id, attempts, state, created_at FROM delivery_obligations WHERE state='failed';
```
`attempts >= 2` 的行不要再指望重启；`attempts` 已满只会把行推向 `abandoned`，届时就只剩人工补发一条路。

- **随文标记**：入站重投用 `REVIVED_MARKER`：「♻️ Recovered reply — delivery was retried because your new message arrived, so this may be a duplicate:」—— 与 boot / 重连路径的措辞**不同**，用户看到这句即知是「因为他自己发消息而补投的」。

**行动建议**：发现 `failed` 行且**希望自动重投** → 应在 24 小时内重启；**超窗则不要为了恢复去重启**（重启也白搭），直接人工补发内容。

## 另一条恢复路径：入站触发重投（inbound sweep，无需重启）

🚨 **2026-11-09 实测：这条恢复路径在本机【已整体缺失】，两半都没有。** 不要按下面的描述去「确认它存在」后直接使用——先跑判据。

**丢失的真实根因（不是 autostash）**：上游 commit `e36a291671`（2026-10-16 `refactor(weixin): move adapter into bundled platform plugin`）把适配器从 `gateway/platforms/weixin.py` 搬到了 `plugins/platforms/weixin/adapter.py`。本机 D5 补丁打在**旧路径**上，上游搬家后旧文件消失 → 补丁被一起带走。**这是「上游搬文件」类丢失，与升级 autostash 是两种不同故障**，排查时别混为一谈。

**两半的现状（2026-11-09 实测 sha 与命中数）**：

| 半边 | 位置 | 实测 | 恢复方式 |
|---|---|---|---|
| ledger 半 | `gateway/delivery_ledger.py` | `sweep_failed_on_inbound` 命中 **0**；sha `f36088a84cdbb2ab…` | ✅ **可机械重放**：`git apply -p1 ~/.hermes/tasks/backups/_d5_ledger_only.patch.3a-20261025_200511`（2026-11-09 实测 `git apply --check` rc=0） |
| adapter 半 | `plugins/platforms/weixin/adapter.py` | `_sweep_failed_on_inbound` 命中 **0**；sha `7393c7ef0d979dfd…` | ⚠️ **不能机械重放**：旧补丁文件的路径已失效，需按新适配器结构**人工移植**（参考备份 `~/.hermes/tasks/backups/d5_inbound_retry_updated_20261011.patch` 与已归档卡 `t_aae0e2f1` 的原实现规格） |

**判据（两个位置一起搜，命中数都为 0 才是真不在）**：

```bash
# ⚠️ 不要写死适配器路径：上游搬过家（旧 gateway/platforms/weixin.py → 新 plugins/platforms/weixin/adapter.py）。
# 写死路径的后果：文件不存在 → grep 报错或计数 0 → 被误读成「补丁不在」，判据直接反了。
# 三个位置一起搜，无输出才是真不在：
grep -rl '_sweep_failed_on_inbound\|sweep_failed_on_inbound' \
     ~/.hermes/hermes-agent/plugins/platforms/weixin \
     ~/.hermes/hermes-agent/gateway 2>/dev/null
```

**恢复/适配/验收见 skill `hermes-upgrade-local-patches`**（含「上游搬文件」类丢失的处置：按新路径人工移植 + 把新文件登记进 `restore_local_patches.sh` 的特征串判定）。缺失时的行为：`sweep_failed_on_inbound(platform, now, *, profile)` 把「用户新消息到达」当作会话已活的直接证据，**豁免 `retry_not_before` 退避**立即重投。它不依赖 24h 窗口，是长回合丢失的主恢复路径。

| 机制 | 细节（读源码 + 实测） |
|---|---|
| 触发点 | 只挂在**微信入站长轮询**的 adapter 里（`_sweep_failed_on_inbound`；地址用上面那条 grep 现场定位，别记旧路径 `gateway/platforms/weixin.py` —— 上游已改名为 `plugins/platforms/weixin/adapter.py`）。**桌面端 / web 入站不会触发** —— 想验证端到端必须在微信里发消息 |
| 认领判据（严格） | `state='failed'` ∧ `platform` 匹配 ∧ `adapter_profile` 匹配 ∧ **`owner_pid` == 本进程 pid ∧ `owner_started_at` == 本进程启动戳** ∧ `attempts < MAX_ATTEMPTS` ∧ `now - created_at <= 24h`；owner 戳读不出 → fail closed 返回空 |
| 关键含义 | **只认领「当前网关进程自己写下的」失败行**。进程重启后那些行归 boot sweep 管，入站 sweep 不碰 —— 所以重启后别指望入站重投救回旧行；反过来，同一进程内的长回合丢失（本 skill 的主场景）正是它的目标 |
| 启动通知失败不落台账 | 网关启动时 home-channel 通知失败（`errcode=-14 session …`）**不会**在 `delivery_obligations` 留行 —— 不要拿它当测试样本 |

**端到端验证配方（改完代码 + 重启网关后）**：

1. **取当前网关进程的 owner 戳 —— 不要自己算**：`_start_time(pid)` = macOS 上 `int(round(psutil.create_time()*100))`（厘秒），而 psutil 只存在于网关解释器，其它解释器一律 `ModuleNotFoundError`。直接读 `~/.hermes/gateway_state.json`：`pid` + `start_time`，并用 `platforms.weixin.writer_pid` / `writer_start_time` 交叉确认（两者必须逐位相同）。用返回值反算时间与 `ps -o lstart= -p <pid>` 对齐，可当场证伪戳值。
2. **注入一条合格失败行**到 `state.db` 的 `delivery_obligations`：`state='failed'`、`attempts=1`、`platform`/`adapter_profile` 照抄一条已 delivered 行、`owner_pid`/`owner_started_at` = 步骤 1 的两个值、`content` 写明是测试。⚠️ `owner_pid` 留 NULL → **永远不被认领**（按设计属上一个进程的遗留行，归 boot sweep）。
   - ⚠️⚠️ **列的类型必须照抄真实行，不能想当然**：`created_at` / `updated_at` 是 **epoch 浮点（`real`）**，写成 `'2026-10-11 01:01:41'` 这类**字符串**会让 sweep 里的 `now - created_at` 抛 `TypeError` → 行不动、日志全静默。注入后先跑 `SELECT typeof(created_at), typeof(updated_at) FROM delivery_obligations WHERE obligation_id=…`，两个都必须是 `real`；`owner_started_at` 用整数厘秒戳。
   - **通用规则**：给任何生产表注入合成行之前，先 `SELECT *` 一条**真实的同类行**，逐列比对其类型与量纲（时间戳单位、枚举取值、owner 戳格式），再照抄。本 skill 的字段名都对、类型错一格，就会以「静默不触发」的形态失败。
3. **让用户在微信里**发任意一条消息（桌面端无效）。
4. **核对**：该行由 `failed → delivered`，用户会额外收到注入内容。
   - **成功特征（两条日志行，缺一不可）**：`gateway.log` 里出现 `Redelivered recovered final response to weixin:… (obligation <id>…)` 与 `[Weixin] inbound-revival redelivered N/M failed replies`。有这两行即可判定入站 sweep 生效。
   - 没变 → 按上表逐条比对，最常见四种：发错渠道（桌面端）/ owner 戳不匹配 / `attempts` 或 `created_at` 越界 / **`created_at` 是字符串（类型错）**。
   - **看不到任何痕迹时不要猜**：该包装函数把异常吞在 **DEBUG** 级（`logger.debug("[%s] inbound delivery-ledger sweep failed")`），而默认 `logging.level=INFO` → **盘上不会留下任何失败痕迹**。此时把日志级别临时提到 DEBUG 再复现一次，让真实异常现形。
5. **收尾必须清理合成行**（否则是长期骚扰）：把该行导出留证（CSV + md5）后**删除**。留着它 → 它仍是合格样本，**用户之后每发一条微信都会被重新补投一次**，直到 `attempts` 用满（每次认领 +1）。
   - **零残留要跟表级备份逐行比对，不能只看 `failed=0`**：注入前先把整表导出（`SELECT *` 全表 → JSON，别复制 GB 级主库），收尾后按主键逐行比 `备份 vs 现网`。逐行比对还能抓到窗口内网关自身的其它写入；若确有差异，**先判断是不是网关在窗口内的正常迁移**（例如一行被判 `abandoned`），再下结论 —— 别把并发写入误判成自己的残留。

⚠️ **别用「自己的清理/还原脚本」覆盖你正在验证的状态**：验证事件驱动的状态迁移时，先读状态、再动手；若台账显示的状态与日志证据矛盾（例：日志说已补投、行却是 `failed`），先查**是谁最后写的**——多半是自己前一步的还原脚本在事件之后又 UPDATE 了一次，而不是功能失败。把「行状态」与「日志证据」分开陈述，不要用被自己覆盖过的行状态去否定日志。

## 补偿动作：重启网关（需用户执行，且我在网关内做不了）

⚠️ **agent 无法自行重启网关**：`terminal` 工具会硬拦截，原文：

> **Blocked:** cannot restart or stop the gateway from inside the gateway process. The gateway would kill this script before it could complete (SIGTERM propagates to child processes). Run the lifecycle command from a shell outside the gateway.

实测进程树佐证拦截合理：当前 agent 轮次就跑在网关进程（如 PID 86341）的子进程里（`pgrep -P <gateway_pid>`），重启会连坐。**正确做法：让用户在 Terminal.app（或桌面端）里跑 `hermes gateway restart`**。

**重启后验收（两项都要查，别只看状态行）**：
```bash
hermes gateway status                                   # ① 确认 PID 已变
sqlite3 ~/.hermes/state.db "SELECT state, COUNT(*) FROM delivery_obligations GROUP BY state;"
# ② 看 failed 行是 ->delivered（重投成功）还是 ->abandoned（超窗或额度耗尽）
```
实测样本（2026-10-10 21:37 重启）：PID `86322/86341 → 51222/51223/51228/51238`；台账 `failed: 2 → 0`、`abandoned: 19 → 21`（两条旧 failed 超 24h 被归档）。另：重启时「home-channel 启动通知」也会失败（`session not ready` / `errcode=-14 session timeout`）——用户未先发消息时属预期，不要当新故障。

## `hermes send` 主动推送不在台账里 —— 失败必须自己兜

`hermes send -t "weixin:<chat_id>" …` 是 CLI 直发，**失败不入 `delivery_obligations`**（实测：会话死时错误只出现在 stdout/JSON 返回里，台账零新增行）→ **不会自动重投**，boot sweep 与入站 sweep 都救不了它。推审批请求/提醒时按这四步走：

1. **先判是不是「会话死」**：报 `iLink sendmessage session not ready: ret=-2 … the user must send the bot a message first` → 不是配置错、不是密钥问题，是会话过期；重试一次通常仍失败（实测两次同错，故不值得反复重试）。
2. **恢复条件在用户侧**：让用户**从微信**给 bot 发任意一条消息。⚠️ 用户最后一条消息是**桌面端**发的**不会**刷新微信群会话（桌面/网页入站不经过微信长轮询）——「他刚回我话」≠「微信会话活着」。
3. **兜底动作（必做）**：把要推的正文**同时落盘**（例 `~/.hermes/tasks/<日期>_待批<主题>.md`），文件里写上一条可整块复制的补发命令 `hermes send -t "weixin:<chat_id>" -f <该文件>`，并在本轮回复里说明「微信通道报 session not ready，恢复后一条命令补发」。**绝不要把要审批的内容只留在那次失败的 send 里**。
4. **会话未恢复又不能不发**：改走**当前会话渠道**（桌面端）呈现全文——审批类内容宁可换渠道，不要压着不发；若内容属于「需用户裁决」类，在回复里明确写出待批命令块。

## 本表也是撤痕时的漏网层

`delivery_obligations.content` 存的是**投递正文全文**，行存活到 7 天（`_RETENTION_SECONDS`）。因此：

- 清理某个主题的痕迹时，本表与 transcript / 记忆库同样要清 —— 否则「已清除」的正文仍在本表里。
- 未送达的行有**被重投的可能**：一条 `failed` 行在 24h 内遇到入站 sweep 或 boot sweep 会被重发给用户。等价于「刚清掉的内容又冒出来」。

清点与改写配方见 `hermes-session-store-recovery` 的 `hermes-session-store-recovery` 的 `references/transcript-scrub.md`；跨层撤痕流程见 `hermes-memory-maintenance` 的 `hermes-memory-maintenance` 的 `references/topic-scrub-procedure.md`。

## 判断「通道现在能不能发」——必须当场实测，禁用历史失败字段下结论

`jobs.json` 里的 `last_delivery_error` / `failure_streak`、日报里写的「iLink 断链第 N 日」，**都是历史快照，不能证明通道此刻不可用**。实测反例：同一时刻某 job 记 `iLink sendmessage session not ready: ret=-2` 且 `failure_streak=3`，而 `hermes send -t weixin "…"` 立即返回 `Sent to weixin home channel (chat_id: …@im.wechat)`，`hermes cron run <id>` 后日志出现 `Job '<id>': delivered to weixin:…`。照历史字段回答「发不了」＝假拒绝。

三步实测（30 秒）：

```bash
# ① 配置位：enabled 必须 true（env 凭据不能覆盖显式 disable）
python3 -c "import yaml,os;print(yaml.safe_load(open(os.path.expanduser('~/.hermes/config.yaml'))).get('platforms',{}).get('weixin'))"
# ② 真发一条（不带 chat_id 走 home channel，省得猜）
hermes send -t weixin "✅ 通道连通性测试"
# ③ 回读证据（不要只看 ② 的 stdout）
grep "delivered to weixin" ~/.hermes/logs/agent.log | tail -3
```

- ②「没报错」不算送达，必须有 ③ 的 `delivered to weixin` 日志行（或台账行）才算。
- ⚠️ 同一份日志里可能同时出现 `Platform 'weixin' is explicitly disabled by platforms.weixin.enabled: false` 的 WARNING——先分辨它来自哪个 profile / 哪次重启；只要 ②③ 都成功，以实测为准，不要据此判定通道关闭。
- 要看终态证据再查台账：`sqlite3 ~/.hermes/state.db "SELECT state,COUNT(*) FROM delivery_obligations GROUP BY state;"`（该表**没有 `id` 列**，主键是 `obligation_id`，写错列名会直接 SQL 报错）。

## 关键：区分「对话回复」与「cron 主动推送」两条通道（2026-11-25 实测）

**两者走不同路径，可靠性不同**：

| 通道 | 路径 | 日志 | 失败原因 |
|:--|:--|:--|:--|
| **对话回复**（我回你消息） | `gateway.platforms.base` | `[Weixin] Sending response (N chars)` | 基本不失败 |
| **cron 主动推送** | iLink `sendmessage` API | `cron.scheduler: delivered to weixin:...` | **依赖会话票据 `context_token`** |

⇒ **“我刚给你发过消息” ⇏ “cron 能推给你”**。cron 推送要用**用户发消息时刷新的票据**。

### 症状与判据

```
cron.scheduler: Job 'X': delivery error: Weixin send failed:
  iLink sendmessage session not ready: ret=-2 errcode=None errmsg=prepare failed
  — the user must send the bot a message first (or re-pair)
```

**权威判据在 job 字段**（不是 `last_status`）：

| 字段 | 含义 |
|:--|:--|
| `last_delivery_reached_none = True` | **明确未送达**（可安全重放） |
| `last_delivery_unverified` | 送达状态不确定（**不要重放**，会重复） |
| `last_delivery_error` | 错误文本 |

### ⚠️ Hermes 自带的补投队列在这种情况下**不会生效**

`cron/scheduler_delivery.py` 里：

```python
if t.standalone_in_flight:
    logger.warning("NOT queueing %s for post-reconnect redelivery — "
                   "the standalone send may have delivered the payload; a replay could duplicate it")
```

⇒ **“不确定”时不入队**（防重复是对的）⇒ 但“明确未送达（reached_none）”也因同一分支被跳过
⇒ **失败的事件会静默丢失**，除非业务侧自己兜底。

### 业务侧兜底做法（实测可用，2026-11-25 已落地）

1. 推送脚本在**输出事件**时，同时把内容落盘到 `pending.json`（原子写）。
2. 下次运行时先读 cron job 的 `last_delivery_reached_none`：
   - `True` ⇒ 上次明确未送达 ⇒ **补投** `pending.json` 的内容
   - 非 True ⇒ 送达或未知 ⇒ 清空 pending
3. 投递成功（`reached_none` 不为 True）后再清 pending。

⚠️ 判据必须用 `last_delivery_reached_none`，**不要用 `last_status`**（失败时它可能是 `delivery_failed`）。

### 恢复动作

**用户从微信发一条消息给机器人** → 票据立即刷新 → cron 推送恢复。
（本机 2026-11-08、2026-11-25 各发生一次；两次都是长轮询正常但主动推送失败。）

## 反面纪律

- **不要把「日志没报错」当『送达』**：`agent.log` 里 19:08 那次发送在 grep 窗口内没有新错误行，真实状态只在 `delivery_obligations` 里。
- **不要凭记忆重写丢失内容**：台账里有原文，直接取，避免二次失真。
- 用户说「没收到」时**先信用户**，不要用「我发了」反驳——立即查台账。
