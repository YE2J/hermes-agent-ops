---
name: git-guard-secrets
description: Use when 给目录建 git 版本控制、或写 pre-commit 凭据守卫时。含实测踩过的误报与漏报。
version: 1.0.0
author: Hermes (default profile)
license: MIT
metadata:
  hermes:
    tags: [git, security, secrets, pre-commit, cron, 备份]
    related_skills: [hermes-upgrade-local-patches, hermes-config-management, hermes-memory-maintenance, safe-disk-cleanup]
---

# 本机脚本目录的 git 版本控制与凭据守卫

## 本机现状（2026-11-09 建立）

| 目录 | 追踪文件 | 保护对象 |
|:--|--:|:--|
| `<PROJECT_DIR>/scripts/` | 106 | 26 个被 cron 调用的生产脚本 |
| `~/.hermes/scripts/` | 226 | 14 个被 cron 调用的生产脚本（fallback500 门禁、wiki 索引门禁、kanban 守卫、pending 处理器等） |

- **均只做本地提交，不 push 远端**（对外发送不在自动授权范围）。
- 自动快照：cron `<JOB_ID>`「业务域脚本Git快照」，每日 20:40 → `~/.hermes/scripts/quant_scripts_git_backup.sh`（覆盖两仓，有变更才提交）。
- 两仓各装一份 `pre-commit` 守卫（sha 一致）：`~/.hermes/scripts/.git/hooks/pre-commit`。

## 铁律

1. **不要给 `<PROJECT_DIR>` 整体 `git init`**：该目录 52 G（14 G DB + 35 G backups_local + 2.1 G data + 多个 venv）→ git 会灾难性膨胀。只给需要的子目录建仓。
2. **守卫的「长 hex 裸串」规则必须带语境条件**（同一行含 token/secret/password 等关键词才命中），否则 sha256 基线（`WANT=` / `sha256=` / `digest`）会被误伤 → 真实提交被卡死。
3. **Bearer 规则要跳过两类非凭据**：① 含 `...` 的脱敏串；② **只含 `{"alg","typ"}` 的公开 JWT header**（`eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9`，base64 解出来只有算法与类型，无签名无密钥）。用实现式判定（`base64.urlsafe_b64decode` 后 `json.loads` 看有无 `alg`+`typ`），**不要用负向正则 lookahead** —— 组合 `(?i)` + 嵌套否定很容易写错（实测踩过）。
4. **AWS 官方示例 key `AKIAIOSFODNN7EXAMPLE` 要排除**（`AKIA(?!IOSFODNN7EXAMPLE)[0-9A-Z]{16}`），否则误伤测试用例。
5. **守卫只扫本次暂存的 added 行**（`git diff --cached --unified=0`），否则历史代码会永久阻塞提交。
6. **真凭据必须外置到 env / 凭据文件**，不能靠「反正不上传」。本机标准：`~/.hermes/.env.<vendor>`（`API_TOKEN`）、`~/.hermes/.env.<vendor2>`（`PAT` / `BOT_TOKEN`）。判定标准：脚本里出现 `token=os.environ.get(...)` 或读 `.env` 文件即为合规。
7. **凭据外置后必须实测**：`py_compile` + 扫全目录残留 + 反向验证守卫仍能拦真凭据。**只做正向（提交成功）不算验证**。
8. **守卫上线前必须做反向验证矩阵**（真凭据要拦 + 正常代码要放行）。本机实测 7/7：Coze PAT / AWS AKIA / GitHub gh / `token=` 硬编码 → 拦；公开 JWT header / env 读取 / sha256 基线 → 放行。
9. **调试脚本里的凭据同样要清**：本机 13 个调试脚本含 Coze PAT/Tushare token，虽然被生产引用数=0，但一旦建仓将来 push 就是泄露面。改法：加 `_read_coze_cred()` 之类的 helper 读 env。
10. **`$var（中文）` 会被并进变量名** → 写 `${var}（中文）`。本机 `quant_scripts_git_backup.sh` 首次实跑就踩到：`log "已提交 $SHA（…）"` 报 `SHA…: unbound variable`。
11. **建仓前先查上层是否已有 git 仓**（嵌套仓会让上层 `git add -A` 行为诡异）。本机 `<PROJECT_DIR>` 与 `~` 都非 git 仓，`<PROJECT_DIR>/scripts` 与 `~/.hermes/scripts` 各自独立成仓。
12. **`.gitignore` 模式要覆盖多种后缀**：`*.bak` / `*.bak-*` / `*.bak_*` / `*.bak.*` / `*.bak2-*` —— 实际文件名有 `.bak.20261017`、`.bak2-20261017`、`.bak.2` 等多种形式，只写一两种会漏。

## 常用命令

```bash
# 状态
cd <PROJECT_DIR>/scripts && git log --oneline -3 && git status -sb
cd ~/.hermes/scripts && git log --oneline -3 && git status -sb

# 手动触发自动快照
bash ~/.hermes/scripts/quant_scripts_git_backup.sh
tail -5 ~/.logs/quant_scripts_git_backup.log

# 守卫自测（期望被拒）
cd ~/.hermes/scripts
echo 'PAT = "pat_IEwnbKxbNNgV1zsAGLTFVsmUya5ExH7vV7xLkfFBCzhKxzCVehYh6DPr8GsJtivW"' > _t.py
git add _t.py && git commit -m test    # 期望被拒 rc=1
git rm --cached _t.py && rm _t.py

# 凭据残留扫描（真凭据口径，排除 noqa 标记的测试样例）
grep -rnE "pat_[A-Za-z0-9]{40,}|cztei_[A-Za-z0-9]{50,}|bce4e5e22ddef" \
  --exclude-dir=.git <PROJECT_DIR>/scripts ~/.hermes/scripts 2>/dev/null | grep -v "noqa: secret"
```

## 备份位置

- 凭据外置前的原文件：`~/.hermes/tasks/backups/quant-scripts-gitinit-20261109_172751/`
- 报告：`~/.hermes/tasks/reports/20261109_脚本版本控制与凭据治理.md`
