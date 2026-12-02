# Cron 超时取证：`Script timed out after <N>s`

超时错误本身不含信息；先把「被打满上限」与「真的跑慢了」分开，再去找阻塞源。最后一步结论有**未复现风险**，纪律见第 4 节。

## 1. 先判「被打满上限」还是「跑得慢」

到 `~/.hermes/cron/executions.db`（**按 profile 分库**）取该 job 的行：`started_at` / `finished_at` / `status` / `error` / `scheduled_instant` / `lateness_seconds`。

```bash
sqlite3 -header -line ~/.hermes/cron/executions.db \
  "select started_at, finished_at, status, error, lateness_seconds from executions where job_id='<id>' order by started_at desc limit 5;"
```

- `finished_at - started_at` ≈ 超时上限（±2s）→ 进程**被上限杀掉**，不是「耗时接近上限」。
- `lateness_seconds` 很小 → 调度没延迟，别去查排队。
- **`last_run_at` 是结束时刻，不是开始时刻**：拿它与 schedule 求差会得出「晚了 1 小时」的假结论；对齐 schedule 一律用 `started_at`。
- `cron_incidents` 表按 `error_sig` 归并：同一 `error_sig` 出现在多次运行 = 同一机制复发，不是一次偶发。
- 超时上限从哪来：`jobs.json` 里**没有** `timeout` / `max_runtime` 字段时用的是调度器默认（3600s）；要改必须有显式字段，否则任何「调小超时」的建议都是空谈。

## 2. 找阻塞源（按命中率排序）

1. **I/O 阻塞优先于算法复杂度**。脚本对一批文件逐个做遍历/统计时，如果目标是**外置卷、网络挂载或云同步目录**，元数据操作可能被系统索引器（Spotlight `mds`/`mdworker`、iCloud、杀毒）放大到秒级——几十个文件就可能打满上限。
   - `mdutil -s <volume>` 看该卷索引是否开启。
   - 危险命令：`du`、递归 `find`、逐项 `stat`（会读属性/内容）。安全替代：`stat -f` 单点、`df` 不遍历。
   - 先验证「不是外置盘掉线」：看脚本早退分支（`[ ! -d "$DST" ] && exit 0`）当日是否生效，用 `df` 输出 + `diskarbitration`/`IOMedia` 日志确认当日在线。
2. **并发争用**：同一时段列其它 job 的 duration，确认没有别的任务抢同一外置盘 / DB。
3. **卡死点复现**：把破坏性动作换成 `echo` 干跑并 `time` 之；对目标目录逐项 `time stat` 找异常文件（超大 / 损坏 / 符号链接成环 / FIFO）。干跑**不得真移真删**用户文件。
4. **日志留存要单独判**：`log show --start … --end …` 返回空可能只是日志已轮转。先在同窗口跑一次不带关键词的宽查询，行数 > 0 证明「该窗口有日志」，才能说「窗口内无该事件」。

## 3. 修复选项要带风险/可回滚/验收

| 选项 | 风险 | 验收 |
|---|---|---|
| 删掉触发命令（不计算体积等） | 低，只影响报告内容 | 干跑耗时从分钟级降到秒级 |
| 改用只读元数据的命令（`stat -f`） | 极低 | 与旧输出逐项对比 |
| 运行时临时关索引（`mdutil -i off` → 归档 → `-i on`） | 中：异常退出会留下索引关闭状态 | `mdutil -s` 复查状态 |
| 显式调小 `timeout` | 低，但不解决阻塞，只是更快失败 | 下次运行若再超时可在 10 分钟内暴露 |

## 4. 结论纪律

- 机制**未复现**时写成「最可能根因 + 未实测项 + 用什么来确认」，不要写成「根因」。配置证据（索引开启 + 脚本含触发命令）**不等于**行为证据。
- 下一次**自然运行**才是验收，干跑不能替代；把核查步骤（executions.db 的 duration、输出目录、目标目录条目数）写进报告，标明预期值。
- 若某次改动同时移除了超时触发源（例如为了别的目的删掉 `du`），写成「预期连带修复，待自然运行确认」，不要提前宣布已修复。
- 长期加固：job 开始时写一行带时间戳的日志、结束时再写一行，下次超时可直接看它停在哪一步。
