# 切换默认模型 / 吊销 provider 凭据：四个闸门

适用三类请求：
- 「所有新会话默认用模型 X」——换默认模型
- 「把 provider 换到另一条线路 / 另一个站点」——换端点
- 「删掉 provider 的 key / 别再走这条线」——吊销凭据

**模型名只出现在几处位置，凭据与端点还要多过一道闸门。** 只改配置文件 = 改了一半：配置层、cron 层、桌面端粘性层、运行中进程内存层，四层各管一段，漏任一层都会留下"看起来改了、实际没改"的残留。

---

## 闸门一览

| # | 闸门 | 落点 | 不改的后果 | 改法 |
|---|------|------|-----------|------|
| 1 | **config 默认** | `~/.hermes/config.yaml` 的 `model:` 段（`default` / `provider` / `base_url` / `api_mode` 四个键） | CLI / oneshot / cron / 消息平台全走旧模型 | `hermes config set` ×4（顶层 config 写保护，patch/write_file 被拒） |
| 2 | **cron per-job pin** | `~/.hermes/cron/jobs.json` 每个 job 的 `model` + `provider` | 被 pin 的 job 永远用它自己那套，**不跟随主模型** | `hermes cron edit <id> --model "" --provider ""` |
| 3 | **桌面端粘性选择** | Electron localStorage：`hermes.desktop.composer.model.registry.local.default` / `...provider...` / `...model-source...` | 桌面端新会话用"手动选过"的值，遮蔽 config 默认 | 桌面端模型菜单点「使用设置中的默认模型」；命令行无对应 IPC/API |
| 4 | **运行中进程的内存副本** | launchd 常驻的 `ai.hermes.gateway` 进程 | **磁盘上 key 删干净了仍然能用** | **必须重启网关**（见下） |

### 闸门 2 的判据

`model` 字段**非空**才是 pin。旧记录里的 `model_snapshot` / `provider_snapshot` **不是** pin（名字骗人）——残留 legacy 键的 job 照样跟随主模型。

```bash
python3 -c "
import json,os
d=json.load(open(os.path.expanduser('~/.hermes/cron/jobs.json')))
jobs=d.get('jobs',d) if isinstance(d,dict) else d
rows=list(jobs.values()) if isinstance(jobs,dict) else jobs
agent=[j for j in rows if not j.get('script')]
print('agent 模式 job 数:', len(agent), '| 全部 job 数:', len(rows))
for j in agent:
    print('  ', j['id'], '|', j.get('name'), '| model=', repr(j.get('model')), '| pinned=', bool(str(j.get('model') or '').strip()))"
```

统计口径坑：绝大多数 job 是 `no-agent` 脚本（不启动模型），不涉及 pin。报"38 个 job 里有 N 个被 pin"会严重误导。

### 闸门 3 的取证

localStorage 是压缩块，`strings` 看不到键名，**按字节搜原始内容有效**：

```python
import os, glob, re
ldb = os.path.expanduser('~/Library/Application Support/Hermes/Local Storage/leveldb')
for f in glob.glob(os.path.join(ldb, '*')):
    if not os.path.isfile(f): continue
    b = open(f, 'rb').read()
    for m in re.finditer(rb'[\x20-\x7e]{6,}', b):
        s = m.group().decode()
        if 'composer.model' in s or 'composer.provider' in s or 'model-source' in s:
            print(os.path.basename(f), m.start(), repr(s))
```

`model-source` = `manual` 表示粘性生效（优先于 profile 默认）；= `default` 表示跟随默认。leveldb 会做压缩重写，旧 `.ldb` 文件名会变——**每次都重新扫当前目录，别缓存文件名**。

---

## 闸门 4：删 key 只删磁盘副本，删不掉常驻进程内存副本

### 机制（三层叠加，缺一不可查）

1. `ai.hermes.gateway` 由 launchd 常驻托管（`launchctl print gui/501/ai.hermes.gateway` → `pid=…`；plist `KeepAlive` 保证崩溃后拉起）。它**启动时**把 `.env` 读进凭据池。
2. 凭据池条目落盘只存 `secret_fingerprint`（sha256 前缀），**明文不落盘** → 删文件删不掉它。
3. `hermes -z` / `hermes chat` 通过网关的本地 API 端口转交执行，**用的是网关内存里的凭据**。

由此产生三条必须记住的推论：

- ❌ **「完全退出并重开桌面端」不足以吊销凭据** —— 桌面端退出不碰 launchd 常驻服务，网关进程原封不动，内存里的 key 照旧可用。
- ❌ **「新进程里读不到 key，所以没凭据」不能作为断根证据** —— 干净环境跑 CLI 照样通，因为它走网关。用它反推"网关没缓存"是错的。
- ✅ **断根必须重启网关**，让新进程重读（已清理的）`.env`。

### 重启网关的两条路

| 路径 | 做法 | 注意 |
|------|------|------|
| **正规** | 在**网关进程之外**的 shell（Terminal.app）执行 `hermes gateway restart` | 从 agent 工具内执行会被自保护拦截——SIGTERM 会连坐杀掉正在跑的命令本身，护栏行为是正确的 |
| **进程内兜底** | `launchctl kill SIGTERM gui/501/ai.hermes.gateway`，或用 Python `os.kill()` 向 launchd 记录的 pid 发 SIGTERM，让 KeepAlive 重建 | **会杀掉本会话自己的执行体**（会话 kernel 与网关同树）——会话已持久化在 `state.db`，下一轮自动续接，**动手前先告知用户** |

重启后必查：新 pid 变了没、`ps eww` 里目标 key 是否还在、网关日志是否 `Gateway running with N platform(s)`。

### 重启前的必做检查

重启会消耗投递重试预算，且超过恢复窗口的失败行**不可自动救**（只能人工从内容列补发）：

```python
import sqlite3, os
con = sqlite3.connect(os.path.expanduser('~/.hermes/state.db'))
for r in con.execute("SELECT obligation_id,platform,state,attempts,created_at,substr(content,1,40) FROM delivery_obligations WHERE state!='delivered'"):
    print(r)
```

处置判断：
- `pending` / `failed` 且内容仍然有效 → **先补发**再重启。
- `abandoned` 且内容已被后续处理覆盖（老报告、过期方案）→ **判定不补发**，补发只会造成困惑；把这条判断写进汇报，别默默跳过。

### 一个反向陷阱：吊销后不会报错，会静默 fallback

凭据没了以后，显式指定该 provider 跑命令**不会失败**——`fallback_providers` 第一档会静默顶上，回显全绿、退出码 0，但账单和产出质量来源已被无声替换。

**因此"命令返回了内容"不能作为"该 provider 仍可用/已吊销"的证据。** 唯一可信判据是 DB 里的实际落点。

---

## 验收：只认 DB 断言

`state.db`（worker profile 用各自的 `profiles/<name>/state.db`）的 `sessions` + `session_model_usage` 是唯一可信证据：

```python
import sqlite3, os, datetime
con = sqlite3.connect(os.path.expanduser('~/.hermes/state.db'))
for r in con.execute("SELECT source,model,billing_provider,billing_base_url,api_call_count,started_at "
                     "FROM sessions ORDER BY started_at DESC LIMIT 5"):
    print(datetime.datetime.fromtimestamp(r[5]).strftime('%H:%M:%S'), r[0], r[1], r[2], r[3], r[4])
```

**断根判据**：目标 provider 的 `billing_base_url` 在重启时刻之后**必须没有任何新行**。用 `MAX(started_at)` 跟重启时刻比：

```python
for b, t in con.execute("SELECT billing_base_url, MAX(started_at) FROM sessions "
                         "WHERE billing_base_url LIKE '%<目标域名>%' GROUP BY billing_base_url"):
    print(b, datetime.datetime.fromtimestamp(t))
```

最后一条流量时间**早于**重启时刻 = 已断根；晚于 = 没断根（还有别的进程持有凭据，或有第二个 `.env` 没清）。

### 冒烟之外还要测"负路径"

正向冒烟（默认模型能跑）不覆盖吊销效果。**吊销后必须显式点名那个 provider 跑一次**，并断言它落到了 fallback / 报错而非目标端点：

```bash
hermes -z "只回一行：你的模型ID" -m <模型> --provider <被吊销的 provider>
```

然后在 DB 里断言这一行**没有**目标 `billing_base_url`。

---

## 同一 provider 的多条线路（站点）别混

有些 provider 有国内站 / 国际站两条 slug，**两把 key、两套额度、两个 base_url**：

| slug | 端点 | key 变量 |
|------|------|---------|
| `minimax` | `api.minimax.io/...`（国际站） | `MINIMAX_API_KEY` |
| `minimax-cn` | `api.minimaxi.com/...`（国内站） | `MINIMAX_CN_API_KEY` |

用错 slug = 走错站点 = 额度走错钱包。**两把 key 不通用**（实测：A 站 key 打 B 站域名返回 401）——这是"打的是真端点"的最便宜证明。

key 存哪是分散的：全局 `~/.hermes/.env`、每个 `~/.hermes/profiles/<name>/.env`、`~/.hermes/auth.json` 的 `credential_pool.<slug>`。**profile 级那份优先**——改全局而 profile 自己那份还在 = 零效果。

---

## 执行顺序（一次做对）

1. **盘点四个闸门**——config `model:` 段、cron pin、桌面端 localStorage、当前持 key 的进程（`ps eww` 扫网关进程树）。
2. **备份**：每一份要改的文件 + `auth.json` + 各 profile `.env`，带时间戳。
3. **改磁盘层**：config（`hermes config set`）、cron pin（`hermes cron edit`）、`.env` / `auth.json` / profile `.env`。
4. **改进程层**：重启网关（先查投递台账、决定是否先补发；告知用户会断当前会话）。
5. **验收**：正向冒烟 + 负路径点名 + DB 断言 + `MAX(started_at)` 断根判据。
6. **汇报**：改了哪些文件、备份路径与回滚命令、验证命令的**真实输出**、副作用（fallback 静默、投递会话过期、worker profile 分工刻意未动）。

## 与既有纪律的衔接

- **多 profile 分工不要一起改**：orchestrator / worker-* / MOA 参考席是**多模型交叉验证设计**，全改成同一个模型会毁掉互检。默认模型只管 default profile 的主会话 + 未 pin 的 cron + 消息平台。MOA 席位的线路选择属于交叉验证设计范畴，与"新会话默认模型"是两件事——除非用户明确要求，否则不要顺手改。
- **MOA 席位的 provider 名要精确**（`minimax-cn` 不是 `minimax`；`kimi-coding-cn` 不是 `moonshot`；`zai` 不是 `z.ai`）——真实注册名查 `auth.json` 的 `credential_pool` 键名。
- **改 profile 级 config 用 `patch`，不用 `yaml.dump` 回写整份文件**——`yaml.dump` 会重排/破坏整份文件。必须用 yaml 库改时，改完**逐键深对比**确认除目标键外全部一致、无丢失（顶层键数也要比对）。

## 配套脚本

`scripts/provider_endpoint_audit.py` —— 一屏盘点一个 provider 的四层状态并给出断根判定：

```bash
python3 ~/.hermes/skills/autonomous-ai-agents/hermes-config-management/scripts/provider_endpoint_audit.py \
  --provider minimax-cn --hours 6
```

输出：config 默认值 / 各 `.env` 与 `auth.json` 的 key 存在性（只显示指纹前缀，不回显明文）/ DB 里最近若干小时的流量按 (model, billing_provider, billing_base_url) 分布 / 目标 provider 的最后流量时刻 / 断根判定结论。
