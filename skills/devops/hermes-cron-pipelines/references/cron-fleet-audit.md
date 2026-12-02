# Cron Fleet Audit — 存量定时任务体检与清理

触发：用户问「有没有不必要的/无用的定时任务」「把定时任务检查一遍」，或定期体检 cron 库。
目标产出：一张分层清单（可删 / 半冗余 / 待拍板 / 明确保留）+ 一个带「我的倾向」的处置选项表；用户点头后才动手。

## 一、取证（三处数据源，不要只信 list）

| 数据源 | 用途 |
|---|---|
| `cronjob_manage action=list` | 引擎视角：state / last_status / last_delivery_error / 下一次触发 |
| `~/.hermes/cron/jobs.json` | 真值：script / no_agent / deliver / repeat / paused_at / failure_streak |
| `~/.hermes/cron/executions.db` | 历史：`executions(job_id,status,delivery_outcome,started_at)`、`cron_incidents(closed_at is null)` |
| `~/.hermes/cron/output/<job_id>/` | 每次运行的产物；**最新文件只有 header = silent no-op** |

每 job 取 5 个信号（一条 SQL + 一个 glob 就够）：近 30 天执行数、error 数、`delivery_outcome='failed'` 数、output 文件数、最近 3 个文件字节数。

```bash
sqlite3 ~/.hermes/cron/executions.db "select job_id,count(*),sum(status='error'),
  sum(delivery_outcome='failed') from executions
  where started_at>=date('now','-30 day') group by job_id"
```

## 二、「无用」判据表（每条都必须有证据，禁止凭观感）

| 形态 | 判据 | 证据怎么拿 |
|---|---|---|
| 已完成的一次性 job | `state=completed` + repeat 用尽，永不触发 | jobs.json 直接读；删了零损失，只清清单噪音 |
| 固定区间回填已跑完 | 脚本里 `--start/--end` 写死，表已全覆盖 | `trade_cal.is_open=1` 区间交易日数 vs 目标表 `distinct` 日期数；相等 = 缺口 0 = 每轮空跑 |
| 输出恒定的轮询/监控 | 连续多轮 output 字节数与内容完全一致 | 比 `ls -S` 最近 3 个文件的 size；内容相同说明下游那一条卡住了，不是监控有效 |
| 无消费者的采集 | 产出的表/缓存没有任何读取者 | `grep -rl <table>` 后**必须扣掉** `bak/`、`cron_python_bak*`、`.archive/`、`<PRIVATE_BACKUP_REPO>/skills/` 副本，否则全是假阳性 |
| 重复采集 | 两个 job 写同一逻辑数据，而引擎常量只取一路 | 看 `engines/*.py` 里的 `DATA_SOURCE = 'dc'` 之类常量 + 报告脚本实际读哪张表 |
| 空转的收尾 job | 上游停摆后其清理对象已不存在 | 例：晨报下线 → 「晨报交付清理」的 pending 目录只剩历史文件 |

**反例（别误判）**：`last_status=error` 不等于任务无用。先分「任务错」与「被检对象错」——日巡检每天对同一份不合规文档判 FAIL 是**真阳性**，修文档即可，不要放宽判据。

## 三、连带影响必须一起看

采集/引擎类 job 停掉前，先找它的**人面向出口**：若唯一消费方是晨报（或某个报告 job），报告一停，上游一串引擎就变成「产数据无人看」。处置要成组：报告 + 引擎 + 报告专属清理 job 一起停，并在清单里标明依赖关系。

## 四、执行与验收（先备份，再动，再断言）

```bash
cp -p ~/.hermes/cron/jobs.json ~/.hermes/cron/jobs.json.bak_<tag>_$(date +%H%M)
shasum -a 256 ~/.hermes/cron/jobs.json*
```

动手顺序：`pause`（保命、可回滚）→ `remove`（确认无用）。**用户说「先下线」= 保持 paused 不删**，可随时 resume；说「删除」才 remove。

四件验收断言（缺一不可）：

1. 数量：前 N → 后 N-k；`list` 的 count 与 jobs.json 长度一致
2. 集合：`set(旧id) - set(新id) == 目标删除集合`，且 `新增 == ∅`
3. 零漂移：对每个存活 job 逐字段 diff（name/script/schedule/deliver/next_run_at/prompt），只允许目标字段变化
4. 调度器活着：`cat ~/.hermes/cron/ticker_heartbeat` 与 `date +%s` 差 < 120 秒，且 list 返回 `gateway_running: true`

## 五、坑（每条都踩过或差点踩）

- **删除会连带删掉 `output/<job_id>/` 归档目录**（executions 行仍保留）。jobs.json 备份**不恢复**这些输出文件。删之前若某 job 的产物还有价值，先 `cp` 出去；事后汇报要如实说明，别写「历史都保留了」。
- **静默 job 不能当通道可用性证据**：watchdog 一直无输出（suppressed）= 它从没真正发过消息，`deliver=bot-chat:*` 之类的通道用它「证明可送达」是过度推断。判通道只有两条路：`executions.delivery_outcome='delivered'` 的实记录，或真发一条测试消息。
- **日期格式两制会让缺口统计静默失真**：交易日历表的 `cal_date` 常是 `YYYYMMDD` 字符串，业务表常是 `YYYY-MM-DD`。不统一就比，会得到「缺口 0」或「缺口 497」这种完全反向的结论。统一成 8 位再去比，并用目标表按月 distinct 天数直方图做 sanity check，再下结论。
- **别把「清单噪音」和「真浪费」混报**：已完成的一次性 job 不耗算力只耗注意力，和每 10 分钟空跑一次的量级差几百倍，分开列、分开定价（每周空跑次数）。
- **交付失败的 job 对提醒目的而言等于没用**：`deliver=origin/all` 的通路失败（会话过期、限流）时任务照跑、日志照写、人收不到。体检结论里要单列「跑了但没送到」，别只统计脚本 error。
- **先解释、后要决策**：凡在清单里被标「待拍板」的 job，若用户日常未必认得它，只给一行名字+id 等于逼他盲选。固定顺序：一句话说它干什么 → 事实表（判据/频率/影响面/当前红的原因）→ 再给选项。尤其是先判「是真阳性还是判据误判」，并在汇报里当场更正自己上一轮没证据的断言（例：把静默 job 当通道可用性证据）。
