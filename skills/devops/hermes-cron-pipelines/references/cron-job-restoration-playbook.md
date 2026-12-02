# 恢复一个停用 cron job 的完整流程

场景：一个被 `pause` 掉的 cron job 需要恢复。**最危险的失败模式不是报错，而是 job 报 `succeeded` 但产出的数据是陈旧的** —— 因为计算型 job 的目标日期由上游表决定，上游停着时它会一直重算历史日期，无任何告警。

## Step 0 — 决定恢复范围

恢复单个 job 前先问：它的**下游**是否也停着？上游呢？停用通常是一批（审计清理时成批暂停），逐个恢复会得到一条只通一半的链路。
先列出这批 job 的依赖关系，再决定一次恢复几级。

---

## Step 1 — 追依赖链（三查）

### 1a. 它读哪些表

从引擎源码抽（直接表 + 间接表都要）：

```bash
grep -nE "FROM |JOIN " <engine>.py | grep -oE "(FROM|JOIN) [a-z_]+" | awk '{print $2}' | sort -u
```

间接依赖容易漏：决策/融合类引擎常读**上游引擎的产出表**，那才是真正的日期约束来源。

### 1b. 每张表由谁写，该 job 是否 enabled

```bash
python3 -c "
import json
d=json.load(open('~/.hermes/cron/jobs.json',encoding='utf-8'))
jobs = d if isinstance(d,list) else d.get('jobs',d)
if isinstance(jobs,dict): jobs=list(jobs.values())
for j in sorted(jobs,key=lambda x:str(x.get('id'))):
    if any(k in json.dumps(j,ensure_ascii=False) for k in ('<table>','<keyword>')):
        print(f\"  {j.get('id'):14s} enabled={str(j.get('enabled')):5s} {str(j.get('schedule',{}).get('expr')):16s} {j.get('name')}\")
"
```

**上游没 enabled 就别只开下游** —— 下游会天天「无数据，跳过」或产出陈旧值。

### 1c. 时序是否在前

上游 job 的调度时间必须**早于**下游。典型三级链路：采集 18:30 → 派生 19:00 → 决策 20:30。若时序反了，下游会在上游写完前跑。

---

## Step 2 — 弄清它自己怎么定目标日期（最关键）

多数引擎的日期不是「今天」，而是从表里推出来的。三种模式：

| 模式 | 代码形态 | 上游停着时的行为 | 恢复动作 |
|:--|:--|:--|:--|
| **min 夹取** | `date = min(MAX(A), MAX(B))` | 日期被**最旧的上游钉住**，反复重算同一天 | 恢复最旧的那个上游 → 日期自动前移 |
| **MAX(自身)** | `SELECT MAX(event_date) FROM <自己的输出表>` | 停在历史最后一天，**永不前进** | 引擎需显式接受 `--date`；若无 → 先补参数或手工补跑 |
| **取当天/最近交易日** | `today_is_trade_day()` 等 | 停用期间的数据**永久缺失** | 恢复后需**补跑停用期间的所有交易日** |

判定方法：

```bash
grep -n -B3 -A10 "MAX(event_date)\|MAX(date)\|min(" <engine>.py | head -40
```

**判据**：恢复后，读一次该 job 产出里的**目标日期**，确认它等于期望的最近交易日。「跑成功了」不等于「产出的是新的」。

---

## Step 3 — 验写入幂等性

反复跑同一天**不得累积重复行**。查引擎的写入语句：

```bash
grep -nE "INSERT INTO|UPDATE |DELETE FROM|ON CONFLICT" <engine>.py | head -10
```

| 写法 | 幂等 | 说明 |
|:--|:--:|:--|
| `DELETE ... WHERE 日期=?` + `INSERT` | ✅ | 先删后插 |
| `INSERT OR REPLACE` + 唯一键 | ✅ | 覆盖 |
| `ON CONFLICT(键) DO UPDATE` | ✅ | 需该键有 UNIQUE/PK 约束（查 `PRAGMA index_list`） |
| 按自然键 UPDATE-if-exists 否则 INSERT | ✅ | 自然键通常是 `(日期, 业务键[, 类型])` |
| **裸 `INSERT`** | ❌ | 重跑会**堆积重复行** —— 不可接受 |

非幂等时先改成幂等，再恢复；否则每跑一次污染一次。

---

## Step 4 — resume + 修 next_run_at

```bash
cp ~/.hermes/cron/jobs.json ~/.hermes/cron/jobs.json.bak-<日期>-enable-<job_id>   # 先备份
hermes cron resume <JOB_ID>
hermes cron edit <JOB_ID> --schedule "<原表达式>"    # 重算 next_run_at（必做，见 SKILL.md 主节）
```

走官方命令而非手改 JSON：手改会绕过状态机（`state`/`paused_at`/`next_run_at` 不一致）。

---

## Step 5 — 真跑一次，验产物

```bash
hermes cron run <JOB_ID>      # 应输出 Ran now: succeeded.
```

然后**直接查产物表**，不要只看 `last_status`：

```bash
sqlite3 <db> "SELECT MAX(event_date), COUNT(*) FROM <输出表>;"
```

- 目标日期是否前进了？
- 行数是否与预期一致（不是 0，也不是暴涨 = 非幂等重复）？
- 抽样看内容对不对（不是 NULL 占位、不是 0 值假信号）？

**幂等复核**：再跑一次，行数应不变。

---

## Step 6 — 追下一级

恢复上游后，**回头重跑下游** —— 下游的日期可能是被上游钉住的，恢复上游不会自动改已落库的旧行。
重跑下游后再次确认它的目标日期已前移。

典型链路：采集 → 派生（L1/L2）→ 决策。恢复最上游后，逐级重跑并逐级验日期。

---

## 检查清单

- [ ] 依赖链三查完成：读了哪些表 / 谁写、上游 enabled 吗 / 时序在前吗
- [ ] 目标日期模式已判明（min 夹取 / MAX 自身 / 当天）
- [ ] 写入幂等性已验（不是裸 INSERT）
- [ ] `jobs.json` 已备份
- [ ] `resume` 后已用 `edit --schedule` 重算 `next_run_at`
- [ ] `hermes cron status` 无 OVERDUE
- [ ] `hermes cron run` 真跑过，输出表的目标日期已前进
- [ ] 重跑一次行数不变（幂等）
- [ ] 下游已回头重跑并验过日期
