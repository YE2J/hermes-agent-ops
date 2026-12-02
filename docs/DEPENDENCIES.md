# 依赖说明：仓内脚本 vs 本机部署脚本

本仓 skill 文档里的命令分三类。

---

## 一、仓内自带脚本（开箱可用，21 个）

位于各 skill 的 `scripts/` 目录，随仓库分发：

| 脚本 | 所属 skill | 作用 |
|---|---|---|
| `cron_log_helper.sh` | `hermes-cron-pipelines` | 可 source 的 bash helper：`cron_log_init` / `cron_log_finish` / `cron_log_tail` / `cron_log_error` |
| `cron_log_cleanup.sh` | `hermes-cron-pipelines` | `cron_push_log` 保留期清理（每周） |
| `cron_progress_digest.py` | `hermes-cron-pipelines` | 从 cron 日志汇总进度摘要 |
| `delivery_retry.sh` | `hermes-cron-pipelines` | 异步重试队列（指数退避） |
| `cleanup_delivery.sh` | `hermes-cron-pipelines` | 投递队列维护（已废弃，保留供迁移参考） |
| `dns_harden.sh` | `hermes-cron-pipelines` | macOS launchd 环境下的 DNS 预热 |
| `ilink_health.sh` | `hermes-cron-pipelines` | 投递通道连通性健康检查 |
| `predict_replay_sha.py` | `hermes-upgrade-local-patches` | **只读**预测补丁重放后的 sha256（不改文件） |
| `split_patch_by_file.sh` | `hermes-upgrade-local-patches` | 把多文件 patch 拆成单文件 patch |
| `post-upgrade-check.sh` | `hermes-desktop-troubleshooting` | 升级后体检（每个本地补丁一行特征串检查） |
| `update-lock-probe.py` | `hermes-desktop-troubleshooting` | 探测更新锁状态 |
| `update-lock-selfrefusal-repro.py` | `hermes-desktop-troubleshooting` | 更新锁自拒行为的可复现脚本 |
| `mcp_http_probe.py` | `hermes-config-management` | MCP HTTP server 探针 |
| `mcp_stdio_probe.py` | `hermes-config-management` | MCP stdio server 探针 |
| `model_list_probe.py` | `hermes-config-management` | 列出某 provider 的真实模型 ID |
| `provider_endpoint_audit.py` | `hermes-config-management` | provider 端点与凭据状态审计 |
| `wal_inode_monitor.py` | `hermes-session-store-recovery` | WAL inode 悬空监视 |
| `scrub_traces.py` | `hermes-trace-scrub` | 从 trace / 日志层抹除主题 |
| `verify_traces.py` | `hermes-trace-scrub` | 验证抹除是否彻底（含二进制巧合检测） |
| `probe_vision_models.py` | `hermes-vision-config` | 视觉模型可用性探针 |
| `test_vision_provider.py` | `hermes-vision-setup` | 视觉能力端到端测试（含中文字体渲染） |

用法示例：

```bash
python3 skills/autonomous-ai-agents/hermes-upgrade-local-patches/scripts/predict_replay_sha.py --self-check
bash skills/devops/hermes-cron-pipelines/scripts/cron_log_helper.sh --help
```

---

## 二、依赖本机环境的脚本（需自备）

以下脚本名在文档中出现，属于**用户自建的本地运维脚本**，不在本仓分发范围内。
它们在文档里的作用都有说明，可按自己的环境写等价实现：

| 脚本名 | 作用 |
|---|---|
| `trade_day_gate.sh` | 交易日门禁：非交易日跳过采集、不调 python、不写库 |
| `memory_snapshot.sh` | 记忆库快照（写 MEMORY/USER 前必跑） |
| `skills_sha_baseline.py` | 记录/比对 skill 库文件的 sha256 基线 |
| `restore_local_patches.sh` / `restore_all_local_patches.sh` | 升级后幂等重放本地补丁 |
| `post_update_patch_check.sh` | 升级后补丁体检（与仓内 `post-upgrade-check.sh` 同类，命名因本机习惯不同） |
| `hindsight_backup.sh` | 长期记忆库备份 |
| `kanban_guard_assert.py` | 看板守卫断言 |
| `home_usage.sh` | 主机用量巡检 |

> 这些是**接口约定**而非打包依赖：文档写的是"跑这个脚本拿到证据"，
> 具体实现可以换成任何等价的取证手段。核心纪律是「先取证再声明」，
> 而不是「必须用某个脚本」。

---

## 三、业务侧脚本（刻意不公开）

以下脚本属于某个具体业务数据系统的采集/报表实现，**刻意不随本仓分发**，
但它们在文档里被当作**教学案例**引用：

| 类别 | 说明 |
|---|---|
| 每日晨报（`daily_morning_report_v*.py` / `.sh`） | 业务报表实现；可迁移的**方法论**（降级三档、单脚本直查 DB、`deliver=origin`）保留在文档里 |
| 月度 DB 备份（`db_backup_monthly.sh`） | 同上 |
| 论文监控（`arxiv_qfin_daily.py`） | 特定数据源的监控脚本 |
| 私有备份仓脚本 | 私有备份仓的同步脚本 |

---

## 四、运行时依赖

| 依赖 | 版本 | 用途 |
|---|---|---|
| Hermes Agent | ≥ 3.x | `hermes cron` / `hermes config` / `hermes profile` / `hermes gateway` / `hermes doctor` |
| Python | 3.11+ | 多数 scripts |
| SQLite | 3.x | 会话库取证、`cron_push_log` 查询 |
| macOS | 优先 | 涉及 TCC 沙箱、launchd、`/Volumes` 外置盘的实测；Linux 上部分判据需调整 |

`predict_replay_sha.py` 与 `provider_endpoint_audit.py` 读 `~/.hermes/` 下的配置与 git 仓库，
只读不写。它们在你的机器上跑才有意义，仓内分发是为了让方法可复用。
