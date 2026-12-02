# Cron 库例行巡检：找出无用 / 重复 / 空转任务

Trigger：用户问「定时任务里有没有不必要的、无用的」、要清理 cron 清单、或者自己暂停了一批任务要复核。产出物是一份**带证据的分级处置表**，不是一个「看起来都还行」的结论。

## 0. 铁律

- **不凭任务名判断，只凭两类证据之一**：① 消费者证据——谁读它的产出；② 覆盖度证据——它的目标区间已经跑满、无事可做。两条都没有就不能说「无用」。
- **删前存证 + 交用户拍板**。先备份 `~/.hermes/cron/jobs.json` 再动；删除会连带丢 `repeat.completed`、`deliver`、`paused_reason`，不可靠记忆重建。
- **区分三种「不在跑」**：`state=completed`（一次性已跑完，永不触发，删零风险）、`state=paused`+`enabled=false`（人为暂停）、`state=scheduled` 但空转（最危险，因为每天照跑）。

## 1. 取全量事实（一次取完，别一条命令一个回合）

```python
J = json.load(open('~/.hermes/cron/jobs.json'))['jobs']          # state/enabled/no_agent/script/deliver/repeat/next_run_at/last_delivery_error
con = sqlite3.connect('~/.hermes/cron/executions.db')            # 表虽叫 executions/executions.db
# 近 30 天每 job: 跑了几次、error 几次、delivery_outcome 分布
# cron_incidents 里 closed_at IS NULL 的是未关闭告警
```
每 job 再看 `~/.hermes/cron/output/<job_id>/` 最近 3 个文件的**大小**：大小恒定 = 输出恒定 = 大概率空转；`Status: silent (empty output)` = watchdog 正常态，**不是** bug。

## 2. 判定五问

| 症状 | 怎么看 | 处置方向 |
|---|---|---|
| **空转（区间已满）** | 回填类 wrapper 的 `--start/--end` 是写死的历史区间；用交易日历算缺口，「交易日 N，缺口 0」即已满 | 删（或降为月度） |
| **卡死轮询** | 30 天跑了上千次 + 每次输出完全相同 + 指向同一条从未关闭的对象（REQ/工单/告警） | 删，或改成 monitor 门控 |
| **无消费者** | `grep -rl <表名/缓存目录>` 排除 writer 自身与 `bak/`、`cron_python_bak*/` 目录后，剩下的读者**没有一个挂在 cron/launchd** | 删 |
| **重复采集** | 看引擎里的 `DATA_SOURCE` 常量和消费方 SQL 实际读哪张表，**不看任务名**。两个 job 名字不同但写的是没人读的那张表 = 重复 | 停用，历史表保留 |
| **悬空链** | 任务在跑，但它链路上唯一的人工出口停摆（如下游日报被暂停），中间引擎只是在写没人看的表 | 交用户决定恢复上游 or 整链停 |

## 3. 陷阱

- **跨格式日期比较会伪造「全缺」**（本次真踩）：同库并存 `20260604` 与 `2026-06-04`；用 `trade_cal.cal_date` 去比 `<factor_table>.event_date` 会得到「已有 0 / 缺口 497」。**正控校验**：对一张你确知刚更新过的表跑同一查询，若它也报全缺，是格式 bug 不是数据洞。先 `select substr(event_date,1,7) ym, count(distinct event_date) from t group by ym` 看月度分布是否连续。
- **`delivery_outcome` 三态别混**：`suppressed` = 空输出无投递（watchdog 正常），`delivered` = 送达，只有 `failed` 是投递失败。`deliver=origin/all` 的任务在微信/iLink 会话静默过期后几乎必 `failed`——**「任务跑了但通知没到」等价于该任务对提醒目的无效**，要在报告里按 job 统计 failed 次数单独成节。
- **巡检类任务 exit 1 不一定是 bug**：先读它的判据代码（必填字段、正则）再定性。被检对象确实不合规 → 是 true positive 造成的每日红噪音，处置是修文档或加豁免，**不是删任务**；判据写错才是 bug。
- **无输出 ≠ 故障**：`silent (empty output)` 是 watchdog 设计；只有「本该有输出却空」才是问题。
- **一次性死条目三件套**：`repeat: 1/1` + `state=completed` + `next_run_at: null`，三者齐即可删。

## 4. 报告形状（用户要的）

四张表，顺序固定：

1. **建议直接删** — 每行带 job_id + 状态 + **证据**（缺口=0 / 消费者不存在 / 恒定输出指向同一对象）+ 每周空跑次数。
2. **重复/半冗余 → 改造** — 说清是「停用」「合并」还是「修被检对象」。
3. **需你拍板** — 附影响面（如「晨报停摆 → Wiki 每天读 9 天前的旧文件」），不擅自处置。
4. **明确保留** — 按组（数据管线 / 值守门禁 / 备份归档 / 知识类）+ 一句理由，防止用户误删。

结尾给选项表（①全部执行 ②只做最小动作 ③只暂停不删 ④只出清单），必须带「我的倾向」列并标 ★，再加一句默认动作。**把删除业务域为「每周少跑 N 次」**——比「看起来重复」有说服力得多。

## 5. 收尾

删除/暂停后：`cronjob_manage(action='list')` 的 count 与 `jobs.json` 的 `.jobs | length` 对账一致；不要清理被删 job 的 `output/<job_id>/` 目录（历史证据，且目录存在不等于 job 还在）。
