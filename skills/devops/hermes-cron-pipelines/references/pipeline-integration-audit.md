# Pipeline Integration Audit — 跨管线集成审计

> 方法论演示（业务细节已泛化）：一份真实审计报告长什么样、怎么读、怎么抽成可复用判据。
> 原始审计对象是某量化数据系统的 6 条采集管线 → 5 张核心表 → 晨报消费的链路；
> 此处保留**审计结构、问题分类与判据**，业务表名与调度时刻已占位。

## 审计对象（链路拓扑）

审计第一步永远是**先画出依赖拓扑**：没有拓扑就不知道哪些表该被谁写、
哪些 job 的先后顺序有语义、哪些"缺数据"其实是上游没跑。

```
15:30~22:00  行情 API 采集：<event_table_a>, <event_table_b>, <anomaly_table>, <top_trader_table>, <hot_stock_table>
18:00        复权日线 → <price_table>
18:15        指数日线 → <index_table>
18:30        资金流采集 → <fund_flow_table>
19:00        因子更新 → <factor_table>（依赖 <price_table> + <fund_flow_table>）
20:00        因子回填 → <factor_table>（依赖 <factor_table>）
07:05        晨报消费（读以上全部 + ~/.logs/ + ~/.hermes/cron/output/）
```

---

## 发现的问题（5 条，按级别）

### E1: 🔴 P0 — `.env.<vendor>` 文件缺失

**症状**：5 个行情 API 的 cron wrapper 脚本都试图 source `$HOME/.hermes/.env.<vendor>`
作为 `API_TOKEN` 的兜底来源，但该文件**根本不存在**。

**根因**：wrapper 脚本曾从「脚本内联硬编码 token」重构为「读文件取 token」，
但重构时**没有创建那个文件**。重构漏掉配套资源，是这类迁移最常见的静默失败。

**影响**：若 `API_TOKEN` 不在 Hermes gateway 进程环境里，5 个 cron 全部失败并抛
`RuntimeError: 环境变量 API_TOKEN 未设置`。

**修复**：创建 `~/.hermes/.env.<vendor>`（`chmod 600`）。

**判据**：每个读凭据文件的脚本，必须有一条**独立验证**证明该文件存在且可解析——
不能假设"重构时一起建好了"。

### E2: 🟡 P1 — 管线日志文件未被下游检查

**症状**：晨报的 `report_data_status()` 只检查 3 个日志文件；
另外 5 条管线各写各的日志文件，**完全不在监控列表里**。

**根因**：日志文件列表是**硬编码的静态列表**。新增管线时不会自动更新检查项。

**影响**：任一管线失败时，晨报照常输出"✅ 全部正常"——**虚假的安全感**。

**修复**：把新增管线的日志文件加进检查列表。

**判据**：**每条管线都要有一个"谁在看它的日志"的答案**。
无法回答 ⇒ 该管线的失败对上层不可见 ⇒ 等价于没有监控。

### E3: 🟡 P1 — wrapper 传空 job_id

**症状**：`cron_log_init "<job-name>" "" "18:00" "local"` —— 第二个参数（job_id）是空串，
`cron_push_log.cron_log` 列存为 `NULL`。

**根因**：创建 wrapper 时复制粘贴漏填。规范要求的 12 位 hex job_id 从未填入。

**影响**：该管线的 `cron_push_log` 记录无法与 `jobs.json` 关联。
任何依赖 `WHERE job_id = '<id>'` 的诊断都会漏掉这些行。

**修复**：填上真实 job_id。

**判据**：**必填参数必须 fail-fast**，空值即报错退出，不能带着空值继续跑。
"跑完了但记录是空的"比"直接失败"更难排查。

### E4: 🟡 P1 — 新管线未接入集中审计

**症状**：某管线的 wrapper 是 16 行的裸脚本，没有 `cron_log_init` / `cron_log_finish` 调用，
无结构化日志，无 `set -u`。

**根因**：最初直接在 jobs.json 里配 `script: <collector>.py`（无 wrapper），
后来改成 `.sh` wrapper 但只加了最小可用的部分。

**影响**：该管线的执行记录游离在集中审计体系之外，失败不被记录。

**修复**：按标准模式补齐 `cron_log_helper` 集成。

### E5: 🟡 P2 — 「最新交易日」查错了表

**症状**：`get_latest_trade_date()` 查的是 `SELECT MAX(date) FROM <fund_flow_table>`。
这返回的是"该表有数据的最晚日期"，**不是**"最新交易日"。

**根因**：函数原本为一个特定用途（资金流报表）而写，却被当作通用的
"最新交易日"指示器在整个晨报里使用。

**影响**：若资金流数据延迟但日线数据是最新的，晨报会显示一个**错误偏旧的日期**，
且所有输出都按这个错误日期打标。

**修复**：(a) 查交易日历表拿权威交易日；或 (b) 对所有数据表取 `MIN(max_date)`。

**判据**：**"最新"这个词必须绑定一张权威表**。任何"取最大日期"的地方，
都要问一句"最大的是哪张表"——多源场景下不同表的 max 会分叉。

---

## 验证命令

```bash
# ① 日志文件是否都被监控
ls ~/.logs/*.log
grep -oE '"[a-z_]+\.log"' ~/.hermes/scripts/<report_script>.py

# ② 每个 wrapper 是否接入集中审计，且 job_id 非空
grep -l "^#.*cron wrapper" ~/.hermes/scripts/*.sh | while read -r f; do
  init=$(grep -c "cron_log_init" "$f")
  finish=$(grep -c "cron_log_finish" "$f")
  id=$(grep -cE 'cron_log_init\s+"[^"]+"\s+"[a-f0-9]{12}"' "$f" || echo 0)
  echo "$(basename "$f"): init=$init finish=$finish correct_id=$id"
done

# ③ 服务凭据文件是否存在
for svc in <vendor_a> <vendor_b>; do
  [ -f "$HOME/.hermes/.env.$svc" ] && echo "✅ .env.$svc" || echo "🔴 MISSING .env.$svc"
done

# ④ 各数据源日期是否一致（多源分叉检查）
sqlite3 <PROJECT_DIR>/<db_file> "
  SELECT '<fund_flow_table>' AS tbl, MAX(event_date) AS latest FROM <fund_flow_table>
  UNION ALL SELECT '<price_table>', MAX(event_date) FROM <price_table>
  UNION ALL SELECT '<index_table>', MAX(event_date) FROM <index_table>
  UNION ALL SELECT 'trade_cal', MAX(cal_date) FROM <trade_calendar_table> WHERE is_open = 1;
"
```

---

## 审计结论的写法

每条发现必须给出四段，缺一不可：

| 段 | 内容 | 反例 |
|---|---|---|
| **症状** | 可观测的现象（用户看到什么 / 哪个指标异常） | "代码有问题" |
| **根因** | 机制层面的解释，能被独立复核 | "忘了改" |
| **影响** | 影响到哪个下游、是否静默 | "有点影响" |
| **判据** | 可执行的检查命令 / 断言 | "以后注意" |

### P0 判定的三条硬标准

1. **静默失败优先于「响亮失败」**——能被下游发现的错误不是最贵的错误。
2. **凭据/资源缺失**且**无启动期校验** ⇒ P0（不是 P1）。
3. **日志断链**（某管线的日志没人看）⇒ P1 起，因为它是其他 P0 的放大器。

---

## 复用到别的系统时改什么

只需要改三处，其余判据通用：

1. 拓扑图里的表名与调度时刻
2. 判据命令里的路径（`~/.hermes/scripts/` → 你的脚本目录）
3. E1 里的凭据文件名

**不要改**：四段式结论结构、P0 三条硬标准、"谁在看它的日志"这个提问方式、
以及 E5 里"『最新』必须绑定一张权威表"这条。
