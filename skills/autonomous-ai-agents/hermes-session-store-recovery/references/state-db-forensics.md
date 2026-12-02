# state.db 取证片段（查询 / 路径 / 时间线）

## 只读查询（永远用 `mode=ro`，诊断阶段不要拿可写连接打开生产库）

```python
import sqlite3, os, datetime
p = os.path.expanduser('~/.hermes/state.db')
c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)

print(c.execute("PRAGMA journal_mode").fetchone())
print(c.execute("PRAGMA page_count").fetchone(), c.execute("PRAGMA page_size").fetchone())
print(c.execute("PRAGMA freelist_count").fetchone())   # freelist/page_count → VACUUM 有无收益
print(c.execute("PRAGMA quick_check").fetchone())
print(c.execute("SELECT name, sum(pgsize)/1048576.0 mb FROM dbstat GROUP BY name ORDER BY mb DESC LIMIT 8").fetchall())
print(dict(c.execute("SELECT key, substr(value,1,60) FROM state_meta").fetchall()))
```

**Schema 陷阱**（照常识写必错）：
- `messages.timestamp` 是 **epoch float**，用 `datetime.datetime.fromtimestamp(ts)` 换算；没有 `created_at` 列。
- `sessions` 主键是 **`id`**；`messages` 才用 `session_id`。

搜"谁动过库"（消息/工具输出层，而不只是 shell history）：

```python
cut = <epoch_now - 2*86400>
for n in ("state.db-wal", "state.db-shm", "wal_checkpoint", "journal_mode"):
    for r in c.execute("SELECT session_id, role, tool_name, timestamp, substr(content,1,200) "
                       "FROM messages WHERE timestamp > ? AND content LIKE ? "
                       "ORDER BY timestamp DESC LIMIT 6", (cut, f"%{n}%")):
        print(n, datetime.datetime.fromtimestamp(r[3]), r[0][-8:], r[1], r[2], r[4][:120])
```
注意：命中的多半是**本次诊断自己的命令**，按 session_id 区分自己与别人。

## 关键路径

| 内容 | 路径 |
|---|---|
| 会话库 | `~/.hermes/state.db`（+ `-wal` / `-shm`；每个 profile 各自一份） |
| 未落库内容 | `~/.hermes/sessions/<session_id>.jsonl`（每行一条 JSON，带 epoch `timestamp`） |
| 网关待发 | `~/.hermes/pending_messages/pending-*.json` |
| 代际取证 | `~/.hermes/state.db.retired-wal-<UTC>-<pid>/`：`manifest.json` / `state.db-wal` / `state.db-shm` / 可选 `state.db` |
| 更新前应急备份 | `~/.hermes/state.db.pre-update-emergency-<ISO>.bak`（桌面更新预检直接整文件拷贝，≈库大小，保留最近 2 份） |
| 更新回执 | `~/.hermes/logs/update_receipts/update_*.json` |
| 网关启动时刻 | `~/.hermes/gateway-starts.log`（每行一个 epoch 秒） |
| 桌面主进程日志 | `~/.hermes/logs/desktop.log`（**UTC**；含 `[updates]` 预检、`[boot] Hermes backend is ready`、`Ignoring stale Hermes backend exit`） |

## manifest.json 字段怎么读

| 字段 | 含义 |
|---|---|
| `trigger` | `halt` = 某次写入时发现代际丢失；`close` = 进程关闭时的检查点检查发现 |
| `main.mode` | `copied` = 带完整主文件副本（可 `hermes sessions recover --inspect-only`）；`header_only` = 主文件超复制上限（512 MB），只有 100 字节 header，**仅取证、不可恢复** |
| `main.size` / `header.page_count` | 事件时刻的库规模 |
| `wal.identity` / `shm.identity` | 该 handle 仍持有的旧 `(st_dev, st_ino)` |
| `path_generation_at_capture` | 捕获时**路径下**的 sidecar 身份：空 `{}` = 已无 `-wal`（被 unlink）；有值 = 已换成新 inode（删后重建） |
| `pid` | 捕获者（受害者）进程 |

## 时间线抽取（desktop.log 的 UTC → 本地）

```python
import re, io, os, datetime
pat = re.compile(r"\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z)\]\s*(.*)")
keys = ("backend is ready", "stale Hermes backend exit", "Starting Hermes backend",
        "launched posix hand-off", "state.db pre-flight", "emergency state.db backup")
path = os.path.expanduser("~/.hermes/logs/desktop.log")
for line in io.open(path, encoding="utf-8", errors="replace"):
    m = pat.match(line)
    if not m:
        continue
    dt = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=datetime.timezone.utc).astimezone()
    if any(k in m.group(2) for k in keys):
        print(dt.strftime("%m-%d %H:%M:%S"), "|", m.group(2)[:140])
```

同法抽 `gateway-starts.log`（epoch → `datetime.datetime.fromtimestamp`）与更新回执，得到"运行时启停时间线"，再与代际事件对齐。日志按大小轮转（`*.log.1`/`.2`/`.3` 是更早的内容），跨天排查要带上它们，否则会误判"那段时间没有日志"。

## 排除法清单（按序划掉嫌疑）

1. **自动 prune+VACUUM**：`sessions.auto_prune=false` 即排除；为 true 时再看 `state_meta.last_auto_prune` / `last_vacuum` 节流与 `freelist_count/page_count`（阈值 0.25）。
2. **journal_mode 降级**：看 `config.yaml` 的 `database.journal_mode`；Hermes 对已有 WAL 库拒绝在线降级（只警告不改）。
3. **解释器 SQLite 版本**：`venv/bin/python -c "import sqlite3,sys;print(sys.version.split()[0], sqlite3.sqlite_version)"`；只有落在已知 WAL-reset 受影响区间才考虑该分支。
4. **人工/shell 删除**：查 messages 表里的 `rm`/`state.db-wal` 命令，以及 `~/.hermes/scripts/` 是否有备份脚本直接碰 `state.db*`。
5. **运行时启停**：把代际事件与"后端/网关/CLI 进程启动或退出"逐一对齐。
6. **仍未定位到具体进程**：如实标注未验证，并挂 `scripts/wal_inode_monitor.py` 等下次复现；不要填一个"最像"的答案。
