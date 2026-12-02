# 派发层恢复：升级后「网关健康但 Kanban 派发团灭」

适用：managed source checkout 上 `hermes update` 重建 staged runtime 之后，Kanban worker 全部秒崩。此故障**不影响**网关自身：`/health` 200、`hermes gateway status` supervised、会话正常，因此常规健康检查全绿——必须靠**实派一张卡**才能发现。

## 症状与定位

| 观察 | 位置 | 判读 |
|---|---|---|
| `ModuleNotFoundError: No module named 'hermes_cli'`（worker 启动即退） | `~/.hermes/kanban/logs/<task_id>.log` | 派发层入口解析错，不是卡本身的问题 |
| `task_runs` 同秒 `spawned → claimed → crashed`，重试两轮后 `blocked` | `~/.hermes/kanban.db` | 多卡同时崩 = 基础设施故障；单卡崩才是任务问题 |
| 最后一次成功 run 是很久以前 | `SELECT MAX(started_at) FROM task_runs WHERE status='completed'` | 给出「从哪一刻起坏了」的时间锚 |

多卡在同秒崩、且跨不同 assignee 时，**先冻结剩余派发**再排查——否则后续卡会持续烧在已知错误的路径上。

## 根因链（四段，逐段可验）

1. 派发器解析 argv 时**优先读 `$HERMES_BIN`**，未设则退回模块形态 `[sys.executable, '-m', 'hermes_cli.main']`（`hermes_cli/kanban_db_dispatch.py` argv 解析段）。
2. 升级重建 staged runtime 后，网关的 `sys.executable` 是**裸 tools python**，其 `site-packages` 里没有 `hermes_cli`（`ls …/site-packages/hermes_cli` → No such file）。
3. 派子进程时会**剥掉 hermes 自有 `PYTHONPATH`**（`tools/environments/local_pythonpath.py::_strip_hermes_owned_pythonpath`）。
4. 1+2+3 → 模块形态 + 无 `PYTHONPATH` + site-packages 无包 = `ModuleNotFoundError`。

**A/B 复现（不用猜，两条命令定论）**：同一个解释器，不设 `PYTHONPATH` 跑一次 → 报 `ModuleNotFoundError`；带上 hermes 的 `PYTHONPATH` 再跑一次 → 正常打印（如 `OpenAI SDK: <ver>`）。两次结果相反即坐实是环境解析问题。

## 零写恢复（不动 plist、不重启网关）

```bash
# 1. 取与网关同代同 Python 版本的 staged launcher
ls -d ~/.hermes/installs/*/environments/*/workspace/.hermes/bin/hermes | head -1

# 2. 在派发进程内注入（仅影响本进程，不落盘）
export HERMES_BIN=<上一步的路径>

# 3. 先解 blocked，再手动派发（绕过网关 tick）
~/.hermes/hermes-agent/venv/bin/hermes kanban unblock <ids> --reason "dispatcher env fix"
~/.hermes/hermes-agent/venv/bin/hermes kanban dispatch --max 5 --json
```

**验收**：worker 日志出现真实推理行（如 `Query: work kanban task <id>`），`task_runs` 进入 `running` → `done`，附件落 `~/.hermes/kanban/attachments/<task_id>/`。只看到进程起来不算。

## 三个会二次失败的陷阱

**1. `HERMES_BIN` 指向不同 Python 小版本 → 报第二个错，掩盖第一个修复**

改成 `~/.local/bin/hermes`（py3.11）后，会报 `Failed to initialize OpenAI client: No module named 'pydantic_core._pydantic_core'`。机制：py3.11 解释器 + `PYTHONPATH` 里的 py3.14 `site-packages` → 加载到另一版本的编译扩展。
**规则：`HERMES_BIN` 必须与网关同代同 Python 版本**（staged launcher），不要用 PATH 上顺手的那个 shim。所谓「换个 shim 就好」的一致建议可以是集体错误——以 A/B 实测为准。

**2. plist 不是持久化落点**

plist 生成器**不含** `HERMES_BIN`，归一化比较只忽略 `PATH`；`refresh_launchd_plist_if_needed()` 在 install/start/restart 时发现「与生成形态不一致」就重写。**手改 plist 会在下次刷新时被抹掉**，且 plist 只在启动时生效，改完不重启也不起作用。持久通道只能用生成器会保留的载体（`.env` 一类）。

**3. `ps eww` 既不能证实也不能证伪运行时 env**

`ps eww -p <pid>` 只显示**进程 exec 时刻**的环境。运行时由 `load_hermes_dotenv()` 之类写入 `os.environ` 的键它看不到 → **不能用它判定 `.env` 路线无效**。验证只能靠行为：实派一张卡看是否走通。同理，`HERMES_BIN` 计数为 0 只说明「不是启动时注入的」，不说明派发一定失败。

## 派卡前的 provider 传输依赖检查

worker profile 的 provider 若走 anthropic transport（如某些 minimax 端点），需要该 profile 运行时 venv 里有 `anthropic` 包；懒安装被禁时 `pm status` 会直接拒绝：`lazy installs are disabled: ['anthropic']` → worker 起不来。
**优先改派一个 provider 自包含的 worker**（先 `pm status` 确认可用），而不是临时装包——装包会污染被升级管理的环境。

## 等待期纪律（有界轮询，防误判卡死）

轮询异步 worker 时固定三条，避免「其实在跑却被判卡死」或「无界空等」：

1. **固定间隔 + 硬迭代上限**（如 30s × 9 轮），到顶就汇报现状。
2. **出现终态立即退出**：`task_runs.status ∈ {done, crashed, failed}` 或 `tasks.status ∈ {done, blocked}`。
3. **只有「日志行数冻结」且「心跳超阈值」同时成立才算卡死**——只看日志不变会把思考中的 worker 误判为死掉；只看心跳会被长工具调用骗过。

```python
# 判据样例：同时看任务表、run 表、日志行数、心跳
att = f'~/.hermes/kanban/attachments/{tid}'
# 产物是否落盘：os.path.isdir(att) and os.listdir(att)
# 心跳是否新鲜：now - task_runs.last_heartbeat_at
```

**收尾只认产物**：`tasks.status='done'` 与附件同时存在才算交付；worker 自述的结论必须由自己重跑关键断言对账后才可转述。

## 与验收判据的挂钩

- **冒烟派发**：升级后必须实派一张 1 分钟只读卡并确认走完 `running → done`；此项不可用 `/health` 200 代替。
- **入口自检**：`ps eww -p $(pgrep -f 'gateway run')` 含 `HERMES_BIN=`（**仅当**该变量确为启动时注入时才成立；`.env` 路线此命令恒为 0 且不算失败）。
- **别用「配置已改」代替实测**：改了 `.env` 或 plist 之后，必须观察一次**真实 tick 派发**（无手动注入）走通，才算持久化成功。
