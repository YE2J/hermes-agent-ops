---
name: hermes-config-management
license: MIT
title: "Hermes 配置与人格管理（SOUL.md / config.yaml / personalities）"
description: "Use when 用户要求改人格/性格/角色或修改 Hermes 自身配置。"
tags: [hermes, config, persona, personality, soul]
---

# Hermes 配置与人格管理

用户常要求「改人格」「查看你的角色设置」「切换性格」——这些操作落在两个文件：`~/.hermes/SOUL.md`（persona 灵魂文件）和 `~/.hermes/config.yaml`（配置，含 personality 池）。两者修改方式**完全不同**。

## 文件访问权限速查

| 文件 | 可写方式 | 说明 |
|:-----|:---------|:-----|
| `~/.hermes/SOUL.md` | `write_file` 直接覆盖 ✅ | persona 文件，**不受保护**；但头部可能有历史 UTF-16 编码乱码残留，`read_file` 可能报 Binary |
| `~/.hermes/config.yaml`（**顶层**） | **仅 `hermes config` CLI** ⛔ | `patch`/`write_file` 被拒：`Refusing to write to Hermes config file... use 'hermes config' instead` |
| `~/.hermes/profiles/<name>/config.yaml`（**profile 级**） | `patch` 直接改 ✅，被 security-sensitive 守卫拒绝时退回 `hermes -p <name> config set` | 不在顶层保护范围内；改前备份、改后 `hermes -p <name> config get <key>` 验证。只用文本级 patch，`yaml.dump` 回写会重排/破坏整份文件 |

## SOUL.md（persona 文件）

- 定义 agent 的人格、语气、强制工作流程。内容直接进系统提示。
- 读取注意：若 `read_file` 报 Binary（历史乱码），用 `iconv -f UTF-16 -t UTF-8` 或 `cat` 兜底；重写 `write_file` 会顺带清掉乱码。
- **改前必备份**：`cp ~/.hermes/SOUL.md ~/.hermes/SOUL.md.bak.$(date +%Y%m%d_%H%M%S)`
- 生效时机：**下一个新会话**，当前会话仍沿用旧上下文（要告知用户）。
- **profile 专属 SOUL.md**：每个 profile（orchestrator/worker-*）有自己的 `~/.hermes/profiles/<name>/SOUL.md`，修改方式相同（备份+write_file 覆盖+告知生效时机）。orchestrator SOUL 是 Kanban 调度官人格（见 kanban-worker-fleet skill）。
- **PM 四步人格模式（2026-08 用户确认）**：用户要求人格/工作流时，默认采用 PM 模式——①需求确认（用户非科班，需求模糊→提问指导完善；不合理→列理由由用户确认；明确后发完整确认）②方案设计（盘点现状+MOA讨论+用户确认前不写代码）③任务实现 ④测试验证（MOA测试后再汇报）。全任务统一执行、禁止跳步；简单任务豁免已取消（资源节约≠流程豁免）。已固化进主 SOUL.md 与 orchestrator SOUL。

## config.yaml personality 管理（核心陷阱）

结构：人格池在 `agent.personalities.<name>`（如 `agent.personalities.technical`），**激活开关**在 `display.personality`（取值 = 池里某个 name）。

```bash
# 1. 激活人格（正确，顶层键直接生效）
hermes config set display.personality pm

# 2. 把人格定义加进池子 —— 必须用完整嵌套路径！
hermes config set 'agent.personalities.pm' "You are a seasoned project manager..."
```

### 🚨 嵌套键陷阱（本会话踩过）

`hermes config set 'personalities.pm' ...`（漏了 `agent.` 前缀）会**静默创建顶层 `personalities:` 键**，而不是写入 `agent.personalities`。命令显示 `✓ Set` 但 YAML 里出现了两个 personalities 段，`display.personality: pm` 读不到池里的定义。

- 正确路径：`agent.personalities.<name>`
- 若已写错：`hermes config unset 'personalities.pm'` 清理顶层键
- `hermes config set` 对未识别键会警告 `not a recognized config key — saved anyway`。**这个警告有两种成因，不能一律当错键处理**：① 键路径写错（如上面漏 `agent.` 前缀）② 键真实存在、只是**不在 CLI 的已知键 schema 白名单里**（agent 代码直接读它，如 `skills.creation_nudge_interval`）。判据是**消费方的读路径**——先查这个键到底被谁读、用什么 key 路径读，再照着读一次拿到实际值；确认消费方读到新值之前，不要为了消警告把它改回去或改错路径
- 验证「改完到底生效没有」不要只看 CLI 回显。用**消费方自己的读取方式**复现一遍（同一个 python YAML 解析 + 同一个 key 路径），拿到值再下结论；CLI 回显 `✓ Set` 只说明写进去了，不说明读得到

### 🚨 数组/列表元素无法按索引写（会生成 `b[0]` 脏键）

`hermes config set a.b[0].c value` **不会**改数组元素，而是创建一个名为 `b[0]` 的**字面量键**，数组本身毫发无损：

```bash
hermes config set moa.presets.default.reference_models[0].model glm-5.3   # ✗ 只多了脏键
hermes config get 'moa.presets.default.reference_models'                  # 数组没变
```

- 正确做法：**整体替换**该列表，值传 JSON（顶层与 profile 级同法）：
  `hermes config set moa.presets.default.reference_models '[{"provider":"zai","model":"glm-5.3","reasoning_effort":"high"}]'`
- 清理脏键：`hermes config unset 'moa.presets.default.reference_models[0]'`（**引号必需**，否则 shell 展开方括号）
- 改完三层验证：`hermes config get` 读回该列表 → `hermes config check` 无异常 → `grep -c '\[0\]' ~/.hermes/config.yaml` 确认无残留字面键

### 验证流程

```bash
hermes config get display.personality      # 确认激活值
hermes config get 'agent.personalities.pm' # 确认池里有定义
python3 -c "import yaml; yaml.safe_load(open('~/.hermes/config.yaml')); print('OK')"  # 语法校验
grep -n '^agent:\|^personalities:\|^  personalities:' ~/.hermes/config.yaml  # 确认只有一个 personalities 段且归属正确
```

### 🚨 hermes update 会重置 display.personality（实测踩过）

`hermes update` 自动跑的 config 格式迁移（desktop.log 可见 `Updating config format (v33 → v34)`）会**把 `display.personality` 重置为空** `''`，导致桌面端"人格"显示"无"。人格池 `agent.personalities.*` 定义和 SOUL.md 不受影响（行为不变，只是显示标签丢失）。

- 现象：用户问"为什么人格变成无/之前设置过吗" → 先 `grep -n 'personality:' ~/.hermes/config.yaml` 看激活值是否 `''`
- 排查证据链：`hermes config get display.personality`（当前值）+ `ls ~/.hermes/config.yaml.bak*`（历史备份对比）+ `grep -n 'Updating config format' ~/.hermes/logs/desktop.log`（确认 update 时间点）
- 修复：`hermes config set display.personality pm`（一行恢复，池定义无需重建）
- 预防：update 后顺手 `hermes config get display.personality` 检查一次

## 记忆（memory）容量管理

记忆是两个文件：`~/.hermes/memories/MEMORY.md`（agent 笔记，默认 2,200 字符 ≈ 800 tokens）与 `~/.hermes/memories/USER.md`（用户画像，默认 1,375 字符 ≈ 500 tokens），每会话开始以**冻结快照**注入系统提示。

### 容量配置（config.yaml memory 段）

```yaml
memory:
  memory_char_limit: 2200   # MEMORY.md 上限
  user_char_limit: 1375     # USER.md 上限
```

- **无硬性最大上限**：官方（issue #16831 维护者确认）**未实现**值域校验，可设任意正整数。
- **真实天花板 = 模型上下文窗口**：memory 每轮注入 system prompt，设多大就每轮吃多少 token。128K 窗口下 memory 建议 ≤10~15K tokens（约 30K~45K 字符），过大挤占对话空间、触发更频繁压缩。
- 修改：`hermes config set memory.memory_char_limit 4000`（已验证，改完 `grep -A8 '^memory:' ~/.hermes/config.yaml` 确认）。

### 🚨 会话启动限制陷阱（本会话踩过）

`memory_char_limit` 是**会话启动时读取**的。改完 config 后，**当前会话的 memory 工具仍按旧上限校验**（报 `memory would be at X/2200 chars -- over the limit`），新会话才生效。

- 若要**当前立即写入超旧上限的内容**（如恢复被压缩条目）：直接 `write_file` 覆盖 `~/.hermes/memories/MEMORY.md`（格式：条目用 `§` 单独成行分隔，可含多行）；memory 工具底层就是写这个文件。
- 写入后本会话仍显示旧快照（提示头 `2,172/2,200 chars`），**新会话 `/new` 或重启后**才显示新上限与新内容——主动告知用户。
- 验证：`python3 -c "content=open('~/.hermes/memories/MEMORY.md',encoding='utf-8').read(); print(len(content), len([e for e in content.split('§') if e.strip()]))"`（字符数 + 条目数）。

### 容量满时被压缩条目的恢复工作流

memory 满时 agent 会 `replace` 合并 / `remove` 删除条目腾空间，无 `.bak` 备份。恢复方法：

1. `session_search(query="记忆 合并 OR 压缩 OR 删除 OR memory remove replace", role_filter="user,assistant,tool", sort="newest")` 找历史 memory 工具调用记录——**旧条目的原文**常完整保留在 tool-call arguments 里（`old_text` 即被替换前的文本）。
2. 被删条目的痕迹线索：当前条目若以 `⑤⑥` 开头说明前面 ①~④ 已被删；合并后的条目内容明显残缺时用**真实数据源重建**（如 cron 列表用 `cronjob action=list` 拉 28 个真实任务，不凭记忆编造）。
3. `write_file` 覆盖 MEMORY.md，控制总字符 ≤ 新上限，验证后告知新会话生效。

## Web 工具（Firecrawl）配置与故障排查

web_search/web_extract 依赖 Firecrawl 后端。报错「Web tools are not configured. Set FIRECRAWL_API_KEY...」= 三条路都没配：云 key（`FIRECRAWL_API_KEY`）、自托管（`FIRECRAWL_API_URL`）、Nous Portal 登录（托管）。

### 诊断（一条命令确认）
```bash
hermes status | grep -iE 'Firecrawl|Nous Portal'
# Firecrawl ✗ (not set) + Nous Portal ✗ not logged in → 确认未配置
```

### 修复三选一
| 方案 | 操作 | 说明 |
|:-----|:-----|:-----|
| ① Nous Portal 登录 | `hermes portal login`（交互式设备码流程） | 免费额度托管 Firecrawl；`hermes portal` 无子命令 = login |
| ② 云 Firecrawl | `.env` 加 `FIRECRAWL_API_KEY=...` | 付费 firecrawl.dev |
| ③ 自托管 | `.env` 加 `FIRECRAWL_API_URL=...` | 需自己部署 Firecrawl 实例 |

### 🚨 `hermes portal login` 设备码流程陷阱（本会话踩过）
- 交互式命令会**无限轮询等用户授权**：必须 `pty=true + background=true` 跑；前台跑会 timeout（exit 124）
- 输出授权 URL（`...manage-subscription?user_code=XXXX-XXXX`）+ 验证码；**用户可用手机等任意设备**打开 URL 输码完成授权——设备码流程不绑定本机
- 验证码几分钟内过期：用户改期时 kill 等待进程，下次重新发起生成新 code
- login 是 one-shot onboarding，可能「pick a model, set Nous as provider」——登录后核对 `hermes config get model.provider`（本机原为 deepseek）；只加凭据不想动模型用 `hermes auth add nous --type oauth`
- 配置完成前需要联网的任务用 curl 降级（GitHub API、公开接口），示例见 `references/web-tools-firecrawl.md`

## 多 Agent 模型/推理强度清单审计（只读盘点）

用户问「所有 agent 用的什么模型版本 / 推理强度」时，一次性盘点 5 层，漏层就是漏答：

| 层 | 读取方式 | 说明 |
|:---|:---------|:-----|
| profile 主模型 | `hermes profile list` + `hermes -p <p> config get model.default` | 7 个 profile：default/orchestrator/architect/kimi/minimax/qwen/xiaomi |
| 推理强度 | `hermes -p <p> config get agent.reasoning_effort` | 另查 `delegation.reasoning_effort`（子代理档位，常为 high） |
| MOA 参考层+聚合器 | `hermes moa list` | 参考模型与聚合器可能同源，需提示同质化 |
| auxiliary | `hermes config get auxiliary.vision.model` 等 | 视觉/压缩等旁路模型，worker profile 多为 `auto` |
| 休眠配置 | 读 profile config.yaml 的 `moa.presets` + `hermes status` | 指向未配置 key 的 preset（如 openrouter）属死配置，必须标出 |

### 🚨 `HERMES_PROFILE=x hermes config get` 不生效（本会话踩过）

`hermes config get <key>` **永远读 default profile**，环境变量方式赋值不生效——会把所有 profile 都显示成 default 的值（如全部 `medium` / `deepseek-v4-flash`），且不报错，静默产出错误清单。

- 正确：`hermes -p <profile> config get <key>`（逐 profile 一条命令）—— **`-p` 是全局参数，必须写在子命令之前**；`--profile X` 这种后置写法不受支持，`hermes config get <key> -p X` 会静默回落到 default
- 校验：若多个 profile 输出完全相同，先怀疑读错了 profile，`hermes profile list` 交叉核对

### 配置值与「上游是否真正支持」分开报

`agent.reasoning_effort` 只是配置层正确，厂商线级支持因模型家族而异（GLM 原生 effort 仅 5.2/5.3、MiniMax 插件只映射 adaptive/disabled、xiaomi/alibaba-coding-plan 插件无 reasoning 映射）。审计时必须分列「配置值」与「线级支持」，未实测的直接标 ⚠️，不要把配置值当成生效结论。判定依据与命令见 `references/model-change-workflow.md` 的「推理强度线级支持核对」。

### 🚨 模型选择器列表 ≠ 厂商 `/v1/models`

「厂商有这个模型、选择器里却没有」几乎都是**静态清单缺失**，不是权限/订阅/配置问题：选择器读 `hermes_cli/models_catalog_static.py` 的 `_PROVIDER_MODELS[<provider>]`（另可选叠加 models.dev 合并，该通道 import 失败会被 suppress 吞掉、静默返回空）。`model.context_length` / `model_overrides.*` 只改元数据与上下文窗口，**永远不新增列表条目**。

- 只临时用：`hermes -z "…" -m <完整模型ID> --provider <p> --reasoning <档>`，或选择器里选 `Enter custom model name`（`hermes_cli/auth_model_picker.py` 的 `_CUSTOM_LABEL`）手填 ID —— 两者都只是「当前选中」，下次还要再填
- 要在列表里能点选：patch 静态表那一行 → 清 `~/.hermes/provider_models_cache.json` 里该 provider 的键（1h TTL / 7 天 stale-serve 会继续吐旧清单）→ **新进程**断言 `provider_model_ids(p, force_refresh=True)`
- `/model` 与桌面端下拉读 `provider_model_ids`，`hermes model` 向导走 `_api_key_provider_model_list`，两面都验，只验一面会漏；会话内清单是启动快照，改完要新会话/重开桌面端
- 改源码必须同时登记成可重放本地补丁（见 skill `hermes-upgrade-local-patches`）
- 探针：`scripts/model_list_probe.py <provider>`；来历证明（内存模拟）、两面差异与权威次序见 `references/model-change-workflow.md` §H

### 汇报格式（用户偏好）

表格优先，且分三块：①主力 agent（profile 级）②派生调用层（MOA/子代理/辅助）③⚠️ 不一致与风险清单（每条带证据）。末尾给选项表含「我的倾向」列 + 声明默认动作（"无回复即按 ① 执行"），只读盘点**不动配置**，改不改由用户点选。

## 切默认模型 / 换 provider 端点 / 吊销凭据：四个闸门

用户说「所有新会话默认用 X」「别再走国际站」「把 provider 换成 Y」时，**模型名只占一半**。完整有四道闸门，漏任一层都会留下「看起来改了、实际没改」的残留：

| # | 闸门 | 落点 | 改法 |
|---|------|------|------|
| 1 | config 默认 | `~/.hermes/config.yaml` 的 `model:` 段（`default`/`provider`/`base_url`/`api_mode` 四键） | `hermes config set` ×4 |
| 2 | cron per-job pin | `~/.hermes/cron/jobs.json` 每个 job 的 `model` | `hermes cron edit <id> --model "" --provider ""` |
| 3 | 桌面端粘性选择 | Electron localStorage `hermes.desktop.composer.*` | 桌面端点「使用设置中的默认模型」（命令行无对应 IPC） |
| 4 | **运行中进程的内存凭据副本** | launchd 常驻的 `ai.hermes.gateway` 进程 | **必须重启网关** |

### 🚨 闸门 4：删 key 只删磁盘副本，删不掉常驻进程内存副本

凭据池落盘只存 `secret_fingerprint`（sha256 前缀），**明文只在运行中进程的内存里** → 删掉 `.env` / `auth.json` 里的 key 不等于吊销。三条推论，每条都踩过：

- ❌ **「完全退出并重开桌面端」不足以吊销** —— 桌面端退出不碰 launchd 常驻服务，网关进程原封不动。
- ❌ **「新进程里读不到 key，所以没凭据」不能当断根证据** —— 干净环境跑 CLI 照样通，因为 `hermes -z` 经网关本地端口转交执行，用的是网关内存里的凭据。
- ✅ **断根判据只能看 DB**：目标 provider 的 `billing_base_url` 在重启时刻之后**没有任何新行**（用 `MAX(started_at)` 比重启时刻）。

重启网关两条路：① 在**网关进程之外**的 shell 跑 `hermes gateway restart`（从 agent 工具内跑会被自保护拦截——SIGTERM 会连坐杀掉命令本身，护栏正确）② 进程内兜底用 `launchctl kill SIGTERM gui/501/ai.hermes.gateway` 或 Python `os.kill()`，让 KeepAlive 重建——但**这会杀掉本会话的执行体**（会话持久化在 `state.db`，下一轮自动续接，动手前先告知用户）。

### 🚨 吊销后不会报错，会静默 fallback

凭据没了以后，显式指定该 provider 跑命令**不会失败**：`fallback_providers` 第一档静默顶上，回显全绿、退出码 0，但产出质量来源已被无声替换。**因此「命令返回了内容」不能作为证据**，必须查 DB 落点；而且要**显式点名那个 provider 跑一次**（负路径）才算验收覆盖。

### 其他硬规则

- **cron pin 的判据是 `model` 字段非空**；旧记录里的 `model_snapshot` / `provider_snapshot` **不是** pin（名字骗人）。
- **统计口径**：绝大多数 job 是 `no-agent` 脚本（不启动模型），不涉及 pin——报「38 个 job 里有 N 个被 pin」会严重误导。
- **同一 provider 的多条线路别混**（如 `minimax` 国际站 / `minimax-cn` 国内站：两把 key、两套额度、两个 base_url，用错 = 额度走错钱包；两把 key 不通用，实测互打返回 401）。
- **key 存哪是分散的**：全局 `~/.hermes/.env`、每个 `profiles/<name>/.env`、`auth.json` 的 `credential_pool.<slug>`——**profile 级那份优先**，改全局而 profile 自己那份还在 = 零效果。
- **多 profile 分工不要顺手一起改**：orchestrator / worker-* / MOA 参考席是**多模型交叉验证设计**，全改成同一个模型会毁掉互检。默认模型只管 default profile 主会话 + 未 pin 的 cron + 消息平台。
- **重启前查投递台账**：`state.db` 的 `delivery_obligations` 里 `state!='delivered'` 的行要先处置（`pending`/`failed` 且内容仍有效 → 先补发；`abandoned` 且内容已被后续处理覆盖 → 判定不补发，写进汇报别默默跳过）。重启会消耗重试预算，超恢复窗口的失败行不可自动救。
- **验收只认 DB 断言**（`sessions` + `session_model_usage` 的 `model` + `billing_provider` + `billing_base_url`），配置文件不算证据。

完整流程、四层取证命令、桌面端 localStorage 解码法：见 `references/provider-credential-rotation.md`。

## 模型不在选择器列表里（官方有、Hermes 没有）

先分清**哪张列表**——三张来源不同，结论可能相反：

| 列表 | 数据来源 |
|:--|:--|
| `/model` 选择器 + 桌面端下拉 | `provider_model_ids()`（1h 磁盘缓存 `provider_models_cache.json`），provider 若有静态目录就直接用静态表，**不查 live `/v1/models`** |
| `hermes model` 向导 | models.dev → 静态目录 → `probe_profile_catalog()`（要 `models_url`）→ 静态目录 |
| models.dev / openrouter 元数据 | 只是第三方旁证，**推不出** Hermes 列表里有 |

三条硬规则：

1. **`Enter custom model name` 只改「当前选中」，不新增列表条目。** 用户问「改完能在列表里选到吗」时，这两件事必须分开答，别答「能」.
2. **列表条目只由静态目录决定**：`hermes_cli/models_catalog_static.py` 的 `_PROVIDER_MODELS[<provider>]`（MiniMax 为 `_MINIMAX_MODELS`，`minimax`/`minimax-cn` 共用）。`model.context_length`、`model_overrides` 只改元数据，不影响条目。
3. **改前先做不落盘的进程内模拟**证明「补这行会不会出现在列表」（只读、可作证据贴给用户），比改完再看省一轮；命令见 `references/model-change-workflow.md` §F3。

影响面与汇报分寸（用户 token/成本敏感，且 36 个 cron 全挂 default）：

- **补静态目录条目 = 0 影响**（不动 `model.default`、不动 cron）；**切 `model.default` = 所有新会话 + 全部 cron 一起换模型**。汇报时把这两种改动分开说，并给「按需 `-m` / 切默认 / 建独立 profile」三选项表。
- 厂商「一键配置向导」（`npx -y <vendor>-cli agent setup` 之类）会跑官方 `install.sh` 多个 stage 并写 `config.yaml`/`.env`——对已定制机器先 `npm pack` 解包读它写什么再决定，别直接跑（做法见 §F3 末节）。
- provider 专属事实（模型 ID 与 `-Preview` 别名、thinking 强制开启与合法档位、上下文长度两来源冲突）见 §F3，别凭记忆复述。

## 🚨 模型列表里选不到某个模型（上游有 ≠ 本机能选）

用户说「官方说能用 X 模型，但我的模型列表里没有」时，先把三件事分开：**能调用**（`-m <id>` 直接跑通）、**能选**（列表里点得到）、**是默认**（`model.default`）。三者的改动面与风险完全不同。

机制（源码级）：

- `/model` 与 `hermes model` 向导**都读静态表**，不查 provider 的 `/v1/models`：前者走 `provider_model_ids()` → `_static_catalog`（provider 在 `_PROVIDER_MODELS` 有条目时）；后者走 `_api_key_provider_model_list()`，顺序是 models.dev 合并 → curated → `probe_profile_catalog()`（provider 未配 `models_url` 时返回 `None`）→ 回落 curated。所以「上游 `/v1/models` 明明有」并不会自动出现在列表里。
- 选择器的「Enter custom model name」只让模型**可用**，**不进列表**；下次换模型还得再手填一次。
- models.dev 合并通道可能**静默为空**（`_models_dev_merged` 里 `import requests` 失败被 `suppress` 吞掉 → `[]`），所以「上游元数据收录了」不能当「本机能选到」的依据。

判据只认跑出来的值（新进程，别用当前进程内存）：

```bash
cd ~/.hermes/hermes-agent && .venv/bin/python -c "import sys;sys.path.insert(0,'.');\
from hermes_cli.models import provider_model_ids;print(provider_model_ids('<provider>', force_refresh=True))"
```

修复与验收（四步，缺一步就会出现「改了但列表没变」）：① 把 id 加进 `hermes_cli/models_catalog_static.py` 的 `_PROVIDER_MODELS[<provider>]`（或共用变量如 `_MINIMAX_MODELS`，同厂商多 provider 共享）② 删 `provider_models_cache.json` 里该 provider 条目（1h TTL + 7d stale-serve，不清就还是旧列表）③ 重跑上面命令断言条目数 ④ `hermes -z "…" -m <id> --provider <p>` 真跑 + `session_model_usage` DB 断言。

- **改静态表只影响「列表可见性」**：不动 `model.default`、不动 cron。要换默认是另一个决定（会连带所有新会话与定时任务），必须单独让用户拍板。
- 静态表是源码改动 ⇒ 属本地补丁：存 patch 到 `~/.hermes/tasks/backups/`、把基线 sha 加进 `post_update_patch_check.sh`、另写幂等重放脚本（`restore_local_patches.sh` 有自己的硬编码早退判据，新补丁不会被它自动纳入）。细节与排错见 `references/model-change-workflow.md` §F3。

## 配置变更执行与验证（改 profile / 人格描述的统一节奏）

1. **备份**：要改的每一份 config 和将改写的文档都先复制到带时间戳目录（`~/.hermes/backups/<date>_<用途>/`），并在汇报里给出回滚命令。
2. **改**：profile 级 config 用 `patch`（带上下文锚点，避免误伤重复段）；顶层 config 走 `hermes config` CLI 或终端 python 定点替换（`assert count==1` 防误改）。
3. **验证三层，缺一层不算完成**：
   - 生效值：`hermes -p <name> config get <嵌套路径>`
   - 未破坏运行：一次性冒烟 `hermes -p <name> -z "只回复：可用"` → 看到字面回复 + exit=0 只能说**该 profile 仍能加载配置**。⚠️ 绿回显 ≠ 你配的那个 model/provider 在答：`fallback_providers` 会静默顶上。追加 DB 断言才算验证：`sqlite3 ~/.hermes/profiles/<name>/state.db "select model,billing_provider,billing_base_url from session_model_usage order by first_seen desc limit 1"`，判据看 `model`+`billing_provider`（`billing_base_url` 是记录口径，勿单据此判协议）。兜底链注入验证、.env 作用域、MOA 席位解析：见 `references/model-change-workflow.md` §D–D4。
   - 连带文件：grep 旧值确认清零（只允许出现在 `cache/`、`backups/`）
   - ⚠️ macOS 没有 `timeout` 命令，别在 shell 里包 `timeout`，用工具侧 timeout 参数控时长
4. **汇报**：改了哪些文件（diff 摘要）+ 验证命令的**真实输出** + 备份路径与回滚命令；未实测的部分标 ⚠️，不得写成「已生效」。

### 设「全局默认模型」= 三道闸门，不是一行配置

用户说「所有新会话默认用 X」时，改 `config.yaml` 的 `model:` 段只是第一道，还有 **cron per-job pin** 与 **桌面端 composer 粘性选择**（localStorage）两道独立闸门。判 pin 只看 `model` 字段非空——legacy `*_snapshot` 键**不是** pin。验收必须实跑并查 `state.db` 的 `sessions`（`source`/`model`/`billing_provider`），配置文件不算证据；cron 路径要建临时无 pin agent job 实跑后删掉。桌面端粘性选择**无 CLI/IPAC 可清**，只能让用户在模型菜单点「使用设置中的默认模型」→ 如实标为「⚠️ 待用户操作」，不要写成已对齐。完整流程、判据与命令见 `references/model-change-workflow.md` §H。

### 汇报前先查「这值是不是本来就在」

改完配置先看**它是什么时候变成这个值的**（mtime / 备份历史 / 上一轮是否已改过），再决定怎么说。若该值在你动手前就已存在，正确表述是「确认已是该值，本次补齐了另外两道闸门」；写成「我改成了 X」就是把既有状态当成果。改前先取证当前值、留存基线（sha256），既防误伤别人的改动，也防事后无法区分「我改的」与「本来就对的」。

### 🚨 别对整个 skills 树做无过滤 grep
`grep -rn <kw> ~/.hermes/skills` 会扫到 `~/.hermes/skills/.hub/index-cache/hermes-index.json`（数十 MB 的 skill hub 索引），一次可产出数十 MB 输出、瞬间吃光上下文。
- 正确：明确列出目标文件（如 `~/.hermes/SOUL.md ~/.hermes/profiles/*/SOUL.md`），或加 `--include='*.md' --include='*.yaml'` 并排除 `.hub/index-cache/`
- 大目录搜索前先 `ls` 看体量、限定 include，再决定是否 grep
- **`~/.hermes/cache/` 里的 JSON 同样会炸**：`models_dev_cache.json` 单个约 35MB、`openrouter_model_metadata.json` 也不小。`grep -rn <kw> ~/.hermes` 会把它们整行打印出来（实测一次 3.4×10⁷ 字符）。查缓存只 `python3 -c` 读 JSON 取需要的键，或显式 `--exclude-dir=cache`；别把 `~/.hermes` 整棵树当搜索路径。

### 修正「文档/人格与实际配置不符」的分寸
盘点发现描述失真时先分类，再动手：
- **当前状态声明**（如「复杂任务委托 v4-pro/high」「effort=low」）→ 直接改成实测值，并标注实测日期，让读者一眼知道这是核对过的现值。
- **历史坑位记录**（skill 里当年排查 401/换 provider 时引用的旧值）→ 保留原教训，只加一行「当前实测值见 <skill/reference>」的指针。把历史记录改写成现值＝删掉教训。
- **用户裁决可能晚于归档落盘**（逐项裁决型任务尤其常见）：归档写完 A，用户随后拍板 B。定案类任务的归档要留 **append-only 终裁段**；改判时**同步所有落点**（任务档 / wiki 页 / log.md / MEMORY）并 grep 旧值确认清零——只改一处必留漂移，且读者会按旧值行动。

## 技能库：装官方 optional skill 与安全修补（本机实测）

**「仓库里有文件」≠「agent 能加载」。** 官方 optional 内容躺在 `~/.hermes/hermes-agent/optional-skills/<分类>/<名>/`，**不会**自动复制进 `~/.hermes/skills/`；不装就完全加载不到（实测 `dynamic-workflow` 即此状态）。判可用性只看 `~/.hermes/skills/`：

```bash
ls ~/.hermes/skills/<分类>/          # 真的装了吗
hermes skills list | grep <名>        # provenance(official/bundled/local) + enabled
```

安装（`name` 是位置参数；**逐个装，别用 `all`**，那会回填上百个 optional skill）：

```bash
hermes skills repair-official <名> --restore --yes
```

- **`--restore` 才是复制动作**：不加它，命令只对已存在的完全匹配副本回填 hub 元数据，缺副本时**照样回显成功却什么都没装**。
- **技能库还有一路自动写入（curator / 会话内 background review）**，它的开关、审计台账、内容还原与多 home 盲区是另一套，见 `references/skill-library-write-governance.md`——想让「自动改写 skill」停下来，别猜开关。
- **闸门开着时改 skill 只走 `skill_manage`**（它内部过闸门）：用 `patch`/`write_file` 直接写 skill 文件是**绕闸门**，等于把「任何来源都要用户批准」作废。
- **审批动作没有 agent 侧通道**（`hermes skills --help` 里没有 approve/reject），只能由用户在会话里敲 slash 命令。交付时必须给**一段可整块复制**的命令块：每行一条 + 每行一句理由，语法先核源码（`pending / approve <id> / reject <id> / diff <id> / approval <on|off>`）——用户会直接粘贴，敲不通就是白费一轮。
- **放行前 precheck，放行后核验**（锚点是否还在、两条是否撞同一锚点、编号会不会插乱；落盘要用磁盘 sha 对 ledger 的 `after`）→ 见 `references/skill-library-write-governance.md` §六。
- 装完验字节一致：`shasum -a 256 ~/.hermes/skills/<cat>/<名>/SKILL.md ~/.hermes/hermes-agent/optional-skills/<cat>/<名>/SKILL.md` 两处相同；再 `hermes skills inspect <名>` 确认 frontmatter 可解析。

### 🚨 这类副本的改动无保护，必须留重放件

从 `optional-skills/` 恢复的（或 hub 安装的）技能**不属于 tracked bundled skill**：`hermes skills diff <名>` 报 *not a tracked bundled skill*、`hermes skills list-modified` 不收录它、`hermes skills check` 还可能显示 `up_to_date`——**没有任何机制保留你的编辑**，后续 `hermes skills update` / `repair-official --restore` 可静默覆盖。所以改前改后各留一手：

1. `cp SKILL.md ~/.hermes/tasks/backups/<名>_SKILL_v<旧版本>_<YYYYMMDD>.md`
2. 改完 `diff -u <备份> SKILL.md > ~/.hermes/tasks/backups/<名>_v<旧>_to_v<新>.patch`
3. 汇报里**点名这个风险**（属已知缺口，不是静默项）

### 多块编辑：一次 execute_code + 锚点计数断言

改 SKILL.md 多处时别逐条 patch（部分命中会静默半套用），一次跑完并断言每个锚点唯一：

```python
for old, new in edits:
    assert src.count(old) == 1, f"锚点命中 {src.count(old)} 次: {old[:60]!r}"
    src = src.replace(old, new)
```

改完三验：`hermes skills list | grep <名>`（仍 enabled）+ `hermes skills inspect`（可解析）+ 每个新增小标题 `grep -c` 均为 1。

### 汇报分寸

- 编辑已安装技能**不影响当前会话的技能加载缓存**，新会话才生效——主动告知，别写成「已生效」。
- **先 diff 再补**：官方技能常比触发它的那篇文章/PR 更细，「文章有而技能没有」的才是真缺口；不 diff 就动手会重复造轮子，甚至删掉更好的内容。

## 备份与跨机迁移（可移植性审计）

**核心判据：本机 zip 备份 ≠ 异地备份。** 同一块磁盘上的备份只能防「改坏了回滚」，不能防机器丢失/换机。回答"都备份了吗"时先分三层：① `~/.hermes` 下有哪些 git 仓库（多数是**上游源码仓**，不是你的配置）② 官方 `hermes backup` / `hermes import` / `hermes sync` 各自覆盖什么 ③ 哪些东西根本不在 `~/.hermes`（外置记忆库 pg、业务 DB、launchd plist、Homebrew）。

- **别用目录名/印象判断覆盖范围**：`unzip -l <zip> | awk 'NR>3{print $4}' | grep -oE '^[^/]+/' | sort | uniq -c | sort -rn` 数顶层条目才是真相。`hermes backup` 自述排除 `hermes-agent` 代码库，但会带上每个 profile 的 `state.db`（zip 顶到 GB 级，多为运行态）。
- **`*.incomplete.zip` 不可用于恢复**，不得计入"有备份"；备份 zip 含 `.env` **明文密钥**，生成后逐个 `ls -l` 核权限应为 `600`（中断/失败路径不会自动设）。
- **`hermes sync status` 要读 `feature_enabled` / `logged_in` 两个字段**——装了插件 ≠ 云同步启用。
- **用户说"不想重新设置磨合" ⇒ 整机克隆（迁移助理/时光机），不是 `hermes backup`、更不是手工重建**：脚本、cron、plist 里写死的 `/Users/<user>/...` 绝对路径要求目标机**同名用户**，而 `hermes backup` 不带业务 DB、venv、Homebrew。
- **双机并存必须逐项隔离**（平台凭证、备份仓推送目标、cron 推送目标、跨 Agent 轮询、记忆库、数据源配额），否则两台互相打架：同一平台 token 会抢消息、同仓库推送会互相覆盖、用户会收到两份推送。
- **审计阶段只读不动手**；审计本身的低风险修复（如把备份 zip 权限补成 600）可直接做并在汇报里点明，迁移/修复方案等用户选定路线后先出 runbook。

命令集、缺口表、隔离清单、路线对比与汇报格式：`references/backup-migration-audit.md`。

## 接入第三方 stdio MCP 服务（2026-10-15 实测，以 REA 为例）

`hermes mcp add` 是官方入口（`--url`/`--command`/`--args`/`--connect-timeout`/`--env`），比手改 YAML 安全；但有两个非交互陷阱，实测各踩一次：

| 坑 | 现象 | 正确写法 |
|:--|:--|:--|
| `--accept-hooks` 位置 | 写在子命令后 → `hermes: error: unrecognized arguments`；**完全不加** → 启动探测被 hook 审批门挡掉，报 `Failed to connect: Connection closed`，子进程 stderr 全空、`~/.hermes/logs/mcp-stderr.log` 只有 `===== starting MCP server '<名>' =====` | 放**顶层、子命令之前**：`hermes --accept-hooks mcp add <名> --connect-timeout 60 --command <绝对路径> --args <参数>`（实测对照：缺它 2 次全失败、带上 2 次全成功） |
| `--args` 吞参数 | help 写明「must be the last option」：后面再跟任何 flag 都被当成服务器参数（实测把 `--connect-timeout 60 --accept-hooks` 塞进 args，服务器收到假参数后静默退出） | `--connect-timeout`/`--env` 一律写在 `--args` **之前** |

- **别用第三方安装器生成的 `npx -y <pkg> mcp` 注册**：实测 `npx -y rea-agents@6.5.0 mcp` 在该包 bin 名不在 PATH 时报 `sh: rea: command not found`（干净 PATH 复现 2 次）。先 `npm i -g`，再注册**绝对路径**（`~/.npm-global/bin/<bin>`）。同理 `connect_timeout` 显式给：全局 `mcp_discovery_timeout: 1.5` 对 Node 系 MCP 太贴边（REA 冷启实测 1.31s）。
- **验收三级，缺一级不算接好**：① `hermes mcp list`（enabled）② `hermes mcp test <名>`（真实工具数 + 耗时）③ **开新会话 `hermes -z '调用 mcp__<名>__<tool> …'`**——工具表是会话级快照，已开会话看不到新 server（需 `/reload-mcp`）。会话内 tool_search 里数的工具数可能与 `mcp test` 不等（实测 207 vs 209），以 `mcp test` 为准并如实标注。
- 调工具前先 `tool_search` 确认名字存在：REA 就没有 `doctor` 工具（只有 CLI 有），别把 CLI 子命令当 MCP 工具名。

## 接入第三方 MCP 服务（stdio / HTTP）

**一律走官方 CLI，不手改 YAML**：`hermes mcp add|remove|list|test|configure|catalog|install`。`add` 是 discovery-first（写配置前先连一次）。

```bash
# stdio：command 用绝对路径，--args 必须放在最后
hermes mcp add <name> --command ~/.npm-global/bin/<bin> --args <subcmd> --connect-timeout 60
hermes mcp add <name> --url https://host/mcp/?token=...      # HTTP/SSE
hermes mcp list                 # 传输方式 / 工具数 / tools 过滤 / enabled
hermes mcp test <name>          # 真连一次；验收只看这条输出
hermes mcp remove <name>
```

四条硬规则（每条都有实测依据，别凭直觉省）：

1. **stdio 的 `command` 必须绝对路径，不用 `npx`、不用裸名。** npm 全局包 bin 落在 `~/.npm-global/bin`，子进程 PATH 常不含它；实测 `npx -y <pkg>@<ver> <subcmd>` 在 bin 不在 PATH 时以 `sh: <bin>: command not found` 失败，且报错只落在子进程 stderr（客户端表现只是「连不上」）。
2. **显式 `--connect-timeout 60`。** 全局默认 `mcp_discovery_timeout: 1.5` 是秒，实测冷启动 1.3s 与之贴边，磁盘/网络抖动即误判失败。
3. **stdio MCP 由 Hermes 自己的托管 Node 运行，不是你 shell 里的 node**（`tools/mcp_tool_node_abi.py`：「Hermes runs every stdio MCP server on its own managed Node」）。带原生插件（`.node`）的服务若按别的 Node ABI 编译，会在启动时 `ERR_DLOPEN_FAILED`/`NODE_MODULE_VERSION` 挂掉 → 登记前用托管 Node（`~/.hermes/tools/node-*/bin/node`）真跑一次握手。
4. **验收 = `hermes mcp test <name>` 的真实输出，不是「配置文件里写上了」。** 同理别为了生效就重启网关（重启会吃微信投递重试预算）：新会话或 `hermes mcp test` 足够。

### HTTP MCP：`add` 的交互问答会把配置静默丢掉

`hermes mcp add <name> --url <endpoint>` 是 discovery-first，**即使 `--url` 给全也会问两轮**：

1. `Does this server require authentication? [Y/n]` —— 免鉴权的公开文档 MCP 答 `n`；答默认 Y 会接着要 key，空 key 也能连上但配置语义错
2. `Enable all N tools? [Y/n/select]` —— 管道喂空行时可能直接 `Cancelled.`，**配置不落盘**，而退出码仍是 0

- 非交互写法：`printf 'n\ny\n' | hermes mcp add <name> --url <endpoint> --connect-timeout 30`
- 判据只有两个：`hermes mcp list` 出现该 server + `grep -n -A4 '<name>:' ~/.hermes/config.yaml` 有 url/command 段。看到 `✓ Connected! Found N tool(s)` **不等于**写盘成功。
- `add` 自己写 `mcp_servers.<name>`，不用手改 YAML；改前照样 `cp -p config.yaml config.yaml.bak-<ts>` + `shasum -a 256` 留底。

### HTTP MCP 的功能验收（工具数 ≠ 取得到数据）

`hermes mcp test` 只证明握手 + 工具发现。要证明真能取数，直连打一次 `tools/call`：

```bash
python3 ~/.hermes/skills/autonomous-ai-agents/hermes-config-management/scripts/mcp_http_probe.py \
  <endpoint> --call '<tool名>' --args '{"query":"<检索词>"}'
```

- 请求头必须 `Accept: application/json, text/event-stream`（Mintlify 系文档 MCP 只回 SSE），响应体是 `event: message` + `data: {...}`，要剥前缀再解析。
- 这类只读文档 MCP 多为 **stateless**：不回 `Mcp-Session-Id`，别因拿不到 session 头判握手失败。
- 通过判据是**返回文档正文 chunk**；只回标题列表、无正文 = 工具或参数选错。

工具数会长期占工具表：接完先看 `hermes mcp list` 的 tools 数，量大的服务用 `hermes mcp configure <name>` 收窄 include，别全量挂上（实测一个逆向工程 MCP 单服务 207 工具、描述约 9 万字符）。

### ⚠️ 依赖宿主 Hook 的 MCP 工具：在 Hermes 上收益会大幅缩水

有些第三方 MCP 工具的招牌能力（压缩上下文、路由大载荷）**靠的是它给特定宿主装的 Hook**，不是 MCP 协议本身。典型形态：PreToolUse Hook 返回 `hookSpecificOutput.additionalContext`，把完整载荷换成摘要再喂给模型。

**Hermes 的 Hook 契约不支持这条注入路径**：`agent/shell_hooks.py` 只解析顶层 `action` / `decision` 的 block/modify，没有 `additionalContext` 投递位置。这类工具用裸 MCP 接进来时，Hook 那一半收益直接归零。

- 评估这类工具时先算「去掉 Hook 路径还剩什么」，与 Hermes 原生能力的差集为空就别装。
- 核对方法：读工具的 `hooks/` 目录确认收益路径绑定了哪个宿主 → 在 Hermes 源码里搜 `additionalContext` 确认无实现。
- 验收取证：`initialize` → `tools/list` 看工具数与 schema 体积；工具自带的 `doctor` 类命令能报出各能力在本环境的可用性（缺宿主时对应项 FAIL 属预期）。

### 接入前两步验证（不写任何生产配置）

```bash
# ① 沙盒全局装：不污染 ~/.npm-global
npm install --global --prefix ~/.hermes/cache/scratch/<proj>/ng <pkg>@<ver>
~/.hermes/cache/scratch/<proj>/ng/bin/<bin> --version
# ② 裸手握手：serverInfo + 工具数，把「能不能用」变成有数字的结论
python3 ~/.hermes/skills/autonomous-ai-agents/hermes-config-management/scripts/mcp_stdio_probe.py \
  -- ~/.hermes/cache/scratch/<proj>/ng/bin/<bin> <subcmd>
```

带原生插件的服务再用托管 Node 复跑一次：`-- <托管node路径> <bin.js> <subcmd>`。

### 服务端自带 agent skill 时

工具的 `setup --client ... --dry-run` 能看清它打算改哪些文件；**vendor 自报的注册命令不可直接采信**（实测其生成的 npx 命令在本机跑不通）。拆开做：MCP 部分用 `hermes mcp add`，skill 部分只用它的 skill-only 开关（如 `setup --skill-client hermes --yes`），避免两套机制同时改 `config.yaml`。skill 装完验 `SKILL.md` 有 `name` + `description`，`references/` 目录随附。

命令细节、故障对照表、工具收窄与合规提醒：`references/mcp-server-registration.md`。

- `references/provider-credential-rotation.md` — 切默认模型/换端点/吊销凭据的**四道闸门**（config 默认 / cron pin / 桌面端粘性 / 运行中进程内存凭据副本）、断根判据与只认 DB 断言的验收
- `scripts/provider_endpoint_audit.py` — provider 四层状态一屏盘点：config 默认 / 各 .env 与 auth.json 的 key 存在性（只显指纹）/ DB 实际流量分布 / 断根判定

## 参考

- `references/config-keys.md` — 本机 Hermes 配置关键路径速查
- `references/mcp-server-registration.md` — 第三方 MCP 服务接入：vendor dry-run 读法、故障对照表（command not found / 超时 / ABI / 0 工具）、工具收窄、合规提醒
- `scripts/mcp_stdio_probe.py` — 裸手 MCP stdio 握手探针（initialize + tools/list）：给 serverInfo 与工具数，接入前先跑
- `scripts/mcp_http_probe.py` — 裸手 HTTP MCP 探针（initialize + tools/list + 可选 tools/call）：SSE/JSON 双兼容，用来证明 HTTP MCP 真能取数据
- `references/model-change-workflow.md` — 模型变更 4 类位置 + 全 Agent 模型/推理强度盘点 + §F3「官方有、Hermes 列表里没有」的列表来源拆解与补法（含不落盘模拟、provider 专属事实、厂商向导源码审计）
- `references/web-tools-firecrawl.md` — Web 工具(Firecrawl)诊断/修复全流程与 curl 降级示例
- `references/backup-migration-audit.md` — 备份与跨机迁移审计：只读命令集、可移植性缺口表、双机并存隔离清单、路线对比
- `references/skill-library-write-governance.md` — 技能库自动写入治理：写入来源与真开关（write_approval 治本 / pin 只挡删除 / pause 只停定时 walk）、ledger+blob 审计与还原、多 home 盲区、验收三面
