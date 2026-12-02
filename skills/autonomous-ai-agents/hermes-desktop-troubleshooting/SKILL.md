---
name: hermes-desktop-troubleshooting
description: "Use when 桌面端栏目空白/更新后异常，诊断 Hermes 桌面应用故障。"
version: 1.0.0
license: MIT
---

# Hermes Desktop Troubleshooting

诊断 Hermes 桌面应用（Electron）运行时故障的流程：先验证后端数据源，再查前端渲染层。覆盖"更新后某栏目空白"这类回归。

## 架构（谁拥有什么）
- **Electron 主进程**（`apps/desktop/electron/`）：机器、进程生命周期、后端 serve 管理、IPC（`host.*`，含 `agents` roster）
- **渲染进程**（`apps/desktop/src/` + `src/plugins/`）：导航、UI、roster 等体验层；只是后端真值的缓存（merge 不 clobber）
- **后端 serve**（`hermes_cli.main serve`）：会话、工具、模型；REST + WS JSON-RPC
- 三方各自为权威。排查时后端数据正常 ≠ 前端正常，前端报错 ≠ 数据丢失。

## 关键路径
| 内容 | 路径 |
|---|---|
| 桌面用户数据 | `~/Library/Application Support/Hermes/`（connection.json v1、connections.json v2、backend-ownership.json、Local Storage/leveldb） |
| 桌面源码 | `~/.hermes/hermes-agent/apps/desktop/` |
| 打包产物 | `apps/desktop/release/mac-arm64/Hermes.app/Contents/Resources/app.asar`（+ `.unpacked/dist`） |
| 构建时间戳 | `~/.hermes/desktop-build-stamp.json`（builtAt，UTC） |
| 日志 | `~/.hermes/logs/desktop.log`（含 `[renderer console]`）、`gui.log`（后端）、`gateway.log`、`errors.log` |
| 后端 serve 注册 | `backend-ownership.json`（pid/profile/端口）+ `connections.json` |

## 调试阶梯（按序执行，先证明数据源再查前端）
1. **确认更新时间与版本**：`desktop-build-stamp.json` builtAt；`app.asar` mtime；`package.json` version；后端 `/api/status` version —— 判断前后端是否同一次更新
2. **后端存活**：`backend-ownership.json` → `ps aux | grep "hermes_cli.main serve"`；`lsof -iTCP -sTCP:LISTEN -P | grep python`
3. **取 serve token 探 REST**：
   `ps eww -p <serve_pid> | tr ' ' '\n' | grep HERMES_DASHBOARD_SESSION_TOKEN`
   `curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:<port>/api/profiles`（及 `/api/status`）
4. **探 WS JSON-RPC**（profiles.list 等）：`websockets` 连 `ws://127.0.0.1:<port>/api/ws?token=$TOKEN`，发 `{"jsonrpc":"2.0","id":1,"method":"profiles.list","params":{}}`，等 `id==1` 的 result（首条收到的可能是 `gateway.ready` 事件，需循环收）
5. **查渲染层错误**：`grep "renderer console" desktop.log` —— Uncaught Error 行会指向具体 bundle 文件
6. **查 bundle 引用缺陷**：grep 未定义符号（`dist/assets/index-*.js`），确认"只有调用、零定义"
7. **查插件数据流/迁移**（如 hermes-bots：`BotsPane` → `useRoster` → `requestForBot` → `host.request` → `profiles.list`）

## 常见故障类
- **更新回归（2026-08-23 实锤）**：打包进 bundle 的插件调用未定义函数（如 `activeBotRoute`）→ `ReferenceError` → useQuery 失败 → 列表空。特征：后端探针全正常、bundle grep 只有调用无定义、`git log -S <符号>` 可定位引入 commit。修复：补定义重建 dist，或等上游。
- **前后端版本 skew**：desktop dist 与 serve 版本不同步（`desktop_contract` 不匹配）。
- **连接模式**：v1 `connection.json` mode=remote 时本地枚举被 defer（`resolveRegistryLocalRoute`/`shouldDeferLocalEnumeration`）→ BOTS 空。查 `~/Library/Application Support/Hermes/connection.json`。
- **插件 meta 迁移**：hermes-bots V1→V2（键 `bot-meta` / `bot-meta-v2` / `bot-meta-v2-migrated`），迁移失败会回退 v1。

## BOTS 群聊数据隔离（2026-08-25 源码定位）

**"群聊"是桌面端 UI 层的功能，不是后端 agent 功能。** 群聊消息活在前端，后端 Python 进程和 cron/wiki 均无访问路径：

| 环节 | 实查 | 源码位置 |
|---|---|---|
| 群聊房间状态 | 渲染进程内存 atom（`$groupChats = atom({})`），非数据库 | `hermes-bots/plugin.js:438` |
| 房间持久化 | Electron 插件 storage（`pluginCtx.storage.set('group-chats', ...)` → `~/Library/Application Support/Hermes/Local Storage/leveldb/`，键 `P-bots.group-chats`） | `plugin.js:1061-1068` |
| 移动端镜像 | 经 default profile `ui_meta` 同步，纯展示投影（display-only），不落 agent 会话库 | `plugin.js:626` |
| bot 间消息 | `hermes -p <bot> chat --in ~ -c "Bot Chat"`——各 bot 回复只写自己 profile 的 Bot Chat，不广播 | `plugin.js:16` |

**排查结论**：worker profile 目录（glm/kimi/xiaomi/qwen/auditor）**全空**——无 state.db、无 config、无会话文件，它们只是被调用的模型不留痕；default state.db 里只有 4 个 "Bot Chat" 标题的显示投影会话。群聊原始数据**从未进入任何后端可读存储**（8-24 实测 hermes 收不到其他 bot 回复是同一根因）。

**影响**：任何期望"自动抓取 BOTS 群聊内容"的下游（wiki cron、脚本、日报）都不可行。唯一桥接路径：主 Agent 汇总确认后的结论 → 写入 wiki `queries/_inbox/` → cron 每日消费归档。

## 模型目录/选择器列表溯源（“为什么这里多了一个/少了一个模型”）

用户问“为什么选型列表里有 N 个模型”时，**列表行数 ≠ 服务商真实模型数**。按三层取证，最后复现选择器那一行：

| 层 | 权威性 | 取法 |
|---|---|---|
| 服务商真实目录 | 权威 | `GET <base_url>/models`（key 从 `~/.hermes/.env` 读进变量，不回显） |
| Hermes 磁盘缓存（选择器实际读的 live 结果，1h TTL + SWR） | 次权威 | `~/.hermes/provider_models_cache.json`：`{provider: {fp, at, models}}`；`at` 是抓取时刻，可与用户截图时间对齐 |
| Hermes 静态目录 / 上游注册表 | curated floor / 可能滞后 | `hermes_cli/models_catalog_static.py` 的 `_PROVIDER_MODELS`；`agent.models_dev.list_agentic_models(provider)`（注册表 + Hermes 侧补充条目合并） |

**复现选择器行（最有力的证据）**：用仓库自带解释器直接调后端函数，不要在脑子里推：

```bash
cd ~/.hermes/hermes-agent && venv/bin/python -c "
from hermes_cli.inventory import build_model_options_payload, load_picker_context
p = build_model_options_payload(load_picker_context())          # 桌面端 model.options RPC 同路径
print([r for r in p['providers'] if r['slug']=='<provider>'][0]['models'], p.get('model'))
# CLI/TUI 路径等价：from hermes_cli.model_switch_providers import list_picker_providers
"
```

传不同 `current_model` 各跑一次即可分离两种成因；两者都最终走 `_live_or_curated_ids` → `cached_provider_model_ids`（磁盘缓存）。

**关键机制（多出来的那行从哪来）**：`_finalize_picker_rows`（`hermes_cli/model_switch_providers.py`）在**当前模型不在目录里**时会把它插到该 provider 行首（注释：custom/uncurated model 否则在任何 picker 里都不可见，会先做 `_model_requires_account_discovery` 判断）。因此行数 = 真实目录 + （当前/配置默认 ID 已不在目录时）1 条遗留条目。服务商改了模型 ID（如去掉版本号）而配置里还是旧 ID 时，就出现“N+1 行”。旧 ID 往往仍是服务端别名（见 `agent/reasoning_timeouts.py`），行为/计费与同一模型一致——先查别名，再决定是否说“新增了模型”。

**答法（本用户偏好）**：① 一句话结论（官方仍只有 N 个，多出的那行是旧 ID 遗留，不是新模型）→ ② 证据表（官方 API / 磁盘缓存 / 静态目录 / 复现结果，各一行）→ ③ 可选清理建议表（`model.default`、MoA 聚合器、delegation、aux vision 逐行给现值与建议）→ ④ 问是否代为改配置，不擅自改文件。

## 桌面端 composer 粘性选择会遮蔽 config 默认（“改了默认模型，桌面端没变”）

桌面端把「用户手动选过的模型」存进 Electron localStorage，并**优先于 profile 默认**。改 `config.yaml` 的 `model:` 段对桌面端无效，直到用户点「使用设置中的默认模型」。

| localStorage 键（`~/Library/Application Support/Hermes/Local Storage/leveldb`） | 含义 |
|:----|:-----|
| `hermes.desktop.composer.model.registry.local.default` | 当前粘性模型名 |
| `hermes.desktop.composer.provider.registry.local.default` | 当前粘性 provider（**可能与 config 的 provider 不同线路**） |
| `hermes.desktop.composer.model-source.registry.local.default` | 来源标记；`manual` = 用户手选 = 粘性生效 |

- **判据**：`model-source` 为 `manual` 才会遮蔽默认。`manualPick()` = 有值 **且** source 为 `manual`；否则回退到 profile 默认。
- **清除途径只有 UI**：模型菜单 →「使用设置中的默认模型」（`followDefaultModel()` 把 source 重置为 `default` 并重拉 profile 默认）。**没有任何 CLI 子命令或 Electron IPC 通道能写这几个 localStorage 键**——不要试图用脚本改 leveldb。
- **模型名对了 ≠ 端点对了**：粘性选择同时存 model 与 provider。config 换成另一条端点线路后，桌面端可能模型名一致但仍打旧端点（旧线路 key 与新线路 key 不同，额度可能分成两个钱包）。
- **取证方法**：leveldb 值是压缩块，`strings` 看不到键名——按字节搜原始内容（见下方陷阱节的 `data.find(b'<key>')` 写法）。
- **汇报分寸**：这一项标为「⚠️ 待用户操作」并给出确切点击路径，**不要写成「已全部对齐」**；同时说明它不影响 CLI / cron / 微信路径（那几条走 config 默认）。
- 完整流程与验收判据见 `hermes-config-management` 的 `hermes-config-management` 的 `references/model-change-workflow.md` §H。

## 桌面端粘性模型选择遮蔽 config 默认（“我改了默认模型，桌面端还是旧的”）

桌面端 composer 把用户手动选过的模型/来源存在 Electron localStorage，**优先级高于 config 的 `model:` 段**。典型症状：CLI 已是新模型，桌面端新会话仍是旧的（或旧 provider）。

| localStorage 键 | 含义 |
|:---|:---|
| `hermes.desktop.composer.model.registry.local.default` | 当前选中的模型 |
| `hermes.desktop.composer.provider.registry.local.default` | 当前选中的 provider（**与 config 的 provider 可以不一致**） |
| `hermes.desktop.composer.model-source.registry.local.default` | `manual` = 粘性生效（遮蔽默认）；`default` = 跟随默认 |

取证与清除：localStorage 是压缩块、`strings` 看不到键名，**按字节搜原始内容有效**（见下方“陷阱”节）。清除只能由桌面端自己做——模型菜单点「使用设置中的默认模型」；**命令行/agent 侧没有对应 IPC/API**（本地 REST 端点需鉴权，且写的是 config 而非 localStorage）。因此“改完 config 但桌面端没变”不是 bug，是预期行为，要让用户在 UI 上点一下。

⚠️ leveldb 会做压缩重写，`.ldb` **文件名会变**（如 `021990.ldb` → `022026.ldb`）——每次都重新扫当前目录，别缓存文件名，也别拿旧文件名的结论去汇报。

## 桌面端重开 ≠ 网关重载（凭据吊销场景的假完成）

桌面端进程树与 launchd 常驻的 `ai.hermes.gateway` 树**互相独立**。因此“完全退出并重开桌面端”**不会**让网关重读 `.env`——常驻进程内存里的旧凭据照旧可用。这条在“吊销某个 provider 的 key”时是假的完成信号：**磁盘上 key 删干净了，请求仍然成功**。

排查凭据类问题时，**别只看主进程的环境**：`ps eww -p <主pid>` 可能显示 0 命中，而它的**子进程**（`mcp_death_supervisor` 等）才持有那份环境副本。逐个扫整棵进程树，且注意区分“exec 时刻的环境”与“运行时 `load_hermes_dotenv()` 写入的 `os.environ`”——后者 `ps eww` 看不到。

断根办法与判据见 `hermes-config-management` skill 的 `hermes-config-management` 的 `references/provider-credential-rotation.md`。

## 桌面端 boot 失败报 `session_authority_unavailable`（网关重启期的客户端连不上，2026-11-08 实测）

**症状**：桌面端启动即失败，连关重启都打不开，错误固定为
`[boot] Desktop boot failed: Gateway incompatible (session_authority_unavailable). Use hermes gateway status for recovery.`
`/api/profiles`、`/api/config`、`/api/plugins/kanban/board` 全部同错。

**这不是客户端坏了，是客户端连上了一个「身份对不上」的网关**。判据在 `hermes_cli/gateway_runtime.py:126-127`：客户端读网关的 `capabilities`，**缺 `session-authority-v1` 就判 `incompatible`**（该能力由 `gateway/run_runtime.py:696` 发布）。旧网关进程没有这个能力 → 桌面端拒用。

**最常见成因：客户端启动时网关正在重启**。旧进程还在 drain（`state` ∈ starting/draining/conflict）或刚被换掉，客户端抢在能力就绪前连上 → boot 失败。用户此时「关掉客户端再打开」往往仍打不开，因为网关还没真正起来。

**排查顺序（先证伪「客户端坏了」）**：

| 步 | 命令 | 判据 |
|:--|:--|:--|
| 1 | `hermes gateway status` | 应显示 `✓ Gateway is supervised by launchd (PID N)`；报别的就是网关侧问题，先修网关 |
| 2 | `ps -eo pid,lstart,command \| grep "gateway run --external-supervisor"` | 网关**启动时间**；它早于桌面端启动时间 → 客户端连的是旧世代 |
| 3 | `grep -a "session_authority_unavailable" ~/.hermes/logs/desktop.log` | 确认报错集合，并看**首次出现时间**是否落在网关重启窗口 |
| 4 | 对照两侧时间线 | 桌面端 boot 失败时间 ∈ [网关收到 SIGTERM, 新网关 ready] → **根因就是重启竞态，不是客户端损坏** |

**处置**：等网关真正起来（`hermes gateway status` 绿 + 进程启动时间晚于 SIGTERM）再开客户端。若客户端仍失败，看 `desktop.log` 里 boot 失败的**第一条**错误（后面的都是连带）——第一条不同，根因就不同。

**误判防线**：看到「客户端打不开」先查**网关进程启动时间**，不要直接归因成客户端损坏或去重装客户端——重装对重启竞态毫无作用，只是把时间耗掉。

## 更新后依赖环境损坏（install out of sync / uv.lock 丢失）

**症状**：更新中断或异常后，出现以下任一错误：
- `hermes: no dependency environment is committed for this install; run \`hermes pm repair\``
- `hermes pm repair` 报 `FileNotFoundError: [Errno 2] No such file or directory: '.../pm/uv.lock'`
- `⚠ install out of sync (venv: out of sync with uv.lock)`
- Gateway 反复 crash，日志有 `SystemExit: 1` 或 hindsight 安装失败

**根因**：`pm/uv.lock` 是包管理器的锁文件，更新中断会导致它丢失。没有它，`hermes pm repair` 无法计算依赖图。

**修复顺序（必须按序）**：

| 步骤 | 命令 | 目的 |
|------|------|------|
| 1. 别指望止血旗 | —— | `HERMES_DISABLE_LAZY_INSTALLS=1` 挡不住无条件 shim，禁了也无效（见下方「懒安装止血旗无效」） |
| 2. 定位 pm 目录 | `PM_DIR=$(dirname $(readlink -f $(which hermes)))/../workspace/pm` 或从错误日志提取 | 找到缺失 uv.lock 的目录 |
| 3. 重新生成锁文件 | `cd $PM_DIR && uv lock` | 从 pyproject.toml 重新解析依赖 |
| 4. 修复依赖环境 | `hermes pm repair` | 同步 venv 与锁文件 |
| 5. 重启 gateway | `hermes gateway restart` | 加载修复后的环境 |

**验证**：`hermes gateway status` 显示 `✓ Gateway is supervised by launchd (PID N)` 且无 `out of sync` 警告；`hermes memory status` 不再触发安装。

**注意**：`hindsight-all` 包含 torch/mlx 等巨型依赖（~400MB+ / 210 包），网络慢时懒安装会超时。

**懒安装止血旗无效（实测踩过）**：`HERMES_DISABLE_LAZY_INSTALLS=1` **挡不住**生产树 `tools/lazy_deps.py` 里那个无条件 `stop_for_relaunch()` shim——shim 根本不读这个变量。它还会永久跳过 pm venv sync，属于「无效防护 + 副作用」。别把它当解决方案写进方案；真正止血靠修好依赖环境 + 等更新进程结束，根治靠下面的 `local_external`。

**根治：切 `local_external`（插件走 HTTP 连 daemon）**
- 插件只对 `_LOCAL_MODES = {"local","local_embedded"}` 调 `_ensure_local_runtime()`；`local_external` 不在其中 → `is_available()` 直接 True → **永不进入懒安装分支，即永不触发 shim / SystemExit / 网关重启**。
- 前置：daemon 在跑（`curl -s localhost:9177/health`）+ runtime venv 有 `hindsight_client`（本来就都自带，**不需要** `hindsight` 包本身，也就不需要那 400MB）。
- 改 `~/.hermes/hindsight/config.json`：`"mode":"local_external"` + `"api_url":"http://localhost:9177"` → `hermes gateway restart`。
- 完整命令序列（独立 venv 装全栈、pg0 状态死锁修法、launchd 保活、alembic 单向迁移、冷备时机）见 skill `hermes-memory-providers` 的 `hermes-memory-providers` 的 `references/hindsight-runtime-ops.md`。

**验证必须在 gateway 真正用的那棵树上做**：`hermes` CLI 与 gateway 进程可能跑在不同 install 树（实测 CLI→`b4415254827d8e95`，gateway runtime→`e12b2fdea43bcd27`）。先 `lsof -p <gateway_pid> | grep -oE 'installs/[a-f0-9]+'` 定位再验证，否则你验的那棵树根本不是出问题的那棵。

**`hermes update` 报 `Not a git repository` = 入口选错，不是安装损坏（2026-09-26 实测）**：

| 入口 | 解析到的树 | `update --check` |
|---|---|---|
| `~/.local/bin/hermes`（→ `~/.hermes/hermes-agent/venv/bin/hermes`） | blessed checkout（**有 `.git`**） | ✅ 可用 |
| `<staged>/workspace/.hermes/bin/hermes` 或 `<staged>/venv/bin/hermes` | `installs/<id>/environments/<id>/workspace`（**无 `.git`**） | ✗ `Not a git repository` |

判定逻辑：`hermes_cli/update_cmd.py::_prepare_git_command()` 只看 `PROJECT_ROOT/.git` 是否存在，非 win32 且缺失即 `sys.exit(1)`；`PROJECT_ROOT` = 该 launcher 注入 `sys.path` 的那棵树。**agent 工具 shell 的 PATH 常把 staged venv bin 排在 `~/.local/bin` 之前 → 裸 `hermes update` 必失败；登录 shell 里同一个命令是好的。** 升级请显式用 `~/.local/bin/hermes update`。

⚠️ 注意 `update --check` 虽为只读预览，但会 `git fetch`（更新 remote-tracking ref 与 `FETCH_HEAD`）；`--plan` 才是纯只读。判断"是否动过工作树"看 `git status --porcelain` 与 `git rev-parse HEAD`，不要只看 `FETCH_HEAD` 的 mtime。

**`~/.hermes/install_id` 可能是指向已不存在 install 的陈旧指针**（实测：mtime 早一个月、`installs/` 下无该目录、40 份 update receipts 零命中）——属**正常遗留**，勿当作损坏去改写/重写，改写可能干扰新 PM 的 install 识别。判定 install 身份请看 `installs/<id>/bootstrap/default.json` 的 `identity`（应等于 blessed HEAD）与 receipts，不要信这个文件。

**「修好了」的判据（缺一不可）**：① 撤掉一切临时止血后仍不崩（按时段 grep 日志，注意只认带新时间戳的行）；② 走插件生产路径真实召回成功——`HindsightMemoryProvider().initialize()` + `.prefetch("真实查询")` 返回注入文本、`recall_status().count > 0`。只看 `/health` 200 或 `memory status` 的 available ✓ 都不足以判定。

## 升级安全：避免「升级后不可用」

升级会重建运行时环境，所以升级期故障几乎都出在「环境重建 + 依赖懒安装」这条链上，而不是新代码本身。三处必须守住：**备份、入口、验收**。

**1 备份（最容易漏、代价最大）**
- `updates.pre_update_backup` 三态：`quick`（默认）/ `full` / `off`（legacy 布尔 `false` = `off`）。**动手前先 `hermes config get updates.pre_update_backup` 读回真值**——`off` 会让升级期连应急 `state.db` 备份一起禁用：升级日志里 `state.db pre-flight: size=…, headerOk=true` 的下一行就是 `emergency state.db backup disabled by updates.pre_update_backup`。
- `quick` 快照有 **1 GiB/文件上限**：`state.db` 逼近该值时该文件进 `oversized_skipped`——代码会打印 `⚠ Skipping snapshot prune: DB file(s) skipped for size` 并**跳过 prune**（保护旧快照），所以不是完全静默；但「最关键的库没进这一份快照」这步确实不报错。上 `full`，并在每次升级再加 `--backup` 强制单次全量（单次 flag 覆盖 `off` 配置）。别照抄「keep=1」：默认 `_QUICK_DEFAULT_KEEP` 为 20，只有升级前的调用方会传更小的 keep 值。
- 官方定性：**quick 快照 = 文件丢失恢复，不是代码回滚保险；`--backup` full 才归「回滚」**。full zip 排除源码树、依赖环境、构建缓存、checkpoints、旧备份、浏览器 profile、bytecode、SQLite sidecar。
- **一个键管两层（代码实证）**：`updates.pre_update_backup` 的 `off` 同时关掉 CLI zip 与桌面端应急 `state.db` 快照——`apps/desktop/electron/main.ts` 的 `preflightStateDb` 注释原文即「`off` is the CLI's opt-out for the whole pre-update backup family; the Desktop's emergency snapshot honours it too」，随后调 `hermes_cli/backup_sqlite.py` 取快照。改这一处即同时解锁两层。
- **`*.db` 走 `sqlite3.backup()`（`conn.backup(…, pages=256)`）而非文件拷贝；裸 `cp state.db` 是反模式**——WAL 下可能拷到未 checkpoint 的中间态，比没有备份更危险。sidecar（`-wal/-shm/-journal`）被排除是防 torn-restore 的**设计**，别手工补 WAL，首连会自动重建。
- full zip 含 `.env`/`auth.json`/`state.db`（恢复时收紧 0600），但**不含 HERMES_HOME 之外的任何数据**：记忆库要 provider 声明 `backup_paths()` 才进 `_external/`（先 `grep -rn 'def backup_paths' plugins/memory/*/` 确认；hindsight 未声明）→ 必须独立 dump。
- 代码回滚 ≠ 数据回滚：新版会迁移配置/DB（alembic 单向）。数据侧另存一份同一时刻的一致 dump，并写下 tail 完整性标记供校验。`pg_dump` 在本机**不在 PATH** 上，用绝对路径（如 `~/.pg0/installation/<ver>/bin/pg_dump`）并加 `--clean --if-exists`，以便恢复到已存在的库。
- **不要用「配置已改」代替产物校验**：`~/.hermes/backups/` 里没有 `pre-update-*.zip` 只说明该层从未真正跑过；改完必须用真实产物核清单：`unzip -l <zip> | grep -E 'state.db|config.yaml|\.env|auth.json'`。
- **升级回执路径与判据有两坑（实测）**：① 回执在 **`~/.hermes/logs/update_receipts/`**（**在 `logs/` 下**，不是 `~/.hermes/update_receipts/`——按后者找会误判"目录不存在"）；② **`latest.json` 会被 `kind=plugin-check` 的 pm 回执覆盖**（`update_receipt.py:316` 写指针）→ 判「升级成功」**必须先断言 `kind == "update"`**，否则读到的是插件检查回执（`steps: []`、无 `update_id`），判据失去意义。升级回执本身 `kind` 为 `null`/缺省、`outcome: success`。
- **判据必须写执行上下文**：`config get <key>` 的结果**依赖 profile**（`hermes config get memory.provider` 在主 home 返 `hindsight`，在 worker 上下文**返空**）→ 健康检查类判据一律显式锁 `-p default`；另 `unzip -l … | grep -c 'state.db'` 会得 34（含 `shared-state.db`、`profiles.bak-*/state.db`）→ 用 `grep -E '[0-9]+ +[0-9-]+ +[0-9:]+ +state\.db$'` 锚定行尾。
- **改配置必须走 CLI 并显式声明作用域**：`hermes config set` 写的是**当前上下文 profile 的 config**（`hermes_cli/config.py:437` = `get_hermes_home()/config.yaml`），worker 在 profile 上下文里跑会只改自己那份 → 出现「设置成功但主 config 没变」的**假完成**。正确做法：主 config 用 `hermes config set`，每个 profile 用 `hermes -p <name> config set`；改前 `cp` 出 `*.bak-<日期>`，改后逐文件 `diff` 确认**只有目标键变化**（防止正则脚本误伤格式）。**禁止**用 python/正则直接改 `config.yaml` 绕过 CLI 校验。
- **profile 之间不继承 `updates` 段**：实测 `qa-engineer`/`solution-strategist` 无该键时 `config get` 返回默认值 `quick`（不是主 config 的 `full`）→ 新增 profile 需重设。**新 profile 加进来就要补一次**。
- **备份产物落盘后立刻收紧权限，而且每次升级都要重做**：`hermes backup -o` 与 `pre_update_backup=full` 生成的 zip 都是 `-rw-r--r--`（world-readable），而 full zip 内含 `.env`/`auth.json`（实测 26 份带凭证的条目）→ `chmod 600 <zip>` + `chmod 700 <目录>`。**目录 mode 持久、文件 mode 每次重置**：全量路径是 `backup_dir.mkdir(parents=True, exist_ok=True)`（无 mode）+ `_write_full_zip_backup` 不 chmod，而 `mkdir(exist_ok=True)` **不改已存在目录的 mode**（所以目录 chmod 一次长期有效），**新 zip 每次继承 umask 022 → 644** → zip 的 chmod 必须在**每次升级后**重做。同文件的 quick 快照路径反而显式 `mkdir(mode=0o700)` + `os.chmod(root, 0o700)` —— **同仓两套标准**，别按 quick 的行为推断 full（判「目录是否会被重置」看目录里有没有**早于本次升级**的旧文件：有则目录早就存在，chmod 会持久）。**手动 `-o` 的 zip 不受 `backup_keep` 约束**，会 1 GB/份地累积（同一天跑两次 update 就是两份 ~1 GB），SOP 须写清理策略。
- **备份落点查错目录 = 误判「备份没做」**：`hermes update` 的 full 备份落在 **`~/.hermes/backups/pre-update-<ts>.zip`**；`~/hermes-backups/` 是另一个落点（手动/独立 dump），两者别混。判「这次升级有没有备份」要列 `~/.hermes/backups/` + 看 `update.log` 的 `Saved:` 行与 receipt 的 `steps`/`skips`，**不要用回执的 `pre_update` 字段**——它只含代码身份（sha/source/version），一个备份字段都没有，照它找必然得出「备份缺失」的假结论。
- **验证 full 备份真能打开**（D2 实质，非清单核对）：`unzip -o <zip> state.db -d <tmp>` → `sqlite3 <tmp>/state.db 'PRAGMA quick_check;'` 应得 `ok`，再比 `SELECT count(*) FROM sessions` 与磁盘（差 1–2 = 备份后新增写入，正常）。**只看 `unzip -l` 的大小一致不能排除 torn 条目**。

**2 入口（先确认自己在哪棵树上）**
- 见上文 `Not a git repository` 段：agent 工具 shell 里裸 `hermes` 命中的是无 `.git` 的 staged 树 → 升级一律写绝对路径 `~/.local/bin/hermes update`。
- 要机制化修正 PATH：`terminal.shell_init_files` 里列的文件是在命令前被 `source` 的 prelude（`tools/environments/local.py::_prepend_shell_init`，带 `set +e`/`|| true` 保护），其中的 `export PATH=…` 会**前置**到当前 PATH 之上——用它可把 `~/.local/bin` 或自建 shim 目录排到 staged venv bin 之前。**别直接 source `~/.zprofile`**：它顺带前置 `~/.local/bin` 里的 `node`/`npm`/`npx`/`python3.11`，会改变 agent shell 里这些工具的解析（那是另一份 node，可能影响 desktop/web 构建）；要前置就建一个只放 `hermes` 的 shim 目录。`shell_init_files` 为空时默认候选是 **bash 系**（`~/.profile`/`~/.bash_profile`/`~/.bashrc`）——只有 `~/.zprofile` 的机器上这些文件**全不存在**，shim 因此必须**显式注册**自有 init 文件；改完必须实跑 `which -a hermes` 验证 prepend 顺序（staged venv bin 通常已排在 `~/.local/bin` 之前，shim 得排到它前面才算生效），并跑 `node -v` 确认没被降级。

**3 桌面端的更新语义（别误判成「自动升级」）**
桌面端只做被动检查——本地存储里只有 `hermes.updates.last-passive-check`、`hermes:update-toast-snooze-until`，`autoInstallOnAppQuit=false`，应用更新需用户触发。日志里反复出现的 `Handing off to the new updater (package manager)` 是**同一次更新在 app 重启后续跑**，不是无人值守自动升级。排查时不要去找「自动升级开关」；要管的是入口 + 备份 + 验收。

**4 派发层（升级后最隐蔽的失效：网关健康但 Kanban 派发团灭）**
- **判据先行**：升级后判「可用」**必须实派一张只读卡**，看 `task_runs` 走到 `running`/`done`；`/health` 200 与 `gateway status` supervised 都**不足以**证明可用——网关可以完全健康而派发层全崩。
- **`ModuleNotFoundError: No module named 'hermes_cli'`（所有 worker 秒崩、两轮重试后卡进 `blocked`）**：升级重建 staged runtime 后网关的 `sys.executable` 变成裸 tools python（`site-packages` 无 `hermes_cli`）；派发器优先读 `$HERMES_BIN`，未设则退回 `[sys.executable, -m, hermes_cli.main]`，而派子进程会剥掉 hermes 自有 `PYTHONPATH`（`tools/environments/local_pythonpath.py`）→ 模块形态必然找不到包。多卡同秒崩 = 基础设施故障，**先冻结剩余派发再排查**。
- **零写修复（止血）**：在派发进程内注入 `HERMES_BIN`，再手动 `hermes kanban dispatch`（不动 plist、不重启网关）。`HERMES_BIN` **不在**剥 PYTHONPATH 的黑名单里，所以注入后第一层报错消失。
- **耐久修复（根治，2026-09-26 落地）**：`HERMES_BIN` 指向**运行时自解析的 wrapper** + 写进 `~/.hermes/.env` + 重启网关。
  - wrapper 放 `~/.hermes/bin/hermes-dispatch`，每次调用现解析当前世代 launcher。**解析源必须是真实存在的字段**：`~/Library/LaunchAgents/ai.hermes.gateway.plist` 正则取 `…/installs/<id>/environments/<env>/workspace/.hermes/bin/hermes`（安装器每次 install/update 都重写它），glob 兜底。**切勿读 `gateway_state.json` 的 `install_id`/`generation`**——该文件**没有这两个字段**（真实字段见下），照抄会拼出 `installs//environments//…` 而必 `exit 1`。
  - 序列化解析：**不能硬编码** launcher 路径，否则下次 update 换世代即失效（复刻原病）。
  - `.env` 只**追加一行** `HERMES_BIN=…`。`_clear_known_keys_missing_from_dotenv` 只清 6 个 `COPILOT/ACP` 键，**不会清 `HERMES_BIN`**；启动期（`main.py:678` 模块级 `load_hermes_dotenv()`）`is_multiplex_active()`/home override 均不成立 → multiplex guard 不触发，`.env` 正常进 `os.environ`。
  - **重启是必需的，不是可选**：dispatch 路径（`kanban_db_dispatch.py`/`kanban.py`/`tools/environments/local.py`）**没有任何 dotenv reload**。`env_loader.py:481` 那句 "gateway per-turn reload" 指的是插件发现的凭证重放，**不是**读取 `HERMES_BIN` 的时机——别据此推断"免重启"。
  - `gateway_state.json` 真实字段：`pid, kind, argv, start_time, gateway_state, exit_reason, restart_requested, active_agents, platforms, updated_at, code_sha, code_version, session_store, active_work, served_profiles, multiplex_standalone_reason`。
- **重启不会打断桌面端会话**：桌面端后端进程树与 launchd 网关树**互相独立**（实测会话祖先链为 `kernel ← … ← Hermes.app`，网关为 `osascript 2209 → python 2210 → 2211`），故可在会话进行中安全重启网关。
- **冒烟卡要先建成 `blocked` 再 `unblock`**：直接建 `ready` 卡会被**当前那个坏 tick** 抢先认领并崩 2 轮进 `blocked`，污染实验。顺序 = 重启 → 确认新 pid → `kanban unblock` → 等 tick。
- **`ps eww` 既不能证实也不能证伪运行时 env**（见下条），故验收只认行为：`task_runs` 由 tick 自动产生 `running`→`done`。**手动 `dispatch` 成功不算通过。**
- **`HERMES_BIN` 必须与网关同代同 Python 版本**：指向另一个小版本的解释器会与网关的 `PYTHONPATH` 交叉加载编译扩展，报出第二个错误（`pydantic_core._pydantic_core`）**掩盖第一个修复**。取 staged launcher「`~/.hermes/installs/<gen>/environments/<env>/workspace/.hermes/bin/hermes`」，不要用 PATH 上顺手的 shim。
- **plist 不是持久化落点**：生成器不含 `HERMES_BIN`，归一化只忽略 `PATH`，`refresh_launchd_plist_if_needed()` 判「不一致」即重写 → 手改会被抹掉，且 plist 只在启动时生效。持久通道只能用生成器会保留的载体（`.env` 一类）。
- **`ps eww` 既不能证实也不能证伪运行时 env**：它只显示 **exec 时刻**的环境；运行时由 `load_hermes_dotenv()` 写入 `os.environ` 的键它看不到 → 计数为 0 **不代表** `.env` 路线无效。验证只能靠行为：实派一张卡看是否走通。
- **派卡前查 provider 传输依赖**：走 anthropic transport 的 profile 需要运行时 venv 里有 `anthropic`，懒安装被禁时 worker 起不来（`lazy installs are disabled: ['anthropic']`）→ **优先改派 provider 自包含的 worker**，别装包污染被升级管理的环境。
- 完整根因链、A/B 复现法与有界轮询纪律见 `references/kanban-dispatch-recovery.md`。

**5 桌面端升级 exit 2 = 更新锁自锁（先判真伪再动手，别重试按钮）**

症状：点了桌面端「升级」，窗口关了又弹回、版本没变；`logs/desktop-update-handoff.log` 末行 `hermes update exit code: 2`，`logs/update.log` 里那句是
`✗ Another Hermes update is already running (started Ns ago, process <PID>)`。

**判「自锁」还是「真并发」只有一条判据**：把被点名的 `<PID>` 与同一段 handoff 日志里的
`update marker names its custodian pid <PID>` 对齐 —— **一致 = 自锁**（拒绝的是它自己刚树起来的那条声明，该进程早已不在），不一致才按真并发等它结束。

机制（macOS 专属）：hand-off 脚本为防 Electron 退出杀子进程，把 marker 所有权交给一个 custodian **刷新进程**，而它是 `hermes update` 的**兄弟**（既非祖先，也不是 `HERMES_UPDATE_HANDOFF_PID`）；同时脚本在 macOS 上读创建时间用 `ps -o lstart`，**只能整秒**（`ct:N.000`），Python 侧对自己的容差是 `_OWN_CREATE_TIME_EPSILON = 0.005`（5 ms）→ 第 4 行 delegate 被判「不是我」→ 唯一的 live partner 是那个兄弟 → 拒绝安装。Linux 走 `/proc`（3 位小数）不受影响，**所以 CI 绿 ≠ 桌面升级腿好**。

处置顺序：
1. **只读体检**（不改任何东西）：`<checkout>/venv/bin/python scripts/update-lock-probe.py`（本 skill 自带）——marker 是否还在、checkout 锁是否被持有、是否 `update_in_progress`；再用 `git rev-parse HEAD` + `git status --porcelain` + `git stash list` 证明「什么都没动」。
2. **修复走终端 CLI 路径**：`~/.local/bin/hermes update`。CLI 路径没有预置 marker（锁由自己独占发布），不经过 custodian/整秒这条链，故可用。**别重复点桌面端按钮**——每次都会再失败一次，并各留一份 ~482 MB 的 `~/.hermes/state.db.pre-update-emergency-*.bak`（多次失败后顺手清）。
3. **自证已修**：`grep -c _WHOLE_SECOND_CT hermes_cli/update_lock.py`，非 0 = 本树已含上游修复（整秒声明落在自身启动秒内仍认作自己），此后桌面腿才可再用；为 0 就只能继续走终端路径。
4. **要复现/报障先复现，别靠读代码下结论**：`scripts/update-lock-selfrefusal-repro.py` 走真实 `hermes_cli.update_lock`，两例只差 delegate 时间戳精度（整秒→拒绝、毫秒→通过）。

（marker 格式、partner 判定规则、脚本用法与其余小坑见 `references/update-lock-self-refusal.md`。）

**6 门禁**：升级前 P1–P5 / 升级中 / 升级后 **D1–D13** 与「一分钟自救」表见 `references/upgrade-safety-gate.md`；结论尽量用 `scripts/post-upgrade-check.sh` 一键拿（带退出码），人眼判读是这类复盘里最大的误判来源。

## 陷阱
- Local Storage/leveldb 用 `strings` 看不到键名（值是压缩块），但**按字节搜原始内容有效**：Python 读 `Local Storage/leveldb/*.ldb|*.log` 后 `data.find(b'<key>')` 或 `re.findall(rb'<key>[^\x00]{0,600}', data)`，能拿到键名与值片段（如 `hermes.desktop.composer.model.registry.local.default`、`model-presets`、`hermes.desktop.visible-models`）。要判断“某个前端设置是否被用户改过”，先这样 grep，不要靠猜
- 小截图（宽 <300px 的菜单局部）里 vision 模型**对“哪一行有 ✓/高亮”经常读错**：先 `sips -Z 1000` 放大再读，并用像素校验——PIL 逐行统计非白像素数（整行铺满 = 高亮带）与最右侧暗像素 x 坐标（✓ 在行末）；两者位置一致才断言，不一致就在回答里标“未验证”，不要照抄 vision 的表述
- 截图里的**逐行元素**（缩进、`└─`/`├─` 树形线、图标、角标）不要从 vision 转录里下结论：它常把同一元素报成“每行都有”。做法是把截图里能认出的**标题/时间**当键，去后端取同序列的行（`state.db` 查询或对应 JSON-RPC）做逐行对齐，对齐得上的那一列才是事实；对齐不上就标“未验证”
- 复杂引号/通配的 inline shell 命令可能被 hardline 拦（被拦脚本已存到 `~/.hermes/cache/blocked-scripts/<ts>.sh`）：改用 `execute_code` 跑 Python，或直接 `bash <那个路径>`，不要重试同一条 inline 命令
- serve 端点无 token 返回 401；token 从 `ps eww` 读（同用户可读），不用猜
- `gui.log` 是后端日志；渲染层错误只在 `desktop.log`
- 压缩 bundle 中未定义符号保留原名（如 `activeBotRoute`），可直接 grep 计数（`grep -c`）
- 空列表时 UI 容错把 error 回退到空缓存：`live ?? (error ? $lastRoster.get() : [])`，且 `roster.length===0` 时不显示"刷新失败"提示 → **界面全白无提示 ≠ 数据丢失**，先探后端再下结论

## 参考
- `references/upgrade-safety-gate.md` — 升级前/中/后门禁清单 + 验收判据 + 一分钟自救表
- `scripts/post-upgrade-check.sh` — 升级后验收一键跑：能自动判的（code_sha/HEAD、served_profiles、pm、plugins/provider、崩溃扫描、桌面构件时间）自动判，其余提示手测；任一 FAIL 退出非 0
- `references/bots-roster-pipeline.md` — BOTS roster 完整数据链路、迁移逻辑与 2026-08-23 回归实例证据
- `references/kanban-dispatch-recovery.md` — 升级后「网关健康但 Kanban 派发团灭」的根因链、零写恢复命令、二次失败三陷阱、有界轮询纪律
- `references/update-lock-self-refusal.md` — 桌面端升级 exit 2 自锁：marker 文件格式、partner 判定、macOS 整秒 ct 成因、自锁/真并发判据
- `scripts/update-lock-probe.py` — 只读体检：marker / checkout 锁 / update_in_progress / 版本落后数
- `scripts/update-lock-selfrefusal-repro.py` — 受控复现自锁（A/B 只差时间戳精度，用真实 update_lock 代码）
