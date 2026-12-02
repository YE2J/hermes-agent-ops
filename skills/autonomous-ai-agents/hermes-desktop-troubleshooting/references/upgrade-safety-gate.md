# 升级安全门禁（升级前 / 中 / 后）

适用：managed source checkout 的 `hermes update`，以及桌面端 updater 的 hand-off 流程。原则是「先读真值，再动升级」；每条判据都要有命令输出，无输出不算通过。

## 升级前（P1–P5，任一不过就不升级）

| 步 | 命令 | 通过标准 |
|---|---|---|
| P1 | `~/.local/bin/hermes update --plan` | 只读；列清 install kind、要重启的服务（gateway / serve）、各自的 supervisor |
| P2 | `~/.local/bin/hermes update --check` | 落后 commit 数（会 `git fetch`，不是纯只读；只有 `--plan` 是纯只读） |
| P3 | `hermes config get updates.pre_update_backup` | 期望 `full`；读到 `off`/`false` 先 `hermes config set updates.pre_update_backup full` |
| P4 | 先备份 `config.yaml` / `.env` / 两个 plist / `install-stamp.json`，再做数据侧独立 dump | 每个文件有副本或 sha256 记录；dump 有完整性尾标；机密清单只记 size/mode/行数/sha256，不含明文 |
| P5 | 记基线：`hermes --version`、`git -C ~/.hermes/hermes-agent rev-parse HEAD`、`git status --porcelain`、`hermes gateway status`、daemon `/health`、记忆计数、`df -h` | 逐项落盘，升级后逐行对账 |

## 升级中

- 只用绝对路径入口（`~/.local/bin/hermes update`）；环境变量/裸 `hermes` 会命中无 `.git` 的 staged 树。
- 一次只做一件事：升级窗口内**不开新会话、不跑长任务/cron**——每次新会话都可能重新触发依赖初始化，把小故障放大成反复崩。
- 网关重启是 drain-first，最长等 `agent.restart_after_turn_timeout`（默认 30 分钟）；卡住时按更新日志里列出的 work unit 决定放行或 kill。
- 更新由网关自身发起时（cron / 桌面 updater 触发的子进程）用 `--no-gateway-restart`：它活不过自己的 fleet 重启；之后再补一次 `hermes gateway restart`。
- 终端断线不致命（忽略 SIGHUP），输出镜像到 `~/.hermes/logs/update.log`；pull 后有语法校验，失败会自动 `git reset --hard <pre-pull-sha>`。

## 升级后（D1–D8，缺一不可）

| # | 判据 | 通过标准 |
|---|---|---|
| D1 | `git -C ~/.hermes/hermes-agent status --short` | 干净；意外脏就停下排查 |
| D2 | `hermes doctor` / `hermes --version` | 健康 + 版本前进 |
| D3 | `hermes gateway status` | supervised（launchd/systemd）+ PID 三次采样稳定 |
| D4 | `hermes pm status` | 无 `out of sync` |
| D5 | `hermes memory status` + daemon `/health` | provider 可用 + `healthy / database connected` |
| D6 | 端到端召回：走插件生产路径 `initialize()` + `prefetch("真实查询")` | 返回注入文本且 `count > 0` |
| D7 | 按时段 grep `~/.hermes/logs/errors.log` | `installing …` / `SystemExit` / `stop_for_relaunch` / `Restarted` 命中 **0**（只认带新时间戳的行） |
| D8 | 记忆计数 / 数据基线对账 | 与 P5 吻合（允许增长，不允许归零） |
| D9 | **新开会话崩溃烟雾测试** | 升级后**新建**一个会话再发一条消息；`errors.log` 自升级时刻起 `SystemExit` / `stop_for_relaunch` / `Restarted` 命中 **0**。懒安装类故障只在**新会话**暴露，旧会话与 `/health` 200 都看不出来 |
| D10 | `gateway_state.json.code_sha` == `git rev-parse HEAD` | 官方 fleet 口径；抓「代码拉了但网关还在跑旧代码」 |
| D11 | `served_profiles` 数量与升级前一致 | 防 multiplex 静默迁移/丢 profile |
| D12 | 记忆 provider 与其模式未漂移 | `hermes config get memory.provider` 仍为 `hindsight` **且** `~/.hermes/hindsight/config.json` 的 `mode` 仍 `local_external`（漂回 `local_embedded` 就重演懒安装 SystemExit） |
| D13 | 插件与配置未被静默改 | `hermes plugins list` 无新 `disabled`（不兼容插件会被自动禁用，memory provider 还会被清 `memory.provider`）；`hermes config check` 无新增缺失项；`hermes cron list` 条数不变 |
| D14 | 桌面构件真的重建（`code_sha` 只管后端） | `desktop-build-stamp.json.builtAt` 与 `app.asar` mtime **都新于** checkout HEAD 提交时间；注意 stamp 可能滞后于 asar，单看 stamp 会误判 |
| D15 | 升级自动重建并安装 `/Applications/Hermes.app` | 进程树在跑、socket 正常；这是预期行为，不是「桌面端被谁动了」 |
| D16 | 备份产物**真存在**且可开 | `~/.hermes/backups/pre-update-*.zip` 逐一 `unzip -t` 无错，且 zip 内含 `state.db`（大小与磁盘同量级）；**同时**有独立 `pg_dump`（记忆库不在 zip 内） |
| D17 | 备份产物权限（每次都要重做） | zip `600` / 目录 `700`。目录 chmod 持久，**新 zip 每次是 644**（umask 022），所以每轮升级后都得重跑一次 |
| D18 | 三层防护文件 sha 升级前后逐字节一致 | `.env`（含 `HERMES_BIN`）、`~/.hermes/bin/hermes-dispatch`、`agent-init.sh` + `agent-shims/hermes` 的 sha 与升级前基线相同 → 证明升级没有抹掉自建防护 |
| D19 | agent 工具 shell 的入口没被改回 | `command -v hermes` 命中自建 shim、`hermes --version` 报 `Install method: git`、`node -v` 未被降级 |
| D20 | 崩溃扫描为 0 且**失败升级无 error 行** | 同一天两次 install 时，失败那次可能 `outcome: failed` 却**不写任何 error 行**（`update.log` 干净）；判据是「HEAD sha 未变 + outcome=failed」，**不是** grep error —— 只 grep error 会把失败当成功 |

- 每次升级都写 receipt 到 `~/.hermes/logs/update_receipts/`（`latest.json` 指针，含 steps、带原因的 `skips`、重启结果、fleet 版本矩阵）——**看 `skips` 的原因，不要只看退出码**。
- 代码前进了不等于数据可用：D5/D6 才是「记忆链路活着」的唯一证据，端口 200 不算。
- 把 D7/D9/D10/D11 写进一个带退出码的脚本（见 `scripts/post-upgrade-check.sh`），不要靠人眼扫日志——这是这类复盘里最大的误判来源。

## 升级前还须核（除 P1–P5 外的四项）

| 项 | 命令 | 判读 |
|---|---|---|
| 起点是否已是最新 | `git -C ~/.hermes/hermes-agent rev-list --count HEAD..origin/main` | 决定这次要不要动；大跨度前可先试 `hermes update --check --channel stable` 看能否分段落差（channel 记录在服务端，不在本地） |
| 第二条更新通道 | `hermes config get plugins.auto_apply` | `true` 就要纳入管控范围，否则插件会绕开本 SOP 自行更新 |
| 重启窗口风险 | `grep -c 'exceeds the live launchd exit timeout' ~/.hermes/logs/gateway.log`；比对 `restart_drain_timeout` 与 launchd `ExitTimeOut`（60s） | 前者大于 60s 时 drain 会被 SIGKILL 截断、会话丢失（实测 `180` 被压到 ~50s，每次升级都留警告）；高风险窗口用 `--no-gateway-restart` + 事后手动 `hermes gateway restart`。**只调 `restart_drain_timeout` 无效**——上限由 plist 的 `ExitTimeOut` 决定，必须同步改 plist；而手改 plist 会被 `refresh_launchd_plist_if_needed()` 判「不一致」重写抹掉 → 想持久就得改生成器，否则接受每轮重做 |
| 桌面构件基线 | `desktop-build-stamp.json.builtAt` + `app.asar` mtime + HEAD 提交时间 | 三项都记下来，升级后按 D14 对账 |

## 一分钟自救

| 症状 | 一行自救 | 效果 |
|---|---|---|
| 面板空白 / 一开会话就崩 | `hermes config set memory.provider builtin && hermes gateway restart` | 立刻可用；外部记忆停用，数据不动 |
| `pm out of sync` / `uv.lock` 丢失 | 定位 pm 目录 → `uv lock` → `hermes pm repair` → `hermes gateway restart` | 环境重建 |
| 代码本身异常 | `git -C ~/.hermes/hermes-agent reset --hard <已验证锚点 SHA>` + `hermes pm repair` | 回到锚点 |
| 记忆数据损坏 | 停 daemon → 用 P4 同一时刻的 dump 恢复 | 回到快照点 |

## 落盘与呈现（本用户偏好）

- 方案先出 md（实测基线 + 分步验证命令 + 回滚 + 防新 bug 守则）→ 审批 → 同批执行；每步贴真实输出/DB 断言，不写「应该成功」。
- 报告用表格：基线一行一项带证据来源；待裁决项给编号选项并标「我的倾向」，推荐排第一；不确定项显式标 ⚠️ 未验证，不要含糊过去。
