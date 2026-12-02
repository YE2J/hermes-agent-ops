# Cron 全量体检与清理（inventory audit）

用户问「有没有不必要的定时任务 / 无用任务」时走这里。目标不是删得多，而是**每个判定都有可复现的证据**，且改动可回滚。

## 1. 取全量清单（一个都不能漏）

```bash
python3 -c "
import json;J=json.load(open('/Users/<user>/.hermes/cron/jobs.json'))['jobs']
print(len(J))
for j in J: print(j['id'], j['state'], j.get('enabled'), j.get('schedule_display'), j['name'])"
```

- `cronjob_manage action='list'` 的 `count` 与 jobs.json 条数必须一致；不一致先查 profile scope（`~/.hermes/profiles/*/cron/jobs.json`）。
- `state` 有四种：`scheduled` / `paused` / `completed`（一次性跑完，永不触发）。**`completed` 项是纯清单噪音**，是最安全的清理对象。

## 2. 判「空转」——用执行历史，不用感觉

```sql
SELECT job_id, status, delivery_outcome, count(*), max(started_at)
FROM executions WHERE started_at >= 'YYYY-MM-DD'
GROUP BY job_id, status, delivery_outcome ORDER BY 1;
```

高频 + 输出恒定 = 空转。三种实测签名：

| 签名 | 判据 |
|---|---|
| 高频轮询卡死 | 每 10 分钟级别的 job，30 天近千次，`output/<job_id>/` 最新几份内容**完全相同**（同一份未处理的 REQ/告警反复输出） |
| 回填已满 | `backfill` 类脚本每次都打印「开始回填下一批」，但把目标区间的交易日与库内已存日期做集合差，缺口 = 0 |
| 无人读的缓存 | 它产出的路径（cache 目录）只有若干脚本引用，而这些脚本**都没有 cron/launchd 条目**（`launchctl list` + `ls ~/Library/LaunchAgents` + 全盘 grep 三查） |

集合差要**统一日期格式**再比：本库同族表存在 `YYYYMMDD` 与 `YYYY-MM-DD` 两制，直接比会把满覆盖误判成 0 覆盖（先 `replace(event_date,'-','')` 归一）。

## 3. 判「无下游」——grep 全仓，排除备份目录

```bash
grep -rln "<table>" --include=*.py --include=*.sh . ~/.hermes/scripts 2>/dev/null \
  | grep -v '/bak/' | grep -v cron_python_bak | grep -v '\.archive'
```

- 引擎链条要顺着走到**人工出口**：A 引擎写表 → B 引擎读 A → B 写表 → 只有审计脚本读 B，则一旦日报/晨报停摆，整条链就没有人看。**先确认终点是否还在跑，再决定整条链去留。**
- 引擎常带源码常量选择数据源（如 `DATA_SOURCE = 'dc'`）。常量为 `'dc'` 时，同名 `<vendor_c>` 采集表就没有线上消费者 → 重复采集，可停。

## 4. 判「数据没断」——产出表 max(date)

每个数据 job 都要落到一张表上。逐表查 `max(event_date)`，应等于**最近一个交易日**（非交易日不推进是正常的）。全绿才允许说「管线健康」；任一张落后就单独列出，不要混进清理建议里。

## 5. 执行前：备份 + 想清楚 remove 的副作用

```bash
cd ~/.hermes/cron && cp -p jobs.json jobs.json.bak_<批次>_$(date +%H%M) && shasum -a 256 jobs.json.bak_<批次>_*
```

**remove 的副作用（实测）**：`cronjob_manage action='remove'` 会**连带删除 `output/<job_id>/` 归档目录**；`executions.db` 里的历史行保留。所以：
- 想让被删任务的产出留档，**删之前先 `cp -a` 出来**；
- 反过来，`output/` 有目录**不代表** job 还在（残留只在 CLI/手工删除场景出现）。

## 6. 执行：pause 与 remove 的语义分开

| 用户话术 | 动作 | 理由 |
|---|---|---|
| 「下线」「先停」 | `pause`，保留 job | 一句话可 `resume`，历史与 prompt 都在 |
| 「一起停」 | `pause` 整条链（含只服务已停任务的清理 job） | 附带的清理/汇总 job 在主体停掉后也是空转 |
| 「删除」 | `remove` | 仅用于测试性监控、已跑完的一次性任务、确定无用的轮询 |

## 7. 验收（缺一不可）

1. 任务数变化 = 预期条数，且**删除集合逐 id 比对**（`set(旧)-set(新)`），新增必须为空
2. 未动任务的字段**零漂移**：逐 job 逐字段 diff（name/script/schedule/enabled/state/deliver/next_run_at/prompt），只允许目标项变化
3. 调度器活着：`gateway_running=true`，`~/.hermes/cron/ticker_heartbeat` 与当前时间差 < 1 分钟、`ticker_last_success` 同步刷新
4. 备份 sha256 与改前一致

## 8. 汇报形状

表格优先：**建议删除（附证据）→ 重复/半冗余（改造）→ 需用户拍板 → 明确保留（防误删）→ 系统性风险**。最后给选项表（推荐第一 + 「我的倾向」列），用户回「按推荐执行」才动手；一次只推进一批，改完贴真实计数与 diff 结果。
