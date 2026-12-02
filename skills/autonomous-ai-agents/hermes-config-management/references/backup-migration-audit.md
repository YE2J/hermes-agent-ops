# 备份与跨机迁移审计（命令集 + 缺口表 + 并存隔离）

用于回答"我的设置/skill 都备份了吗""能不能在另一台机器快速部署"这类**可移植性审计**问题。

## 1. 只读审计命令集（一轮跑完）

```bash
# ① 哪些部分真在 git 里（分辨"你的备份仓" vs "上游源码仓"）
find ~/.hermes -maxdepth 4 -name .git -type d
for r in <每个仓库>; do echo "### $r"; git -C "$r" remote -v; git -C "$r" log --oneline -1; git -C "$r" status --short | head; done

# ② 官方能力边界（先读 help，别凭记忆断言做不到）
hermes backup --help      # 全量 zip（自述：excludes the hermes-agent codebase）/ --quick 只备关键状态
hermes import --help
hermes sync status        # 官方云同步：看 feature_enabled / logged_in 两个字段，装了≠启用

# ③ 体积大头与运行态
du -sh ~/.hermes/{installs,hermes-agent,profiles,backups,sessions,logs}
du -sh ~/.hermes   # 总量

# ④ 服务层（在 ~/.hermes 之外，最容易漏）
launchctl list | grep -i -E 'hermes|hindsight'
ls ~/Library/LaunchAgents/

# ⑤ 目标机容量
#    df -h /System/Volumes/Data

# ⑥ 密钥只列名字，绝不打印值
grep -oE '^[A-Za-z0-9_]+=' ~/.hermes/.env | tr -d '='
```

> macOS 没有 `timeout` 命令，别在 shell 里包它；用工具侧 timeout 参数控时长。

## 2. 判断一份备份到底覆盖了什么（别靠目录名想当然）

```bash
unzip -l <backup.zip> | awk 'NR>3{print $4}' | grep -oE '^[^/]+/' | sort | uniq -c | sort -rn
```

顶层条目计数才是真相。实测 `hermes backup` 全量 zip：带 `config.yaml` / `.env` / `auth.json` / `skills/` / `profiles/` / `cron/` / `plugins/` / `memories/` / `scripts/` / `wiki/` / `tasks/`，**不带** `hermes-agent` 代码库；`profiles/` 里每个 profile 的 `state.db` 会把 zip 顶到 GB 级（而其中大部分是运行态，不是配置）。

- `*.incomplete.zip` 之类的半成品**不可用于恢复**，发现就明确排除，不要算进"有备份"。
- 备份 zip 是**明文密钥载体**（含 `.env`）：生成后逐个核权限 `ls -l` 应为 `600`；中断/失败路径不会自动设权限。

## 3. 可移植性缺口表（换机时最容易漏）

| 缺口 | 位置 | 为什么漏 | 补齐方式 |
|---|---|---|---|
| Hermes 本体与依赖 | `~/.hermes/installs/`、`hermes-agent/` | `hermes backup` 明确排除 | 目标机重装**同版本**（版本不一致则 skill / DB schema 不兼容） |
| 外置记忆库（hindsight 等 provider） | pg 数据在 `~/.pg0/` 等 `~/.hermes` **之外**的路径 | 只扫 `~/.hermes` 必然漏 | 单独 `pg_dump` 迁，或目标机重建 bank |
| 业务数据 DB | 家目录其它路径（脚本里写死的绝对路径） | 不属于 Hermes 配置树 | rsync / 移动硬盘 |
| 项目自带 venv | `~/.hermes/venv_*`、`python-standalone` | 与机器架构、绝对路径绑定 | 整机克隆，或目标机重建 |
| launchd 服务 | `~/Library/LaunchAgents/*.plist` | 在 Library，不在 `.hermes` | 整机克隆，或目标机重装服务 |
| Homebrew 依赖 | `/opt/homebrew` | 用户数据迁移不保证带走（⚠️ 需实测确认） | 源机 `brew bundle dump` → 目标机 `brew bundle install` 兜底 |
| MCP 本地命令型服务 | `hermes mcp list` 中 transport 为**命令**的条目 | 远程 https 型不受影响，容易忽略本地型 | 目标机装同一命令 |
| Git 推送凭证 | `~/.git-credentials` | 只在本机 | 目标机重配 token / 部署密钥 |

## 4. 双机并存隔离清单（不做隔离必打架）

| # | 冲突项 | 症状 | 隔离方式 |
|---|---|---|---|
| 1 | 平台凭证（微信 / Telegram 等） | 两台抢同一条消息、重复回复 | 目标机换第二套凭证（新号），或目标机不启网关 |
| 2 | 备份仓自动推送 | 两台推同一仓库，互相覆盖历史 | 目标机改推独立仓库，或停用该推送 cron |
| 3 | cron 推送目标 | 用户收到两份晨报 / 告警 | 目标机改推送目标，或只落本地 |
| 4 | 跨 Agent 协作轮询任务 | 双份动作、重复 @ 同一协同方 | 目标机停掉该轮询任务 |
| 5 | 记忆库 | 克隆后两套记忆各自演化 | 约定主从（谁是权威），或分开命名 bank 并接受分裂 |
| 6 | 数据源 API 配额 | 采集任务双跑，配额 / 限频翻倍 | 错开调度时间，或目标机降级为不采集 |

## 5. 路线选择（"不想重新设置磨合"场景）

| 路线 | 保留度 | 适用 |
|---|---|---|
| 整机克隆（迁移助理 / 时光机恢复到目标机） | 近 100%（含服务、venv、brew、业务 DB、用户名） | 用户要"和现在一模一样"，且目标机可建**同名用户** |
| `hermes backup` + `hermes import` | ~60%（缺业务 DB、venv、launchd、外置记忆库） | 只要 agent 的配置与 skills，业务侧从零 |
| 手工重建（装 Hermes + 拉 skills 仓 + 补配置） | ~30% | 全新机器、接受逐步磨合 |

## 6. 汇报格式（本用户偏好）

三类表格一次给全：① 实测现状（每行带命令证据）② 缺口 / 冲突清单 ③ 路线对比（含「我的倾向」列，推荐排第一）。末尾给编号决策项 + 声明「默认按 ① 执行，无回复即确认」。**审计阶段只读不动手**；修复/迁移方案等用户选定后再出 runbook，批准后才执行。

## 7. 本机备份拓扑（会变，用第 1 节命令复核后再引用）

`~/.hermes` 本身**不是** git 仓库。存在的 `.git` 只有三类，且要先分清归属再汇报：

| 仓库 | 归属 | 是否含你的设置 |
|---|---|---|
| `hermes-agent/` | 上游 `NousResearch/hermes-agent` | ❌ 官方源码 |
| `src/hermes-agent-self-evolution/` | 上游 | ❌ 官方源码 |
| `<PRIVATE_BACKUP_REPO>/` | **自己账号下的 skills 备份仓** | ✅ 仅 skills |

私有备份仓的机制：备份脚本用 `cp -R -L ~/.hermes/skills` 全量复制后 `git add -A` + commit + push，由 no_agent cron 每周日凌晨触发；token 从 `~/.git-credentials` 提取。

- **覆盖边界要点（汇报时必须说清）**：只覆盖**默认 profile** 的 skills；各 worker profile 自带的 skills、`config.yaml` / `.env` / `profile.yaml` / `auth.json`、`profiles/`、`memories/`、cron 定义与调度、`scripts/`、`wiki/`、`tasks/`、`plugins/`、`kanban.db` / `state.db` **都不在** GitHub 上。结论要落到占比（"GitHub 上只有默认 profile 的 skills"），不能只说"有备份"。
- **快照有滞后**：`diff -rq ~/.hermes/skills <备份仓>/skills` 的差异条目里，`.archive/`、`.locks/`、`.usage.json`、`.curator_*` 属运行态噪声；真正要提醒的是"上次推送之后新建/修改的 skill 还没上远端"。
- **外置依赖位置**（换机必查）：外置记忆库 pg 在 `~/.pg0/`；项目 venv `~/.hermes/venv_*`、`python-standalone`；launchd 服务 `ai.hermes.gateway`、`com.hindsight.hermes-daemon`；业务 DB 在家目录其它路径（如 `<PROJECT_DIR>/<db_file>`）。

