---
name: hermes-environment-migration
description: "Use when 要把 Hermes 迁到新机器或第二台机器（换机/双机并存）。官方工具边界与实测坑。"
version: 1.0.0
author: Hermes Agent
license: MIT
platforms: [macos, linux]
metadata:
  hermes:
    tags: [hermes, migration, backup, profile, deploy, clone]
    category: autonomous-ai-agents
    related_skills: [hermes-config-management, hermes-memory-maintenance]
---

# Hermes 环境迁移（换机 / 第二台机器并存）

> 本 skill 的**事实**均来自 2026-09 单机实测（命令可复现）；**端到端流程**尚待首次完整执行后回填。

## When to Use

- 要把 Hermes 部署到新机器／第二台机器（换机、双机并存、灾备）
- 要判断“全套配置能不能搬、哪些必须重建”（venv／内嵌 postgres／launchd）
- 要在新机用户名与旧机不同的前提下处理写死的绝对路径
- 要把 profile／skills／cron／记忆库导出给别的机器，需先确认凭证是否会外泄

## 先定两个问题（决定整条路线）

| 问题 | 影响 |
|---|---|
| 搬**整机**（迁移助理/时光机）还是**只迁 Hermes**？ | 整机克隆保留用户名、launchd、venv、业务数据，近零改动；只迁 Hermes 则必须处理路径重写与 venv 重建 |
| 新机**用户名是否相同**？ | 不同名 → 所有写死 `/Users/<旧名>` 的运行路径都要重写 |

## 官方通道的真实边界（实测）

| 命令 | 实测行为 |
|---|---|
| `hermes profile export <name>` | 存在。具名 profile 剔 `auth.json`/`.env`/`bot-desktop`；**默认 profile 走根级白名单** |
| `hermes profile import` | **拒绝 `--name default`**（源码 `raise ValueError("Cannot import as 'default'")`）→ 默认 profile **导得出、导不回** |
| `hermes backup` / `hermes import` | 默认 profile 的**唯一**官方通道（zip，含 state.db/sessions） |
| `hermes config import/export` | **不存在**（仅 show/edit/get/set/unset/path/env-path/check/migrate） |
| `hermes sync pull/push/now` | skills 跨设备同步（**不是** `hermes skills pull`，该命令不存在） |

默认 profile 导出白名单**漏**：`wiki`、`tasks`、`kanban*`、`profile.yaml`、`.env`、`auth.json` → 须手工补。

## 🔴 导出包会夹带明文密钥（不可外传/入库）

剔除名单只匹配**精确名** `auth.json`/`.env`/`bot-desktop`；**`.env.bak`、`.env.<vendor_d>`、`.env.<vendor_e>` 等备份副本不在名单内**，实测导出包内 `.env.bak` 含多行明文密钥；文本脱敏后缀表（`.md/.txt/.yaml/.json/...`）也不覆盖 `.env*`。

→ 任何 profile 导出包在离机（AirDrop／U 盘／私有仓／云端）前先自检：

```bash
tar -tzf <archive>.tar.gz | grep -E '\.env'
```

## 必须重建、不能搬迁

- **自建 venv**：`bin/*` 的 shebang、`pyvenv.cfg` 的 `home`、`.pth`、pip metadata **全写死旧绝对路径** → 改 shebang 改不干净，**重建**。
- **链式依赖按序**：先装基础解释器（如 standalone python），再用它建 venv；依赖版本用源机 `pip freeze > requirements_<venv>.txt` 对齐。
- **内嵌 postgres**（hindsight 记忆库）：系统 PATH 常无 pg 工具，二进制在 `~/.pg0/installation/<ver>/bin/` → 用绝对路径 `pg_dump`/`pg_restore`。

## 服务与登录会话

LaunchAgent 装在 `~/Library/LaunchAgents` → 属 **`gui/<uid>` 域**，只在**该用户有 GUI 登录会话**时运行。自证：`launchctl print gui/$(id -u)/<label>` 有输出。

→ 不常登录 = gateway/cron **静默不跑**；新机须保持该用户登录或设自动登录。
→ **不要手改 plist**（会被 install/restart 覆写），由官方安装流程重建。

## 硬编码路径：先业务域再改

迁移前先量分布，别凭感觉：

```bash
grep -rl '/Users/<旧名>' <目录> | wc -l   # 文件数
grep -roh '/Users/<旧名>' <目录> | wc -l  # 出现次数
```

| 对象 | 做法 | 理由 |
|---|---|---|
| shell 脚本（cron 实际执行体） | 改 `$HOME` | 一劳永逸，换机不再改 |
| `config.yaml`／`cron/jobs.json`／`.env`／profile config | 硬改写死 | YAML/JSON 不展开 `$HOME` |
| `LaunchAgents/*.plist` | 不手改，官方重装 | 见上节 |
| `skills/` 内文档示例路径 | 可不改 | 不影响运行，但照抄 skill 命令会失效 |
| `.env` 里的 `*_BASE_URL`／`HINDSIGHT_*` 等 | **不必改** | 实测全是厂商域名，**不含机器路径**；别只凭「grep `/Users/旧名` 会漏」就去做无用替换 |
| `agent-init.sh` / `agent-shims/` | **不必改** | 实测 shebang `#!/bin/sh`、正文 0 处绝对家目录；被 `source` 使用，无需 `+x` |
| 给旧家目录建符号链接 | ❌ 不推荐 | `/Users` 归 `root:admin`，与系统用户目录管理冲突 |

## 双机并存隔离清单（9 项）

IM/微信凭证 · 自动推送目标（备份仓推送 cron）· 定时任务推送对象 · 跨机协作轮询任务 · 记忆库主从 · API 配额（同 key 撞频控）· Git 凭证（同仓冲突）· 共享目录 · 升级时序（先升一台验证）。

## 第三个决策：范围收窄到「只搬手感层」（2026-09-29 实测）

".不是整机克隆，只想让新机保持我的使用习惯" 是常见诉求。三层划分：

| 层 | 内容 | 处置 |
|---|---|---|
| 身份与手感 | `config.yaml`、`.env`（模型 key）、`SOUL.md`、`memories/`、`skills/`、`plugins/`、`hindsight/config.json`、`agent-init.sh`、`agent-shims/`、`prompts/`、`auth.json`、6~7 个 profile 的**配置子集** | 搬（约 145MB） |
| 记忆 | 内嵌 pg 的 hindsight 库 | 搬**快照**（`pg_dump -Fc` 实测 **47MB / 4 秒 / 24 张有数据的表**） |
| 业务数据 | 业务项目 29G、`<db_file>` 14G、业务 venv | ❌ 不搬 |
| 自动化 | `cron/`（实测 35 条多挂 default）、`scripts/`、launchd 定时任务 | ❌ 不搬 |

收窄后写死路径从 ~95 处降到 **~8 处**（`config.yaml` 1 + `.env` 1 + 6 个具名 profile config 各 1）。

### 打包必带 / 必剔（漏了会静默坏）

- 🔴 **`~/.agents/`（约 240K）**：`~/.hermes/skills/using-coze-cli` 是指向 `~/.agents/skills/` 的**跨树软链接**（目标在 `~/.hermes` **之外**）。只拷 `~/.hermes` → 该 skill 在新机断链消失，且**不报错**。打包后自检：`find <包> -type l`。
- 剔除 `.env.bak*`（见上「明文密钥」）、剔除 `__pycache__`。
- **profile 目录不可整拷**：内含 `state.db`(46M)、`cron/output`、`logs`、`state-snapshots`、`.curator_backups` → 只取 `config.yaml` / `.env` / `SOUL.md` / `profile.yaml` / `skills` / `memories`。
- 解包后 `xattr -dr com.apple.quarantine <目标>`（跨机拷拷贝会带隔离属性）。
- 🔴 **目录层级必须让 `.hermes` 与 `.agents` 同级**，解包目标就是 `$HOME`（`tar xzf … -C ~`）。**不要再套一层 `stage/`** —— 套了就回到断链状态（实测踩过）。正确产物顶层长这样：`./.agents/ ./.hermes/`。
- 🔴 **`.env` 必须显式列进 rsync 命令**：`--relative` 只带**列出来**的路径，漏列等于静默不打包。实测第一次就漏了 `.env` → 新机一个模型 key 都没有（且包内自检不查这条就发现不了）。
- **`--relative` 的锚点由源路径里 `.` 的位置决定**：`$HOME/.hermes/./skills` 会锚在 `.hermes` 里（文件被铺平、`.hermes/skills` 整个丢失），`$HOME/./.hermes/skills` 才对。写脚本用 `cd $HOME` + `./.hermes/...` 绕开这个坑。
- **排除 `.curator_backups`**：实测主 `skills` 16M + 两个 worker 9M/12M = **37M 纯重复的旧 tar 备份**。排除后产物从 79M 降到 **40M**（解包 162M）。
- **周期打包产物**：实测 `~/.hermes` 手感包 = **40M / 解包 162M**（含 skills 78M + 6 个 profile 子集 ~121M + `.agents` 240K）。

> ⚠️ **skills 是移动靶：Hermes 的 curator 是后台辅助模型任务**，会自行归档/合并 skill（`hermes curator status|run|list-archived`）。实测 2026-09-29 22:14 它在会话进行中改写了一个 skill。推论：① 打包得到的是**某一时刻快照**，`skills` 数量在不同时刻不同；② `.archive/`（78 个）与 `.curator_backups/` 就是它产生的；③ **跨机迁移前先 `hermes curator pause`**，否则你「搬完再去新机核对数量」永远对不上。

### 不要用 `hermes backup/import` 做「选择性」迁移

全量 zip 含**根级 `state.db`（实测 1,052 MB）**，而 `hermes import` **除 `--force` 外无任何跳过选项** → 想「只搬手感、不搬会话历史」只能手工打包。

### 记忆快照：做成可回滚的两步

1. 源机 `pg_dump -Fc --no-owner --no-acl`（`--no-acl` 避免把源机属主/授权语句带过去；**不要**让新机继承源机密码角色）。
2. 新机**先让插件自建 pg**（首启 provisioning 产出新 `instance.json` 与**随机密码**），再用**新机自己的密码** restore；**先灌临时库**（如 `hindsight_check`）验 24 表 + 语义召回，通过才切；失败即 `DROP` 让插件重建，**接受「空记忆」作为明确降级目标**。
3. 语义提醒：搬快照 = 新号**继承旧号与所有人的全部对话史**。这是产品决策，不是故障，必须先问清。

### 反之：不要继承对话史（更常选，成本归零）

用户说「不需要继承对话史」时，**记忆整段不搬**：删掉 dump／restore／PG 版本对齐全部步骤，新机让插件自建空库即可（`~/.hindsight/venv/bin/hindsight-embed -p hermes daemon start`）。

**必须提前说清新机的预期表现**，否则用户会把正常状态当故障：

| 项 | 新机 |
|---|---|
| `memories/`（MEMORY.md / USER.md） | **有** —— 属手感层，已随包搬 → 它**记得你的偏好** |
| 对话史 | **无** —— 它**不记得你聊过什么** |

验收口径随之**反转**：记忆召回问答「它答不出来」= **通过**，不是故障。

### 钉版本

- 官方安装器支持 `--commit`：`curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash -s -- --commit <hash>`，随后 `hermes pm install` 补重型依赖（工具二进制/浏览器/node）。⚠️ 未实测（源机为既有安装）。
- **`--commit` 只钉源码，钉不住依赖/工具链**。迁移前先查源机工作树是否干净：`git -C <源码> status --porcelain`（实测 0 行）；**脏工作树会让钉 commit 复制不到未提交改动** → 「版本一致但手感不同」，且无从察觉。
- 消息平台用官方入口：`hermes gateway setup` 配置、`hermes gateway install/start/status` 装常驻（云端 IM 接入如 `ilinkai.weixin.qq.com` **无本地桥接进程**，新机只需填第二套凭证）。

## 验收防假绿

| 验收项 | 风险 | 加强判据 |
|---|---|---|
| profile 显示 running | 中 | 加**进程存活**：`ps aux \| grep hermes` |
| DB 行数一致 | 中 | 加 `PRAGMA integrity_check` |
| 双机 IM 互不串扰 | **高** | 必须**双机同时发消息**实测，静态配置检查不算 |
| 记忆可召回 | 中 | 恢复后实跑一次召回；**勿用不存在的 `hermes memory search`** |
| 源机未被误改 | — | 迁移后观察源机 cron 连续数日正常；**更强：迁移前对关键文件做 `shasum -a 256` 基线，迁移后 diff=0** |
| skills 数量一致 | 中 | **必须写明口径**：仅顶层 `skills/` = 235，**其中 78 个在 `.archive/`（curator 归档、不加载）→ 活跃仅 157**；含 6 个 profile 副本 = 1339。加 `-size +0c` 排除空文件；活跃数须加 `-not -path '*/.archive/*'` |
| 跨树软链接没断 | 中 | `ls ~/.hermes/skills/using-coze-cli/SKILL.md` 能读到（见上「打包必带」） |

## Pitfalls

- 官方的「凭证剔除」只删**精确名**，**不删备份副本**（`.env.bak*` 等），导出包默认含明文密钥。
- `profile export` 对默认 profile 用白名单，**静默漏掉**不在名单里的目录（wiki/tasks/kanban），不是报错而是当作没有。
- 任何「某命令不存在／不支持」的断言（含参考模型给的）先自己 `--help` 验证：`hermes profile export/import` **存在**（常被误报不存在）；`hermes skills pull`、`hermes memory search` **不存在**。
- 迁移前**不要**改动源机运行路径；所有改造只在新机做，失败就删新机 `~/.hermes` 重来（源机全程只读）。
- 内嵌 postgres / venv / launchd 三样是「备份包恢复」的固定缺口，别指望官方 zip 一次到位。
- **`cron/jobs.json` 不是数组**：顶层是 `{"jobs": [...], "updated_at": ...}` → `len(json.load(...))` 得到的是**键数 `2`**，不是任务数 35。做「源机零污染」基线对比时这个数字能把人吓一跳（实测误读一次）。必须用 `len(d["jobs"])`。
- **`find -name SKILL.md` 不跟随软链接**：`.archive/` 里的会算进 235，而 `using-coze-cli` 挂在软链接后面**不会**被算进去 →「235」既偏多（含归档）又偏少（漏了跨树那个）。核数字时两个口径都要显式说明。
