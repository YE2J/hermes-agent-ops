# hermes-agent-ops

> Operations runbooks for running a self-hosted [Hermes Agent](https://github.com/NousResearch/hermes-agent) fleet.

一套**自建 Agent 平台的运维手册**：17 个 skill，覆盖 cron 管线、配置与模型换版、升级与本地补丁、
记忆治理、会话存储取证、网关与桌面端排障、密钥守卫、环境迁移、磁盘清理与视觉能力接入。

这些不是"使用说明"——是**在生产环境跑过之后才写得出**的东西：每条都带实测命令、
具体的失败形态、和"怎么确认它真的修好了"的判据。

---

## 为什么需要它

自建 Agent 平台的运维难点不在"配置怎么写"，而在**静默失败**：

| 静默失败形态 | 本仓的对策 |
|---|---|
| cron 报 `ok` 但数据是陈旧的 | `cron-push-log-design` + `cron-gate-and-runtime-integrity` 的记录与门禁 |
| 脚本跑完但记录是空的 | 必填参数 fail-fast + 集中审计接入判据 |
| 采集到部分数据被当成成功 | "完整性判据"而非"数量 > 0"，游标推进与缺口发现解耦 |
| 升级后本地补丁丢失 | `hermes-upgrade-local-patches` 的存档 + 幂等重放 |
| 记忆膨胀导致成本失控 | `hermes-memory-maintenance` 的分层判定（system prompt ≠ 召回块） |
| 会话库损坏 / WAL 悬空 inode | `hermes-session-store-recovery` 的取证与守卫 |
| 凭据进了 git | `git-guard-secrets` 的 staged-only 守卫 |

---

## 17 个 Skill

### 定时任务与数据管线

| Skill | 作用 |
|---|---|
| `hermes-cron-pipelines` | **主手册**：脚本型 vs agent 型 job、no_agent 与 TCC 沙箱、投递限流、重试队列、集中推送、采集完整性与守卫用例退役 |
| `cron-fleet-audit` | 存量 cron 体检与清理（取证三源、无用判据表、连带影响） |
| `weixin-delivery-loss-recovery` | 微信通道丢消息后的投递台账与补发流程 |

### 配置、模型与凭据

| Skill | 作用 |
|---|---|
| `hermes-config-management` | 配置文件治理、模型换版工作流、凭据轮换、MCP 注册与探针、备份迁移审计 |
| `hermes-dependency-audit-triage` | 依赖漏洞报告的定性处置：定位环境、去重、分"升级能修/上游未修" |
| `git-guard-secrets` | pre-commit 凭据守卫：只扫 staged 行、真凭据外置到 env |

### 升级、补丁与迁移

| Skill | 作用 |
|---|---|
| `hermes-upgrade-local-patches` | 升级后本地补丁的存档、幂等重放、冲突机械解决、只读预测 sha |
| `hermes-environment-migration` | 整机迁移清单（含 `~/.hermes` 之外的服务层，最容易漏） |
| `hermes-desktop-troubleshooting` | 桌面端栏目空白 / 更新后异常、更新锁自拒、升级安全闸、rollback-rebuild |

### 记忆与存储

| Skill | 作用 |
|---|---|
| `hermes-memory-maintenance` | 记忆压缩、写入审批、预算护栏、主题撤痕 |
| `hermes-memory-providers` | 记忆 provider 选型与自托管（hindsight / supermemory），含运行时运维与验证 |
| `hermes-session-store-recovery` | 会话库取证、WAL inode 守卫、transcript 清理、身份谱系 |
| `hindsight-memory-scrub` | 从长期记忆里彻底抹掉某个主题 |
| `hermes-trace-scrub` | 从 trace / 日志层抹掉主题残留并验证 |

### 网关、磁盘与视觉

| Skill | 作用 |
|---|---|
| `gateway-troubleshooting` | 网关起不来 / 通道不通，含微信恢复 |
| `safe-disk-cleanup` | 安全磁盘清理：量再动、唯一回滚点迁移不删 |
| `hermes-vision-config` | 视觉 provider 配置与模型探针 |
| `hermes-vision-setup` | 视觉能力接入的端到端验证（含中文字体渲染测试） |

---

## 三条贯穿全仓的纪律

1. **证据先于结论** — 每条判据都是可执行的命令，不是"检查一下"。
2. **改前备份，改后断言** — 生产改动前存基线（含 sha256），改后用独立方法复算比对。
3. **静默失败优先排查** — 能被下游发现的错误不是最贵的错误；不可见的失败才是。

---

## 安装

```bash
git clone https://github.com/YE2J/hermes-agent-ops.git
cd hermes-agent-ops

./scripts/install.sh ~/.hermes/skills          # 安装全部
./scripts/install.sh ~/.hermes/skills --force  # 覆盖已存在的
```

或手动复制单个 skill（每个目录自包含）：

```bash
cp -r skills/devops/hermes-cron-pipelines ~/.hermes/skills/devops/
```

---

## 目录结构

```
skills/
  autonomous-ai-agents/   # 配置 / 升级 / 记忆 / 会话 / 网关 / 视觉
  devops/                 # cron 管线 / 密钥守卫 / 记忆撤痕 / 投递恢复 / 磁盘清理
scripts/
  install.sh              # 安装脚本
docs/
  ARCHITECTURE.md         # 运维域全景与故障分类
  DEPENDENCIES.md         # 仓内脚本 vs 本机部署脚本
```

---

## 依赖

- **Hermes Agent** ≥ 3.x（`hermes cron` / `hermes config` / `hermes profile` / `hermes gateway`）
- Python 3.11+、SQLite 3.x
- macOS 优先（涉及 TCC 沙箱、launchd、`/Volumes` 外置盘等实测）；部分判据在 Linux 上需调整

## License

MIT — 见 [LICENSE](LICENSE)。

## 致谢

本仓使用 [Hermes Agent](https://github.com/NousResearch/hermes-agent)（MIT, Nous Research）的
CLI 与运行时。**不包含**任何官方 skill 的复制品或改写版——逐文件核对结果见 [NOTICE](NOTICE)。
