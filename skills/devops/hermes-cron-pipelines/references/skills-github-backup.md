# Skills 定时备份到 GitHub（watchdog 模式）

> 方法论演示（具体仓库名 / 账号 / 脚本名已泛化）。

把 `~/.hermes/skills` 定时同步到一个**私有** GitHub 仓库，作为技能库的灾备。
核心设计是 **watchdog no_agent**：有变化才说话，没变化就闭嘴。

---

## 架构

| 组件 | 位置 |
|---|---|
| git 仓库 | `~/.hermes/<private-backup-repo>`（remote origin → 私有 GitHub 仓，分支 main） |
| 脚本 | `~/.hermes/scripts/<backup_script>.sh`（no_agent watchdog 模式） |
| cron | 每周一次（`0 0 * * 0`），`no_agent=true`，`script=<backup_script>.sh`，`deliver=origin` |
| 凭据 | `~/.git-credentials`（格式 `https://USER:***@github.com`，权限 600） |
| 日志 | `~/.hermes/<private-backup-repo>/backup.log` |

---

## 脚本行为

1. `set -e`，cd 到 backup dir
2. `rm -rf skills && cp -R -L ~/.hermes/skills → backup/skills`
   （`-L` 解析 symlink，损坏链接 `2>/dev/null` 忽略）
3. **脱敏**：正则 + 环境变量值替换成 `<REDACTED>`
4. `git add -A`；若 `git diff --cached --quiet` → 无变化：写日志、**stdout 静默**
   （watchdog：不打扰用户）
5. 有变化 → commit `📦 Skills 自动备份 YYYY-MM-DD HH:MM`
6. 推送：从 `~/.git-credentials` 取 token，显式去代理后 push
7. stdout 输出「备份完成 + 仓库链接」→ cron 递送到聊天通道
8. 日志追加到 `backup.log`

---

## 关键坑 1：`jobs.json` 重建会**静默丢任务**

实测：配置文件被重建后，备份 cron 丢失且**无任何报错**——脚本和 git 仓库都还在，
只是没人调度了。6 周无备份（远端仓库最后提交停在某个日期）。

### 丢失检测信号（三条同时满足即可判定）

```bash
# ① cron 列表里找不到该任务
hermes cron list | grep -i backup        # 无结果

# ② cron 配置目录里也没有
grep -rl "<private-backup-repo>" ~/.hermes/cron/    # 无结果

# ③ 但脚本和 git 仓库仍然存在 → 说明是「调度丢了」不是「被删了」
ls ~/.hermes/scripts/<backup_script>.sh
ls ~/.hermes/<private-backup-repo>/.git
```

再叠加一条**积压信号**：

```bash
cd ~/.hermes/<private-backup-repo> && git status -s   # 有未提交变更 = 很久没同步
```

### 恢复顺序

1. **手动跑一次脚本** —— 一次 flush 积压 + 验证 token / 推送 / 递送端到端链路
2. **验证远程同步**：`git ls-remote origin main` 与本地 HEAD 一致
   （`git fetch origin main && git status -sb` 复核）
3. **重新注册 cron**（见下）

> **手动跑一次即验证全部**，比只看配置更可靠
> （token 可能失效、仓库可能改名、网络代理可能变化、解释器路径可能变）。

---

## 关键坑 2：镜像 ≠ 主目录，**禁止手动全量覆盖**

镜像经过脱敏，因此与主目录「内容不同」是**正常的**——多数是**有意的脱敏差异**，不是漂移。

实测一次全量比对（240 vs 240）：

| 差异类型 | 数量 | 真相 |
|---|---|---|
| 两者都有但内容不同 | 26 | 其中 12 个是镜像的脱敏版 |
| 仅镜像有 | 5 | `cp -R` 不删旧文件（主已移入 `.archive/`，镜像留历史副本） |
| 仅主有 | 5 | 新建还没同步过，等 cron |

**⚠️ 危险**：主目录里有 12 份明文密钥（各服务的 token / key）。
**手动 `cp` / `rsync` 全量覆盖，会把这 12 份密钥推到 GitHub。**
实测差点踩：起因只是"要把某个 skill 同步到镜像"，核查范围后才发现多数差异是脱敏。

### 差异对照表

| 现象 | 真相 | 处置 |
|:--|:--|:--|
| 镜像与主内容不同 | 脱敏差异 或 主较新 | **不做**，等 cron 同步 |
| 镜像行数少于主 | 脱敏变短 / 主较新 | 等 cron |
| 「仅镜像有」的 skill | `cp -R` 不删旧文件 | 无害 |
| 「仅主有」的 skill | 新建还没同步过 | 等 cron |

**需要立即同步时**：跑备份脚本本身（自带脱敏），**绝不要 `cp` / `rsync` 手动拷**。

---

## 关键坑 3：脱敏自检可能是**假绿**（这条最容易出事）

一个看起来完备的脱敏流程，仍可能漏掉真实凭据。实测案例：

### 假绿的成因

脚本的自检逻辑是「收集 `.env` 里所有 `KEY=value` 的 value → 检查这些 value 是否出现在待推送文件里」。
这个逻辑**只覆盖了 `.env` 形式的凭据**，于是漏掉了：

| 漏掉的载体 | 为什么漏 |
|---|---|
| **URL 内嵌 token**（`https://api.x.com?token=xxx`） | 不是 `KEY=value` 形态，未被收集 |
| **独立凭据文件**（`~/.hermes/.env.<service>`） | 不在 `.env` 里，未被收集 |
| **Git 凭据文件里的 PAT** | 不在 `.env` 里，未被收集 |
| **脚本内联硬编码** | 不是 env 变量，未被收集 |

结果：自检报告「0 命中」，但实际有 4 个文件含真实凭据，且**已推送到远端 commit**。

### 正确的扫描要三路独立

```bash
# ① 已知 token 值：把每个已知凭据的**真实值**拿出来，在待推送目录里全文搜
#    （覆盖 URL 内嵌、任意载体）
grep -rlF "$KNOWN_SECRET_VALUE" ./skills

# ② 高熵串：扫可能的 token 形态
grep -rEn '(ghp_|github_pat_|sk-[A-Za-z0-9]{20,}|Bearer [A-Za-z0-9_\-\.]{20,}|\?token=)[A-Za-z0-9_\-\.]{16,}' ./skills

# ③ 载体形态：扫 URL 参数与赋值形态
grep -rEn '\?(token|api_key|access_token|key)=[A-Za-z0-9_\-]{12,}' ./skills
grep -rEn '(TOKEN|API_KEY|SECRET|PASSWORD)\s*=\s*["'\''][A-Za-z0-9_\-]{16,}["'\'']' ./skills
```

**关键**：①（已知值）与 ②（形态）必须**独立**。只用形态扫描会漏掉低熵的自定义 token；
只用已知值扫描会漏掉新出现的凭据。

### 验证扫描本身有效

改完扫描逻辑后，**必须用一个已知会命中的样本验证扫描器仍然有效**——
否则"0 命中"同样可能是扫描器坏了。

---

## 重新注册 cron 模板

```
schedule: "0 0 * * 0"
no_agent: true
script: <backup_script>.sh     # 相对路径默认解析到 ~/.hermes/scripts/
deliver: origin                 # 有变更时通知；无变更 watchdog 静默
name: "Skills 备份到 GitHub"
```

---

## 备注

- 同类「配置/技能定时备份」都该注册为 **watchdog no_agent** 模式：
  stdout 空 = 静默，非零退出 = 错误告警。
- 曾因配置文件重建丢任务 → 把**任务 ID 和恢复要点**写进 memory，方便下次直接恢复。
- 备份仓必须**私有**。技能库内容可能含私有路径与业务细节，
  即便脱敏也不适合公开。
