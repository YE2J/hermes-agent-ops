# 会话转录层撤痕配方（state.db）

目标：按主题把某个会话/全局里与「目标主题」相关的记录清到逻辑层 0 命中，同时不误伤其它会话。跨层总流程见 `hermes-memory-maintenance/references/topic-scrub-procedure.md`——本文只管 state.db 这一层。

## 1. 清点：逐表查，别只查 messages

```python
import sqlite3, os
p = os.path.expanduser("~/.hermes/state.db")
c = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
for t in [r[0] for r in c.execute("select name from sqlite_master where type='table'")]:
    for col in [r[1] for r in c.execute(f"PRAGMA table_info('{t}')")]:
        try:
            n = c.execute(f"select count(*) from '{t}' where \"{col}\" like ?", (f"%{MARK}%",)).fetchone()[0]
        except Exception:
            continue
        if n:
            print(f"{t}.{col}: {n}")
```

MARK 用片段拼接生成（`A = "cont" + "ext"`），**不要在源码里写完整字面量**——本命令本身会被写进 transcript。

常见落点：

| 位置 | 说明 |
|---|---|
| `messages.content` | 正文与 tool 结果 |
| `messages.tool_calls` | 工具参数 JSON |
| `messages.api_content` | 旁路载荷 |
| reasoning 字段 | 思考文本 |
| FTS / trigram 索引 | 由触发器同步 |
| `state_meta.value` | 网关准入快照（单条可 MB 级） |
| `session_admissions.payload_json` | 原始准入载荷 |
| `delivery_obligations.content` | 投递台账正文 |

## 2. 改写用 UPDATE，不要 DELETE

源码支持就地改写，且 FTS / trigram / 显示身份 / 转录修订等触发器会在 UPDATE 时自动同步索引：

```sql
UPDATE messages SET content = :placeholder, tool_calls = :placeholder WHERE id = :id;
```

`state_meta.value` 与 `session_admissions.payload_json` 是 JSON，**做结构化改写**（解析后替换字符串值再序列化），别用正则硬替。

## 3. 收尾：checkpoint + VACUUM

```sql
PRAGMA wal_checkpoint(TRUNCATE);
VACUUM;
```

`freelist_count` 不为 0 说明旧字节仍可被搜出。VACUUM 后仍有字节残留时，说明残留在非活跃区而非活表——此时逻辑层已干净，如实分开报。

## 4. 字节层复核 ≠ 逻辑层复核

- 逻辑层：逐表 LIKE 计数（§1），应为 0。
- 字节层：直接扫文件二进制会额外命中**无关二进制的巧合**（实测浏览器二进制里命中一个无关 JS 方法名）。二进制命中只能记为「巧合」，不作为残留证据。
- `-wal` 未 checkpoint 时会带出尚未落盘的新页，需先 checkpoint 再复核。

## 5. 自污染：清理器会制造新痕迹

每次工具调用的参数都写进本会话 transcript——命令里带目标名 = 边清边长（实测复核时又冒出 13 处命中，来源全是清理命令自身的参数）。

对策：

- 标记片段拼接 + 参数化查询（`LIKE ?`）。
- 脚本、注释、复核命令都不写完整字面量。
- 清理后必须再跑一次延时终扫（等当前轮回复结束后的后台进程），并多轮取并集。
