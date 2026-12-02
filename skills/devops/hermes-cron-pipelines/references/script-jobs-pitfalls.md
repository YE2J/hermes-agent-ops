# Cron 脚本型 job（`--script --no-agent`）实战陷阱

来源：2026-09-26 给升级防护三层加常驻自检（job `<JOB_ID>`）时逐条实测所得。

## 1. `--script` 必须给**裸文件名**，不能给路径

```bash
hermes cron create '15 8 * * *' --script hermes_upgrade_guard.sh --no-agent --deliver local
# ❌ --script /Users/you/.hermes/scripts/x.sh  → Failed to create job: Script path must be relative to .../scripts/
# ❌ --script ~/scripts/x.sh                   → 同上
```

绝对路径 / `~/` 前缀都会被 CLI 校验器拒。脚本**必须**位于 `~/.hermes/scripts/`，创建时只写文件名；`_resolve_script_path` 也把运行时路径限制在该目录内（解析到外部即报错）。

## 2. macOS `/bin/bash` 3.2 的 UTF-8 标识符陷阱（会整脚本炸掉）

bash 3.2 在 UTF-8 locale 下把多字节字符（中文、全角标点）当作**合法标识符字符**：

```bash
set -u
v=/some/path
printf '%s\n' "x=$v（存在）"     # ❌ 变量名被解析成 "v）" → line N: v?: unbound variable → exit 1
echo "y=$v exists"                # ✅
printf '%s\n' "y=${v}（存在）"   # ✅ 一律用 ${var}
```

特征：`LC_ALL=C` 下**不复现**（非 ASCII 不再是标识符字符），极易被误判成"环境问题"。
**规则：脚本里所有变量引用统一写 `${var}`**，尤其是变量后要紧跟中文/全角标点时。

## 3. `--deliver` 的取值与语义

合法值：`origin` / `local` / `telegram` / `discord` / `signal` / `platform:chat_id` / `bot-chat[:profile]`。

- **`local` = 不投递**（源码 `cron/scheduler_delivery.py:618-619` 直接 `return None`），不是"投递到本地某处"；
- **`log` 不是合法值**（别照抄某些"经验"）；
- `origin` 在无 origin 记录时（API/脚本创建）会回落到 home channel；
- `--failure-deliver` 只覆盖失败通知，`local` 可**完全静音失败告警**（状态仍在 `cron list` 可见）。

## 4. `no_agent` 的静默约定（决定要不要每天推一条噪音）

`cron/scheduler.py:_run_no_agent_job`：

| stdout / 退出码 | 行为 |
|---|---|
| 空 stdout | `silent run` — **不推送** |
| 非空 stdout + rc=0 | stdout **原文投递** |
| `wakeAgent=false` | `silent run` |
| rc≠0 或超时 | `failed` + **告警正文投递** |

→ 想"全绿静默、坏了才响"：脚本成功时**不打印任何东西**（`exit 0`），失败时打印告警正文 + `exit 1`。脚本自身崩溃同样走 failed 分支，故静默不会掩盖故障。

## 5. 脚本执行机制（决定自检能不能监控 hermes 自身）

- **不看 shebang**（`cron/scheduler_script.py:317-334`）：`.sh`/`.bash` → `shutil.which('bash')`；其他 → `sys.executable`。所以 `.sh` 必然用 bash 跑，别靠 `#!/usr/bin/env zsh` 选解释器。
- **独立子进程**：`subprocess.Popen(argv, cwd=workdir or scripts父目录, env=build_subprocess_env(...), start_new_session=True)`（同文件 :391）。
- **零 `HERMES_BIN` 依赖**：全仓 grep，`HERMES_BIN` 只被 `hermes_cli/kanban_db_dispatch.py` 与 `tools/environments/local.py` 消费，cron 脚本链 0 命中。

→ 结论：脚本型 cron job **可以**用来监控 `HERMES_BIN`/dispatcher/入口配置（不会与监控对象同生共死）。但 **调度器本身嵌在网关进程内**（`gateway.log` banner「Messaging platforms + cron scheduler」）→ 网关整体宕机时所有 cron 停摆。要覆盖"网关全死仍告警"必须另挂独立 launchd watchdog。

## 6. 只读自检脚本的写法要点

- **显式设 PATH**：`PATH="/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"; export PATH`（cron/launchd 环境可能是裸 PATH）。
- **只用 grep/test/pgrep 查文件**，不调 `hermes config get`（避开对被测对象的依赖）。
- **profile 动态枚举**：`for c in "$BASE"/profiles/*/config.yaml`，别硬编码 profile 名——新 profile 的配置漂移会被自动发现。
- **可注入根目录做负向自测**：`BASE="${HERMES_BASE:-$HOME/.hermes}"`，用 fixture 冒充 home 做故障注入，**绝不为测试改真实 `.env`/config.yaml**。
- **日志要轮转**：追加写 + `tail -n 500` 截断，否则又是一处无限增长。
- **只读不自愈**：发现漂移只告警，修复留给人工 SOP——避免自检脚本变成新的破坏源。

## 7. 验收：强制实跑 + 负向自测

```bash
hermes cron run <job_id>          # 强制触发（不必等 tick）；输出 Ran now: succeeded.
hermes cron list | grep -A10 <id> # 看 Last run / Execution
hermes cron runs <job_id>         # 执行记录，source=direct 表示手动触发
hermes cron doctor / incidents    # 健康与历史故障
```

负向验证三态（用 fixture）：全坏态（逐项精确 FAIL）、单点坏（精确指名是哪一项/profile）、全好态（rc=0、静默）。只测正向 = 没测。

## 8. cron job 按 profile 分库 —— 「job 不存在」的结论必须先回 default 复核

`cron list` / `cron show` **只列当前上下文 profile 的 job**：在 worker profile 里跑 `cron list` 返回 `No scheduled jobs`，而该 job 实际活在 default 的 `~/.hermes/jobs.json` 里（`enabled`/`next_run` 都正常）。

→ 任何「job 从未注册 / 定时任务不存在 / 自检没上线」的结论，**先在 `-p default` 下复核**：`hermes -p default cron list`，或直接读 `~/.hermes/jobs.json` 核 `job_id`/`name`/`enabled`/`next_run`/`last_status`。

这是**会重复出现**的假警报类别（审查者用自己的 profile 视角断言基础设施不存在，进而给出假 P0、白耗一轮仲裁）。跨 agent 评审时要么在评审卡里预先声明这条，要么要求评审者用 `-p default` 取证。同类陷阱还有 `config get`：同一 key 在 default 有值、在 worker 上下文返回空/默认值。

## 9. 检查项设计：容器合规 ≠ 内容合规（否则交付一个永远通过的空转检查）

- **父目录 700 ≠ 子目录 700**。只核验父目录的目录类检查是「伪装成绿灯的空转」：真实环境里父目录早已合规、子目录仍是 755/644，检查照样 rc=0。**新增目录检查时，fixture 必须让子目录成为违反项**，否则你交付了一个永远通过的检查。
- 同理：目录合规 ≠ 目录内文件合规（含凭据的 `.db` / `.zip` / `.sql` 仍可能是 644）。两层分别核验、分别报告。
- **覆盖范围按「写出函数」定，不按你碰巧见过的一个文件名定**：同一写出函数产出的多个前缀（如 `pre-update-*` 与 `pre-migration-*` 共用 `_create_prefixed_full_backup`）必须一起覆盖 —— 只覆一个前缀 = 同根因的另一条路径静默放行。**先 grep 源码把同类写出点列全，再写 glob**，并核对 glob 是穷举的还是漏了一族。

## 10. 给既有自检加检查项：上线前先跑真实环境，并先决定「谁来收告警」

- 新检查会让一个长期 rc=0 的自检在真实环境**立刻变 rc=1**（命中历史遗留产物）。这一步必须在交付前跑一次真实环境，否则第二天是一条谁都没预期的告警。
- 而且按 §3/§4，`--deliver local` + 「成功静默」的自检**失败告警也到不了人**（只落执行记录）。要么先把环境修到合规（推荐，恢复 rc=0 静默），要么**同时**改投递方式 —— 别让新检查变成「静默失败」。
- **区分三件事并分别报告**：① 环境真违规（→ 修环境）② 检查自身判错（→ 先拿合规 fixture 自证再改检查）③ 上游已修新产物、仅历史遗留（→ 分级为「防线补全」，不算当前主路径风险）。把 ① 当脚本缺陷、把 ② 当环境问题，是这一步最容易犯的两个错。
- 修环境时要**先留证再修**：把 rc=1 的告警原文与命中项的权限/体积先存下来（那是新检查有效性的唯一证据），再 chmod。

## 11. 验收「纯新增改动」：改前/改后对同一 fixture 逐行 diff

```bash
bash old.sh > /tmp/old.txt; bash new.sh > /tmp/new.txt   # 同一个 fixture
comm -13 <(sort /tmp/old.txt) <(sort /tmp/new.txt)        # 改后新增的行
comm -23 <(sort /tmp/old.txt) <(sort /tmp/new.txt)        # 改后删掉的行 —— 必须为空
```

**行数变多不等于没删**（同时增删时总数可能不变甚至略增）—— 必须看 diff 方向。交付报告里附上这段原文，作为「既有检查零减项」的证据。

## 12. 判据脚本的三种「把人引向错误根因」的信号

- **日期格式必须先实证，否则「0 行」是假红**：写「今天有 N 行」这类判据前，先 dump 该日期列的近期真实取值确认格式（`2026-10-13` 与 `20261013` 在同一库的不同脚本里都出现过）。若同一脚本里**文件名**用紧凑格式、**SQL** 用带横线格式，必须拆成两个变量（`today` / `today_db`）；混用会让判据恒为 0 行 → 报「今天没有数据／修复失败」→ 排查方向被带偏到解释器、依赖上去。判据还要**区分三态**：✅全量通过／⚠️部分成功（有行但 cron 报 error，属常态）／❌零产出 —— 只有两态时每次修复都会被报成失败。
- **逐项日志只有 `❌`、不带原因时，不要归因「限频／偶发」**：批量脚本常在 `except` 里只打一个符号就把异常吞掉。此时唯一可靠的动作是**单票直跑**底层脚本拿真实错误码：实测一批 77/110 的失败原因完全一致（映射层返回兜底标记），与限频无关；按限频处理（加 sleep、加重试）会白等一轮且下次照样失败。
- **修复去掉「静默回退」后失败数上升 = 揭旧账，不是回归**：把「取不到就猜个默认值继续算」改成「取不到就显式报错」时，历史上一直靠默认值“成功”的条目会立刻变成失败。判据是**失败原因与你改掉的那一层不同**（你修的是解释器，报的是数据源缺失），且旧路径下这些条目是**假成功**（产出错误结果但无告警）。此时不要回滚修复，而要顺着新暴露的原因补数据源／兜底，并预先说明「失败数上升是可见性提升」。

## 13. wrapper 指定的解释器 ≠ 脚本内子进程解释器 → 「修了一个忘另一个」

- 症状：同一件事有**两处**解释器选型（wrapper 起 python、脚本内部再 `subprocess` 起 python），只改一处 → 表面「已修」，运行照旧报 `ModuleNotFoundError`。
- 实测：估值日更 wrapper 的 `VENV_PYTHON` 曾指向 `python-standalone`（其 site-packages 无 numpy/pandas/<vendor_d>），而脚本内部子进程早已显式指向 `venv_cron` → 改 wrapper 前 110 只票 0 成功；改后首班仍 77 只失败，但那 77 只真因是**另一层**（数据源兜底标记，见 §12 第 3 条）→ 两件事必须分开归因，否则会把「揭旧账」误判成「改坏了」。
- 判据（改前必跑）：`grep -n 'VENV_PYTHON\|sys.executable\|\["python3"' <wrapper> <script>`，**两处一起看**；改完只认**生产路径**（cron 实际调用的那个 wrapper）实跑结果，手动单跑脚本成功不算证据。
- 附带：macOS 无 `timeout`（`gtimeout` 也常未安装），别用 `timeout` 包装生产命令；改用工具侧超时或 `subprocess.run(timeout=…)`。

## 14. 小样本预演之后必须清掉预演行（生产脚本常常是纯 INSERT）

- 现象：批量脚本普遍是**纯 INSERT + 无同日去重**（`INSERT INTO … VALUES (…, date('now'), …)`，无 UNIQUE、无开跑前 DELETE）→ 预演 1 只票落库、当晚全量再落库 = 同一天两套行并存。
- 实测：估值表当日行曾混有预演行；清账时按 `run_date=date('now')` 一次删 33 行才归零。
- 守则：① 预演后**立即删除**，并按与 INSERT **完全相同的日期格式**（`date('now')`，而非 `%Y%m%d`）打印删除行数作为证据；② 让跑批脚本**自己**在开跑前清当日已有行（幂等保护），不要指望人记得清；③ 只删「预演那一行」不够 —— 重跑时同口径旧行会与新行并存。

## 附录：TCC Sandbox: no_agent=true vs no_agent=false on macOS（迁移自 SKILL.md，2026-10-17）
### TCC Sandbox: no_agent=true vs no_agent=false on macOS

On macOS, Hermes agent processes run inside a **TCC (Transparency, Consent, and Control) sandbox** that restricts access to certain paths — notably `/Volumes/*/` (external drives).

**Critical distinction for cron jobs:**

| Cron mode | Process context | TCC access to `/Volumes/*/` | Python path limitations |
|-----------|----------------|----------------------------|------------------------|
| `no_agent=true` (script) | Forked as independent subprocess | ✅ Inherits user's full TCC profile | Any user-installed Python works |
| `no_agent=false` (LLM/agent) | Runs inside Hermes agent process | ❌ Blocked by TCC sandbox | Can only access `~/.hermes/` paths |

**Why this matters:** If your database file (`<db_file>`) lives on an external drive (`<DATA_VOLUME>/`), an agent-driven cron job (`no_agent=false`) CANNOT access it — the TCC sandbox blocks the path. But a script-mode cron job (`no_agent=true`) CAN, because it runs as a standalone process outside the sandbox. This is a **silent failure pattern** — the pipeline scripts (no_agent=true) run fine and report success, but the downstream agent-driven aggregator (e.g., morning report) fails with opaque database errors.

**Diagnostic signals for external-disk TCC block:**

| Error text | Source | Meaning |
|-----------|--------|---------|
| `unable to open database file` | `sqlite3` from Python in agent | Symlink resolved but target is sandbox-denied |
| `authorization denied` | `sqlite3` CLI directly | TCC sandbox blocked the path (file EXISTS but can't be opened) |
| `Operation not permitted` | `ls`/`stat`/`cp` on `/Volumes/*/` | Complete sandbox block on the volume |
| `Cannot get the real path` | `ditto` on `/Volumes/*/` | Sandbox prevents path resolution |

**Debugging steps when a cron job fails with database errors:**

```bash
# 1. Check if the symlink is valid
ls -la <PROJECT_DIR>/<db_file>

# 2. Check the TCC error signature — use sqlite3 CLI directly
/usr/bin/sqlite3 <DATA_VOLUME>/data/<db_file> ".tables" 2>&1
# "authorization denied" → TCC sandbox (file exists but blocked)
# "no such file or directory" → file genuinely missing

# 3. Verify the disk is mounted
df -h | grep "<DATA_VOLUME>"

# 4. Check if pipeline scripts (no_agent=true) can access it
ls -lt ~/.hermes/cron/output/<pipeline_job_id>/
```

**Workarounds (choose one):**

| Approach | How | Tradeoff |
|----------|-----|----------|
| **Switch to script mode** | Change cron to `no_agent=true`, create bridge wrapper in `~/.hermes/scripts/` | Script runs as independent process with full TCC access |
| **Grant Full Disk Access** | System Settings → Privacy → Full Disk Access → add Hermes agent binary | Permanent fix but needs user interaction |
| **Move DB into `~/.hermes/`** | Relocate the database to `~/.hermes/data/` | Fully accessible from agent, but pipeline scripts need symlink updated |

**Concrete example (2026-07-28 morning report failure):**

The morning report cron (`no_agent=false`) failed with `unable to open database file` because `<db_file>` lives at `<DATA_VOLUME>/data/<db_file>` and the agent's TCC sandbox blocks all access to `/Volumes/`. The pipeline scripts (`no_agent=true` for <fund_flow>, sector flow, etc.) ran successfully at 18:30-18:50 because they fork as independent processes outside the sandbox. The `sqlite3` CLI returned `authorization denied` — confirming the file EXISTS but the sandbox blocks it.

**Quick fix:** Change the cron from `no_agent=false` to `no_agent=true`, create a bridge shell wrapper calling `~/.pyenv/versions/3.11.11/bin/python ~/.hermes/scripts/daily_morning_report_v7.py`, and set `deliver=origin` (or `deliver=weixin`). The pipeline jobs already use this pattern.

