---
name: hermes-dependency-audit-triage
description: Use when 用户贴出依赖漏洞审计报告要定性处置。定位环境、去重、分「升级能修/上游未修」、给选项表。
version: 1.1.0
author: Hermes (default profile)
license: MIT
platforms: [macos, linux]
metadata:
  hermes:
    tags: [hermes, security, dependency, cve, audit, osv]
    category: autonomous-ai-agents
    related_skills: [hermes-upgrade-local-patches, hermes-config-management, hermes-upgrade-local-patches, hermes-environment-migration]
---

# Hermes 自身依赖漏洞报告：定性与处置

## When to Use

- 用户粘贴「安全审计」输出（桌面端 命令中心 → 维护 →「安全审计」，或 CLI `hermes security audit`）并要你处理
- 要判断 Hermes 这批 CVE/告警有多严重、能不能修、要不要升级
- 要回答「这个包为什么在这、被谁拉进来的」

## 铁律

1. **报告里的 `[venv]` = 跑审计那个进程的 import path，不是源码 checkout 的开发 venv。** 本机并存至少两套：`~/.hermes/hermes-config-management, hermes-upgrade-local-patches/venv`（源码 checkout，常见 py3.11）与 `~/.hermes/installs/<install>/environments/<env>/venv`（安装管理器建、**运行中的 agent 真正加载**，常见 py3.14）。两者 pin 几乎一致，**只有个别包版本不同** → 认错环境会把结论说反、把 dev venv 的漂移当成报告的漂移。
   - **唯一可靠判别法：拿报告里的 `across N component(s)` 去比对每个候选环境 `len(list(importlib.metadata.distributions()))`，N 对上的才是被扫环境**；再用报告里有差异的那个包版本（例如 tornado）做二次确认。
   - 活动环境由 `~/.hermes/installs/<install>/facts.json` 的 `packages.venv.environment` 指定；`environments/` 下通常还躺着**上一个环境（同样中招，仍在盘上）**，属清账项而非覆盖漏洞。
2. **该工具只扫 3 个来源**（`hermes_cli/security_audit.py` 的 `_discover_components`）：运行环境已装包 + `~/.hermes/plugins/*/` 的精确 pin（`requirements.txt` / `requirements-dev.txt` / `pyproject.toml`）+ `config.yaml` 里 pin 了版本的 `npx`/`uvx` MCP 包。→ **别的 venv（`venv_cron` / `venv_stock` 等）不在射程内，是设计而非漏扫**，不要当成覆盖面缺陷上报。
3. **GHSA 与 PYSEC 是同一批漏洞的双编号**：报告条目数约为真实漏洞数的两倍。汇报必须给「去重后 N 个」，否则数字虚高一倍。抽 `(严重度, 包, 版本, ID)` 后在 Python 里 dedupe/分组，不要目测。
4. **「升级能不能修」只认 `origin/main` 的 pin，不认「最新版本号」。** 报告里的 `fixed in:` 是修好该漏洞所需的版本；上游 `pyproject.toml` / `uv.lock` 若仍是旧版本 → 升级也清不掉，属「上游未修」。先 `git fetch` 再比。
5. **不要在 Hermes 自己的运行环境里手改包。** install 环境由 uv 管理（`.../workspace/uv.lock` + `facts.json` 的 `stamp`），手工 `uv pip install` 会让 stamp 与实际不符 → 下次环境重建/升级被回退。任何写操作都要用户单独放行，且先备份清单 + 记账 + 重跑审计贴真实输出验收。
6. **空口「严重」没有意义，每条要落到「本机能不能走到」。** 实测有效的暴露面事实：`h2` / `wsproto` 未装 → HTTP/2、WebSocket 类不成立；`socksio` 装了但只有配了 SOCKS 代理才走；本地 stdio MCP ≠ StreamableHTTP 服务端；自签自验的 JWT（自家签、自家验）需存在「校验外来 token」的入口才成立。查不到的暴露面一律标 ⚠️ 未验证，别当已验证。

## 流程（顺序即做法）

| 步 | 动作 |
|:--|:--|
| 0 | **溯源**：报告首行 `=== security-audit started` 与 `Found N ... across M component(s)` 出自 `hermes_cli/security_audit.py`（`_render_human`）；桌面端入口是 `POST /api/ops/security-audit`（`hermes_cli/web_routers/ops.py`）。链路写清后再谈处置 |
| 1 | **定位被扫环境**：铁律 1 的 N 判别法；同时列出全机所有 venv 作为对照 |
| 2 | **去重分组**：`(严重度, 包, 版本, ID)` → 表；给出真实漏洞数 |
| 3 | **反查依赖来源**：遍历所有 dist 的 `requires`，建 name → required-by 映射，说清每个包是谁拉进来的（决定能不能换） |
| 4 | **查暴露面事实**：相关 extras 装没装、进程实际加载什么、有没有对外入口 |
| 5 | **与上游对表**：把「现在 / 报告要求 / origin/main」三列并排，切成「升级能清」与「上游未修」两组，并数出各清几条 |
| 6 | **出选项表 + 推荐 + 默认项**（见下） |

## 呈现格式（该用户口径）

- **表格优先**；先白话分层讲「这是什么」，再给「要我做什么」；自用精简、对外详细。
- 选项表列固定为 `# | 方案 | 清掉多少 | 风险 | 我的倾向`，**推荐排第一**，并显式写明「无回复默认走哪项」——默认必须是**零写操作**的那项。
- 涉及修改多个对象时**一次只推进一个**，给编号选项等用户确认，不一次性铺开执行。
- 自己上一轮判断错了要**在回复开头显式更正**（用户重诚实，错判不更正比错判更糟）。
- 附带发现（doc bug、旧环境占盘、lock 与 venv 漂移）照实列出，但**不要擅自扩大执行范围**。

## Pitfalls

- 「数量对不上」先怀疑**环境认错**，再怀疑工具口径。报告里的版本是**审计那一刻**的值，与本机现况可能微差（例如 venv 未与自己的 lock 同步）。
- 桌面端中文把「安全审计」描述成「扫描配置与技能中的风险设置」，实际是**供应链 OSV 扫描** → 别照抄 UI 描述当结论（可提上游）。
- 数据源是 OSV.dev（`api.osv.dev`）：`OSV batch query failed` 是**审计失败**，不是「无漏洞」；报零条前先确认查询真的返回了。
- 上游有「看起来相关」的依赖 bump commit 不代表覆盖你这条：必须 `git show <commit> -- pyproject.toml` 看它改的是哪个 extra 的 pin（同一个包在不同 extra 里可能被钉成不同版本）。
- 「上游已修」要落到具体版本与依赖闭合：换大版本前先核 PyPI 元数据（例如某包新版本精确要求它的配套包同版本、某个 companion 只在特定平台需要），否则给出的修复命令是错的。
- **自指 sha 陷阱**：在文档里声明「本文件 sha256」必然失效——你是先算 sha 再回写该行，写完整文件已变。正解：只声明**去尾行算法**（`sed '$d' <文件> | shasum -a 256`，macOS 无 `head -n -1`，会报 `illegal line count`）+ 附这条校验命令；需要整文件指纹就另存 `.sha256` 侧车。本次实测三席（qwen/minimax/终裁）围绕一个 `aafa95a1…` vs `703a2d08…` 的假冲突互相打了一轮，根因就是发起方自己写的自指 sha。
- **「审计 44 条」≠「全机无风险」**：`~/.hermes/hermes-config-management, hermes-upgrade-local-patches/venv`（源码 checkout 的开发 venv）常年带着**同一批旧漏洞包**，它不在审计射程内；`venv_cron` / `venv_stock` 同理。汇报时必须把这层说清，否则用户会以为清完就是零风险。反过来也别把它当「漏扫缺陷」——见铁律 2。
- **`hermes_upgrade_guard.sh` 两个反直觉点**（每次读它结论前先记住）：①**成功即静默**——FAIL=0 时 `rc=0` 且 stdout **0 字节**，明细只写 `~/.hermes/logs/upgrade_guard.log`；拿 stdout 判「没输出=脚本坏了」是错判（本次实测差点如此）。②**白名单随版本变，读结论前先 `shasum` 认版本**：2026-10-17 之前的版本只认 `pre-update-*` / `pre-migration-*`，于是 `hermes-backup-*.zip`、家目录根的同名 zip、`~/.hermes/kanban.db`(+`-wal`/`-shm`)、`backups/*.bak*` 这些 644 凭据级文件**永不报警、永不 `--fix`**；本机升到 L4b 版（守卫 sha `b6de5fc1…`）后这些已覆盖，但**仍不碰 `installs/*/environments/*`**（4 个 755 属脚本外，需另开工单）。别把老版本的结论套到新脚本上。

## 参考

- `references/env-and-pin-inventory.md`：环境清点、组件数比对、依赖反查、与上游对版本的现成脚本。
