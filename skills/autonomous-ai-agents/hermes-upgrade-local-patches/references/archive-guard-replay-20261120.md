# 案例：看板归档审核环补丁（P5 五文件组）重放全过程

2026-11-20 执行卡 t_97afb718。**上游 HEAD `ae2a81ccc0`**。本次是「多文件组补丁整体丢失」的完整重放，涵盖从预检到三层验收的全链路判据与两个踩坑。

## 背景与起点

上游连续升级（2026-11-16/19）覆盖了这 5 个文件 → 补丁整体丢失（不是上游漂移）。

```
$ cd ~/.hermes/hermes-agent && git rev-parse HEAD
ae2a81ccc00e9b7c06301523e5bb09608397149c
$ git status --porcelain -- <5 个 P5 文件>
（空 = 与 upstream HEAD 逐字节相同 = 补丁不在了）
```

特征串命中数**全部为 0**：`_archive_guard` / `archive_task_ex` / `Override the archive review gate` / `review_policy` / `archive_rejected`。

**独立「之前」证据的好做法**：Step 0 备份了 5 个文件副本 → 事后直接对备份副本 grep 特征串，即得到「重放前命中 = 0」的硬证据，不必只靠卡面转述。

## 五文件组（原子改动，不可拆单文件 apply）

| 文件 | 特征串 |
|:--|:--|
| `hermes_cli/kanban_db.py` | `_archive_guard` |
| `hermes_cli/kanban.py` | `archive_task_ex` |
| `hermes_cli/kanban_parser.py` | `Override the archive review gate` |
| `hermes_cli/kanban_db_connect.py` | `review_policy` |
| `plugins/kanban/dashboard/plugin_api.py` | `archive_rejected` |

拆成 5 次单文件 apply 会各自失败 → **必须一次 apply 落 5 文件**。

## 重放 sha：5/5 与预测值逐字节一致

| 文件 | 重放前 | 重放后（实测 = 预测） | 旧基线 | 漂移 |
|:--|:--|:--|:--|:--|
| kanban_db.py | `9988bf33…` | `d40f8d11a02ff22ea7f72f12a96e85a491ea042727fbe6a9b3e70a02177a8bc3` | `554e0ed8…` | 是 |
| kanban.py | `5749a1ed…` | `978c9f88419442c32b97f039e3c063f3653e3defdccd804257b982fc3c5c2133` | `5f59d354…` | 是 |
| kanban_parser.py | `bad21470…` | `f4da178c7c6dc1fb51be6ccbf3e48220cd700d006e495190239fb0c6c7d926d1` | `f4da178c…` | **否（零漂移）** |
| kanban_db_connect.py | `4b6e14bd…` | `612e69e207993a0f45db9f3a8378b85d6db583aed29322cb3fa26272e5f8a97b` | `612e69e2…` | 是 |
| plugin_api.py | `551b7236…` | `c2f2c9758a72853466ab96ecc9d9a1d7ccf1cce9d60c0acfec3a8c389f0ff4b5` | `3ec467b1…` | 是 |

**零漂移的那个（`kanban_parser.py`）是天然锚点**：重放后 sha 精确等于旧基线 → 证明重放路径正确。其余 4 个因上游碰过同文件（但未碰 hunk 区）而必然变。

## 铁律 21 的硬验证（本次用的最强判据）

不只看 diff，而是**把 patch 重放到一份 pristine HEAD 副本上，逐字节比对现网工作区**：

```bash
TMP=$(mktemp -d "$SCRATCH/p5verify.XXXXXX")
for f in $FILES; do mkdir -p "$TMP/$(dirname $f)"; git show "HEAD:$f" > "$TMP/$f"; done
( cd "$TMP" && git init -q . && git apply -p1 <patch> )
for f in $FILES; do
  a=$(shasum -a 256 "$TMP/$f" | awk '{print $1}'); b=$(shasum -a 256 "$f" | awk '{print $1}')
  [ "$a" = "$b" ] && echo "MATCH $f" || echo "DIFF $f"
done
```
结果：5/5 MATCH（`all_match=1`）→ **现网工作区 == 上游 HEAD + 补丁，逐字节**。上游新增逻辑不可能被吃掉（每一行都来自 HEAD 或补丁）。

补充：diff 统计 +361/-10，**10 行删除全是补丁自身的签名替换**（旧 `archive_task` → 新 `archive_task_ex`），不是上游功能被抹。

## 归档 patch 必须与现网代码零差异

归档 patch 是**下次的重放凭据**；若它与现网有差异，下次重放出来的会比现在旧。

```bash
grep '^+[^+]' <archived.patch> | sort > /tmp/a
git diff HEAD -- <files> | grep '^+[^+]' | sort > /tmp/b
diff -q /tmp/a /tmp/b   # 本次：346 vs 346，全等
```
本次 346 = 346 全等 ✅。归档 patch 仍带 5 个 `index` 行 → 下次升级可用 `git apply -3` 三方合并。

## 两处基线刷新（诊断侧 + 恢复侧）

只改 `S5A/S5B/S5E` 三行 sha（`S5C/S5D` 零漂移故值不变）。验证：

```bash
diff -u <备份脚本> <现网脚本> | grep -E '^[+-][^+-]'   # 恰好 3 行
diff <(grep '^P5[ABCDE]=' A.sh) <(grep '^P5[ABCDE]=' B.sh)   # 两处字面一致
```
特征串登记行（`P5FEAT_A…E` / `K5A…E`）不动。

**恢复侧用特征串判在位（不是 sha）** → 上游漂移不会导致重复 apply。`restore_local_patches.sh --dry-run` 输出 `SKIP … 特征串在位 → 不重放`，且「将执行」清单**无 P5 条目** → 无重复打补丁风险。

## 行为层验收：脚本自带红证明

`~/.hermes/scripts/kanban_guard_assert.py`（跑在一次性副本库）→ `PASS 11/11 FAIL 0`，含：
- **D1/D2 红证明**：把触发器换成缺 `consecutive_failures`/NULL-policy 检查的 probe DDL → 一致性检查**确实变红并报出样本 id** → 判据不是恒真。

## CLI 层验收：测入口点而非库函数

CLI 实际走 `hermes_cli/kanban.py:1140` → `kb.archive_task_ex(conn, tid, force=, reason=, actor="cli", entrypoint="cli")`。
直调它，在生产库副本上跑 **6 项双向用例**：

| 用例 | 期望 | 实测 |
|:--|:--|:--|
| 未评审 + policy=required | 拒 | `ok=False failed='A'`；archive_rejected 事件 1 + comment 1；状态仍 done |
| 有 review_requested 无批准痕迹 | 拒 | `ok=False failed='A'` |
| 有真实批准痕迹 | 放行 | `ok=True`；状态 → archived |
| `--force --reason` | 放行 | `ok=True`；状态 → archived |
| `--force` 无 `--reason` | 拒 | `ok=False failed='A'`；状态仍 done |
| `review_policy=legacy` | 放行 | `ok=True`（`gate bypassed by policy`） |

拒绝 3 + 放行 3 → **双向都出现**，不是单向恒真。

### 造夹具的两个坑

1. `task_events` 的列是 **`payload`(TEXT) + `created_at`(INTEGER)**，不是 `message` / 字符串时间。
2. 批准痕迹判据是 `payload LIKE '%<批准语>%'`，常量 `_REVIEW_APPROVED_NOTE`（脚本里 `NOTE = "Review approved without additional evidence."`）→ 夹具必须照抄这个 payload 结构（`json.dumps({"result": None, "summary": NOTE})`），否则「有批准→放行」会假失败。

## 两个环境坑

1. **kanban worker 上下文里 `hermes kanban <mutating>` 被 CLI 自身拦下**（`delegate_task child contexts cannot mutate Kanban tasks via the CLI`），`attach`/`complete` 同理 → 改用 `kanban_attach`/`kanban_complete` 工具通道。也别指望 `hermes kanban create` 能造夹具。
2. **delegated-child fence 会把 `~/.hermes` 下的 DB 连接变成只读**（`kanban_path_is_fenced`）：`connect()` 返回 `mode=ro` → 写入报 `attempt to write a readonly database`。**副本要放在 `~/.hermes` 之外**（本次用 `mktemp -d` 在系统 temp，与 assert 脚本的 `tempfile.mkdtemp()` 同一位置）。

## 生产库未被改动的判据（别用总行数）

卡面写「生产库 `COUNT(*) = 683`」，实测：Phase A 执行前就是 **685**（本卡自身 running + 一张既有 todo 卡），收尾创建 Phase B 跟进卡后 **686**。

**真正的不变量**（这四项本次全部成立）：

| 不变量 | 值 |
|:--|:--|
| `status='archived'` 行数 | 683（未变） |
| `status='done'` 行数 | 0（未变） |
| `task_events` 中 `kind='archived'` 数 | 559（未变） |
| 测试夹具泄漏行数（`id LIKE 't_p5_cli_smoke%'`） | 0 |

总行数会被**看板记账写**（建卡 / 评论）推高 → 不能当判据。生产库文件 sha256 在所有 Phase A 动作期间恒为 `7eb3c1bd…`，只在收尾阶段因 `kanban_create`/`kanban_comment` 变为 `826a1e2d…` → 那是看板记账，不是业务数据变更。

## 收尾必查：运行中的 gateway 还是旧代码

```
补丁 mtime:            2026-11-20 07:51:30
gateway 进程启动:      2026-11-19 20:08:32   ← 早于补丁
```
→ **CLI 路径已生效**（每次调用新起进程，直接吃工作区代码），但 **dashboard 插件路径（`plugin_api.py`，跑在 gateway 内）仍绕过 condition A** → 重启 gateway 是**必需**步骤，不是可选。

重启约束见 SKILL.md 铁律 20/22：**不得**用 `launchctl kickstart -k`（不在护栏拦截名单，会真把网关 SIGTERM 掉），要用 `bootout`+`bootstrap` 合成一条原子脚本 + `subprocess.Popen(..., start_new_session=True)` 脱离进程组。

## Phase B 预判（只读取证）

- 生产库 `review_policy` 列**已存在**，全部 `required`（685）；触发器 `trg_block_unreviewed_archive` **未安装**；`archive_force_grants` 表已存在
- → 典型**「闸门空壳」**：schema 在，**代码与触发器丢**（代码已由本次重放补回）
- 回填目标口径实测 = **124 行**（archived 且无 `kind='archived'` 事件）
- ⚠️ 触发器一装即**永久改变归档路径行为**（今后归档 done 卡必须带 `--force --reason` 或先走 `request_review`）→ 需人确认才放行 → 跟进卡建成 `blocked` 状态
