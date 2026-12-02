# 会话身份与血统判定（新会话 / 分支 / 压缩续接 / 子代理）

用户问「这是新会话还是分支」「为什么 UI 把我这条显示成分支」时用本页。判定**只读 state.db 的标记字段**，不看 UI 形状。

## 一、判定表（唯一权威依据）

| 判据（`sessions` 行） | 会话类型 | 消息起点 | 侧栏可见性 |
|---|---|---|---|
| `model_config._branched_from` 非空 | `/branch`（别名 `/fork`）真分支 | 父会话**完整副本** | 可见，缩进子行 |
| `model_config._reset_from` 非空 | `/new` 等重置后的续接（新会话） | **空**，不继承历史 | 可见，缩进子行 |
| 父行 `end_reason='compression'` | 压缩延续链 | 延续（同一条对话） | 按 tip 展示，不单独出子行 |
| `model_config._delegate_from` 非空 | 子代理/委派运行记录 | 独立 | **不进**侧栏（`_LISTABLE_CHILD_SQL` 过滤） |

要点：**`parent_session_id` 非空 ≠ 分支**。重置续接故意保留它，源码注释原文：a reset starts a separate user-visible conversation though rows keep parent_session_id for lineage（`hermes_state_common.py` 的 `_LISTABLE_CHILD_SQL` / `_RESET_CHILD_SQL` 上方）。

## 二、取证命令（只读，别写生产库）

```bash
sqlite3 -header -line ~/.hermes/state.db <<'SQL'
SELECT id, source, parent_session_id,
       json_extract(model_config,'$._branched_from') AS branched,
       json_extract(model_config,'$._reset_from')     AS reset_from,
       end_reason, archived, hidden,
       datetime(started_at,'unixepoch','+8 hours') AS started_cst,
       datetime(last_activity_at,'unixepoch','+8 hours') AS last_cst
FROM sessions ORDER BY started_at DESC LIMIT 5;
SQL
```

配套取数：

| 目的 | 命令要点 |
|---|---|
| 父会话何时结束、怎么结束 | 对父 id 再查 `end_reason` / `ended_at`：手动重置写 `session_reset`（`gateway/session.py` 是 `decision.reset_reason or "session_reset"`），自动重置才有具体 reason |
| 是否自动重置 | `gateway_routing.entry_json` 里 `was_auto_reset` / `auto_reset_reason` / `is_fresh_reset` / `prev_session_id`；表结构是 `(scope, session_key, entry_json, updated_at)`，**没有** `session_id` 列，别照常识写 SELECT；`~/.hermes/sessions/sessions.json` 只是它的 legacy 镜像 |
| 整条聊天信道的历史链 | `SELECT id,parent_session_id,datetime(started_at,...) FROM sessions WHERE source='<平台>' ORDER BY started_at DESC` —— 父链逐条指向上一条即「重置链」，不是同层分支集群 |
| 血缘/压缩 | `hermes_state_sessions.py` 的 `_session_lineage_root_to_tip`、`_project_compression_tips`（root→tip 投影，`_lineage_root_id`/`_lineage_ids`） |

## 三、UI 为什么会显示成「分支」

| 层 | 机制 |
|---|---|
| 后端产出 | `session.list` 每行带 `parent_session_id`；重置续接也带 |
| 桌面侧栏 | `flattenSessionsWithBranches()`（`apps/desktop/src/lib/session-branch-tree.ts`）：父会话**也在当前可见列表里**的子行被缩进，并由 `SessionStatusDot` 画 `└─ `/`├─ ` 树形前缀（`app/chat/session-status-dot.tsx`，prop `branchStem`） |
| 字面「分支」 | UI 里唯一的字面词是行尾 ⋮ 菜单的动作项（i18n `sidebar…branchFrom`），语义是「从这条会话开一个分支」，**不是给本条打的标签** |

结论句式：你看到的是**血缘树**，不是分支集群。侧栏没有关闭嵌套的开关（全仓库 grep 无相关 setting）。

## 四、答法模板（本用户偏好，照这个顺序）

① 一句话结论（是/不是分支，为什么）→ ② 判定机制表（判据 / 本会话实际值 / 真分支会是什么）→ ③ 逐行对账表（截图行 ↔ DB 行 ↔ parent），父链对得上就是最有力的证据 → ④ 给一条用户能自己复现的只读命令 → ⑤ 明确「不擅自改核心」；若要动（提 issue / 本地补丁），先给选项表等裁决。

对照实测：判定结论必须是**执行过命令的输出**支撑；只有 UI 截图时不得下断言——先取 DB，再用截图行与 DB 行逐行对齐。
