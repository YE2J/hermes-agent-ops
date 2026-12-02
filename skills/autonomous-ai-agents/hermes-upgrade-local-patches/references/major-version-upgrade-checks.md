# 跨大版本升级的额外检查

同 minor 内的 commit 增量升级通常只需「恢复补丁 + 重启」。**跨大版本**（minor 号变化，或一次进步数百 commit）要额外核下面 4 样 —— 每一样都**静默出错**，不会在升级当场报错。

## 1. venv 内被改过的第三方包（最容易被忘）

改在 venv 里的包文件不在 git 里，`git status` 看不见；升级或重建 venv 会把它**静默回退**，要等生产 cron 集体报错才发现。

```bash
ls ~/.hermes/venv_cron/lib/python*/site-packages/<包>/<文件>      # 先确认路径存在
grep -n "<被改那一行的特征串>" ~/.hermes/venv_cron/lib/python*/site-packages/<包>/<文件>
```

- 判据：期望值必须仍在（例：SDK 默认端点指向可用域名，而非已失效的旧域名）。
- 重放来源用该修复自己的 patch（`~/.hermes/tasks/backups/` 下），**不要凭记忆重写**。
- 本机有多套自建 venv（业务、cron、工具链），每套都要过一遍。

## 2. config schema

```bash
hermes config get memory.provider             # 期望升级前的值（本机 hindsight）
hermes config get updates.pre_update_backup    # 期望 full
```

并确认自定义段结构完整（本机：模型军团 profile、`moa:` 参考席与 preset）。

## 3. plugins / MCP

大版本的 commit 里常有大量 plugin-catalog 变动。确认既有 MCP 仍注册、没有新增 `disabled`。

## 4. cron jobs

```bash
hermes cron list | wc -l       # 与升级前条数一致
```

关键 job（采集/门禁/巡检类）的 `state` 仍为 scheduled/enabled；为门禁/自检新建的 job 也在。

## 回滚弹药（升级前就该确认存在）

| 项 | 位置 |
|:--|:--|
| 官方升级前备份 | `updates.pre_update_backup = full` → 产物在 `~/.hermes/backups/` |
| 自建 patch | 升级前导出的完整工作区快照（SKILL.md「升级前」节） |
| sha256 基线 | `~/.hermes/tasks/backups/upgrade_baseline_<date>.md`，升级后逐条对照 |

## 三层验收的判据

| 层 | 判据 |
|:--|:--|
| 静态 | 特征串命中 + `ast.parse` + 依赖符号齐 + patch 对官方副本重放 sha **逐字节一致** |
| 逻辑 | 用**升级后的新代码**重跑该补丁的逻辑回归脚本：真实输入、期望 SKIP/PROCEED **双向**都出现，且空输入路径不报误导 warning |
| 端到端 | 真实轮次里出现该补丁独有的日志行，且其计数按预期变化（不是靠「没报错」推断） |

逻辑层不需要用户配合，升级后应当场做掉；端到端才需要用户触发（切 provider、发消息等）。把三层混成一句「升级完成、补丁都在」是常见的过度声明。
