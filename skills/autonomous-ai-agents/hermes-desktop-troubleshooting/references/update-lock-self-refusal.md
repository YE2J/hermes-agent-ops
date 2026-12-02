# 桌面端升级 exit 2：更新锁自锁（macOS 整秒创建时间）

## 一句话
桌面端点「升级」→ 窗口关了又回、版本没变，`logs/update.log` 里是
`✗ Another Hermes update is already running (started Ns ago, process <PID>)`，
而被点名的 PID 正是 hand-off 自己树起来的 custodian 刷新进程 —— **升级腿在拒绝自己**。

## 判据：自锁还是真并发

| 观察 | 结论 |
|---|---|
| 被点名 PID == 同一段 handoff 日志的 `update marker names its custodian pid <PID>` | **自锁**：拒绝的是自己人，直接走终端路径 |
| 被点名 PID 是另一个 update/installer 的进程，且 `ps -p <PID>` 仍在 | 真并发：等它结束，别抢 |
| 探针显示 `marker_exists=False` 且 `checkout_lock_held=False` | 现场干净，可从终端直接升级 |

## 文件与格式

| 内容 | 路径 |
|---|---|
| marker（所有权声明） | `$HERMES_HOME/.hermes-update-in-progress`（**没有**后缀） |
| marker 互斥 sidecar | 同上 + `.lock`：遗留的 0 字节文件**正常**，不代表被持有 |
| checkout 内核锁 | `<checkout>/.git/hermes-update.lock`（flock；进程死即释放，文件残留 ≠ 被持有） |
| hand-off 日志 | `$HERMES_HOME/logs/desktop-update-handoff.log` |
| 主日志 / 回执 | `logs/update.log`、`logs/update_receipts/`（判成功先断言 `kind == "update"`） |
| 桌面每次失败留下的应急备份 | `$HERMES_HOME/state.db.pre-update-emergency-*.bak`（各 ~482 MB） |

marker 正文（`hermes_cli/update_lock.py` 解析，`scripts/desktop-update/marker.sh` 写入）：

```
<owner pid>
<started_at epoch>
ct:<owner creation time>      # 3 位小数 = Python 写；N.000 = macOS shell 写
[delegate:<pid> ct:<ct>]      # 第 4 行：把「谁在跑这次 update」也声明出来
[run:<id>]                    # 可多行
```

## 为什么自锁（机制，不然只会反复重试按钮）

- `marker_refresher_start`（`scripts/desktop-update/posix.sh`）为防 Electron 退出时杀掉子进程，把 marker 的 owner 交给一个**刷新子进程** —— 它是 `hermes update` 的**兄弟**。
- `UpdateLock._adopt_or_refuse` 只认 **自己 / `HERMES_UPDATE_HANDOFF_PID` / 自己的祖先**（`_is_partner`）；兄弟不在三类里。
- 唯一的救命稻草是第 4 行 delegate（update 自己的 pid）。macOS 的 `proc_ct()` 用 `ps -o lstart` → `date +%s`，**只能整秒**（`printf '%s.000'`）；Linux 走 `/proc/<pid>/stat` + `btime`（3 位小数）。
- Python 侧 `_incarnation`：pid == 自己时容差 `_OWN_CREATE_TIME_EPSILON = 0.005`；整秒截断误差 0~1 s ≫ 5 ms → delegate 判为「不是我」→ 只剩那个兄弟是 live partner → 拒绝，exit 2。
- 故为 **macOS 桌面腿专属**：Linux/CI 精度够，Windows 走 `marker.ps1` + FILETIME。**CI 绿不代表桌面路径可用。**
- 上游修复语义：`_WHOLE_SECOND_CT`（1.0 s）—— 整秒声明只要落在**自己启动的那一秒内**就仍认作自己，更早的整秒仍是 pid 复用。判本树是否已含：`grep -c _WHOLE_SECOND_CT hermes_cli/update_lock.py`。

## 处置

1. 只读体检：`<checkout>/venv/bin/python scripts/update-lock-probe.py`。
2. 钻出去：终端 `~/.local/bin/hermes update`。CLI 路径没有预置 marker，`HERMES_UPDATE_HANDOFF_PID` 未设也不影响，不经过 custodian/整秒这条链。
3. 别重复点桌面端按钮：每次再失败一次 + 再留一份 ~482 MB 应急备份。
4. 汇报用户时给三件事：失败原因一句话 + 现场是否被改动（HEAD / `git status --porcelain` / 无 stash）+ 落后多少 commit（`hermes --version`，先 `git fetch` 才准）。
5. 升级是状态变更动作：诊断问题不等于授权动手，给选项等放行。

## 复现（改代码或报障前先复现）

`scripts/update-lock-selfrefusal-repro.py` 用**真实** `hermes_cli.update_lock`：造一棵 scratch 树 + 一个兄弟「custodian」进程 + 预置 marker，两例只差 delegate 的时间戳精度。

| 用例 | marker 里的 delegate ct | 期望 |
|---|---|---|
| A posix 风格 | `ct:<epoch>.000`（真实值有小数） | `acquired=false`，holder = 兄弟 pid |
| B 毫秒 | `ct:<epoch>.xxx` | `acquired=true` |

跑法：`<checkout>/venv/bin/python scripts/update-lock-selfrefusal-repro.py`（需要 psutil，venv 里有）。A 例输出与生产一字不差 = 根因确认，再谈修复。

## 小坑

- macOS **没有** `timeout`：别写 `timeout N cmd`（`command not found` 会把整条命令链静默截断，可能让你拿到无效结果）。用工具自带的超时参数。
- `git fetch` 只动 remote refs/`FETCH_HEAD`，不算改工作树；判「工作树是否被动过」看 `git rev-parse HEAD` 与 `git status --porcelain`。
- 症状与「`not a git repository` / 入口选错」是两回事：先确认入口（`~/.local/bin/hermes`），再看锁。
