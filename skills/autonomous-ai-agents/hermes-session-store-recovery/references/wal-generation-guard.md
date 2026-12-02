# WAL 代际守卫：机制、平台差异、恢复动词

## 机制（写结论时按此描述）

- 每个 `SessionDB` handle 在打开时记录 `state.db-wal` / `-shm` 的 `(st_dev, st_ino)`。
- 之后每次写入前比对当前路径：路径下那个 inode 不见了、或换成了别的 inode → `_wal_generation_was_lost()` 为真。
- 处置：置位**粘性**标志 → 抓取`retired-wal` 产物 → 抛 `DeletedWalGenerationError`（错误码 `deleted_wal`）→ 该进程之后所有写库动作全部失败，直到进程重启。
- 粘性标志在这一次检测后不会自行恢复（除非 handle 被干净地 close 并重新 adopt）。所以"报错连发多轮"= 一个事件。
- 主文件 `state.db` 本身被替换是**另一条**分支（`StateDbReplacedError`，错误码 `replaced`）：症状相似但诊断/建议不同，先看错误码尾号。
- 进程关闭路径也会发现丢失（`trigger: close`），因此*捕获时间*不一定是*丢失时间*；有时某进程会带着一个早已失效的旧代际活很久，到关库时才暴露。

## 平台差异（容易引用错守卫）

- `iter_deleted_sqlite_sidecar_holders()` 是 **Linux-only**：靠 `/proc/<pid>/fd` 的 ` (deleted)` 后缀找持有者，macOS/Windows 恒返回空。
- 因此 macOS 上"打开前拒绝"（`refuse_deleted_wal_generation`）不会生效；实际报错来自**进程内身份比较**。描述成因时不要说是"holder 扫描拒开"。
- 相关代价：“停掉所有写者再重开”的建议在 macOS 上无法被自动执行，只能由人来做——出建议时要写出这一步。

## 产物与恢复能力

| 产物 | 内容 | 能干什么 |
|---|---|---|
| `state.db.retired-wal-*/` | `manifest.json` + WAL/SHM 拷贝 +（仅当主文件 ≤512 MB）`state.db` 副本 | `main.mode=copied` 时可用 `hermes sessions recover --source <dir>/state.db --inspect-only` 检视，再决定那些提交要不要合回主库；`header_only` 仅取证 |
| `sessions/<session_id>.jsonl` | 写库失败时转存的消息 | 事实上的“抢救输出”，向用户说明损失面时引它 |
| `pending_messages/pending-*.json` | 网关侧待发消息 | 同上（网关场景） |
| `state.db.pre-update-emergency-*.bak` | 更新前整库副本 | 回滚基准；体积接近库大小，清理前先确认 |

恢复相关 CLI 动词（先 `hermes sessions --help` 看当前版本实际有哪些）：`recover`（重建到另一个干净库）、`repair` / `repair-routing`、`optimize`（合并 FTS 段 + VACUUM，不改数据）、`optimize-storage`（迁移搜索索引布局，大库腾空间）、`prune` / `archive`。

## 未复现的成因变体（不得当成结论）

以下机制在受控沙盒（`HERMES_HOME` 指向 `state.db` 副本，长连 holder + 短命进程）里**没有复现**出代际丢失，因此写报告时**不要断言它们是成因**：

1. 短命 RW 连接（含真实 `SessionDB()`）打开→读→干净关闭，同时另一进程持有长连。
2. 真实 CLI 子命令（如 `hermes insights`）跑完关闭，另一进程持有长连。
3. 旧进程在新进程已打开后干净关闭（模拟“重启重叠”）。

三者都没能删掉 `-wal`——SQLite 通过 shm 正常协调兄弟连接。结论写法："已定位到事件类别（谁在何时换代），未定位到具体进程；沙盒 3 变体未复现，不把猜测写成结论"，并挂 `scripts/wal_inode_monitor.py` 等下次复现。

## 汇报口径

- 先回答用户真正在问的：“我的数据坏了吗？”——用 `quick_check` + 行数回答，再说机制。
- 命令回显可能很长（stack trace、清单）：只引关键几行，其余用路径指路。
