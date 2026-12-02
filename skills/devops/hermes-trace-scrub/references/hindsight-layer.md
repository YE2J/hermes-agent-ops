# hindsight 记忆库层：清除契约

本文件只管记忆库这一层。跨层全流程见 SKILL.md；单条作废语义（类型约束、churn、部分可逆性）见 `hermes-memory-providers` 的 `hermes-memory-providers` 的 `references/hindsight-curation-and-cleanup.md`。

## 端点

| 操作 | 方法与路径 |
|:--|:--|
| 列出 | `GET /v1/default/banks/{bank}/memories/list?limit=200&offset=N&state=valid\|invalidated` |
| 读单条 | `GET /v1/default/banks/{bank}/memories/{id}` |
| 改写 | `PATCH /v1/default/banks/{bank}/memories/{id}` |

**没有单条 DELETE。** `DELETE /v1/default/banks/{bank}/memories`（不带 query）= **清空整库**，是灾难性端点，永远不用。

## 三个必知行为

1. **默认 list 只返回 valid**。不带 `state` 参数时 total 恰等于 valid 数，已 invalidated 的条目一条都不出现。拿它当「清干净了吗」的复核会得到**假 0 命中**——归档里原文还在。复核必须显式再拉一次 `state=invalidated`。
   - `state=archived` 返回 HTTP 400——不存在该 state，只有 `valid` / `invalidated` 两态。
2. **observation 不可直接 curation**（HTTP 400）。派生 observation 的唯一清除路径是作废其**源 fact**（`source_memory_ids` 指向的那个 world/experience）——源死则派生随之剪除。
3. **已 invalidated 的条目不能直接改 text**（HTTP 400 "Cannot edit an invalidated memory; revert it to 'valid' first"）。三步固定顺序，每步单独 PATCH：
   ```
   ① {"state":"valid"}  →  ② {"text":"新内容"}  →  ③ {"state":"invalidated","reason":"..."}
   ```
   只做 ②+③ 会失败并留下「已 valid 但内容没改」的半成品状态。

## 清除一条的完整序列

```python
# 1) 定位：两个 state 都要扫
items = list(state="valid") + list(state="invalidated")
hit = [m for m in items if MARK_RE.search(json.dumps(m, ensure_ascii=False))]

# 2) 分两类处理
#    a) fact_type in ('world','experience') → 直接 PATCH state=invalidated
#    b) observation                          → 不动它，改作废它的源 fact
sources = {s for m in hit for s in (m.get("source_memory_ids") or [])}
for mid in sources | {m["id"] for m in hit if m["fact_type"] in ("world","experience")}:
    PATCH(mid, {"state": "invalidated", "reason": "..."})

# 3) 清归档原文（否则 grep 仍命中）
for m in [m for m in items if m.get("state") == "invalidated"]:
    PATCH(m["id"], {"state": "valid"})
    PATCH(m["id"], {"text": PLACEHOLDER})
    PATCH(m["id"], {"state": "invalidated", "reason": "..."})
```

## 代价：改 text 不是无副作用的编辑

`text` 字段的官方描述即写明：*"New fact text. Re-embeds the memory, drops its derived observations and links, and triggers re-consolidation."* 三重副作用：重新嵌入（向量变化）、**物理剪除派生子观测**（不可逆）、触发全库 reconsolidation（links churn，非局部）。

→ 批量改写前把 churn 计入代价并逐批记录；改 text 也要走 ①②③ 三步。

## 自动 retain：为什么「即时清完」必然漏

每轮 turn 结束，`run_agent.py` 调 `memory_manager.sync_all(user_text, response_text)`，hindsight 插件的 `auto_retain`（默认开）+ `retain_every_n_turns`（默认 1）就把这轮对话全文送去 LLM 抽取成新记忆。

→ **清理动作发生在本轮落库之前**，本轮的对话内容在清理之后才被提取。必须排**延时终扫**（延迟到本轮落库 + 抽取完成之后），否则记忆库会自己长回来。

配置位置：`~/.hermes/hindsight/config.json`（profile 级）或 `~/.hindsight/config.json`（legacy 共享），`auto_retain` / `retain_every_n_turns` 是插件配置键（不在 `config.yaml` 的 `memory:` 段里）。

## 源记忆正文在别处

作废 memory unit 不会删掉 `documents` / `chunks` 里的原文（这是纪律：必须保留可审计的原始输入）。若目标要求「连原始文档都不能留」，那是另一层清理（删 document），代价与影响面不同——先问用户。
