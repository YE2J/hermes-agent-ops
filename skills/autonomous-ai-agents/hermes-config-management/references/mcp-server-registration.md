# 第三方 MCP 服务接入 Hermes（深度）

SKILL.md 的「接入第三方 MCP 服务」节是硬规则；本文放命令细节、故障对照与判断表。

## 判断表：这个工具该怎么接

| 工具形态 | 接法 | 先验什么 |
|---|---|---|
| 自带 MCP 服务（stdio） | `hermes mcp add <name> --command <绝对路径> --args <subcmd>` | 沙盒装 + 裸手握手（`scripts/mcp_stdio_probe.py`） |
| 自带 MCP 服务（HTTP/SSE） | `hermes mcp add <name> --url <endpoint>`（交互问两轮，非交互用 `printf 'n\ny\n' \|`） | `curl -s -o /dev/null -w '%{http_code}' -L <endpoint>` 通后跑 `scripts/mcp_http_probe.py` 看工具数与真实返回 |
| 只给 CLI、无 MCP | 不接 MCP，直接用终端命令；需要时再写 skill 包住流程 | `--help` 出子命令表即可用 |
| 自带 agent skill | 单独装进 `~/.hermes/skills/<name>/`（`SKILL.md` 需 `name`+`description`） | frontmatter 可解析、`references/` 一起拷 |
| 需要 post-MCP 才能装 skill | 拆两步：`hermes mcp add` 管 MCP，vendor 的 skill-only 开关管 skill | vendor `setup --dry-run --json` 看它打算改什么 |

## vendor setup 的读法与分寸

```bash
<bin> setup --client hermes --dry-run --json     # plannedActions / backupPath / doctor
<bin> setup --skill-client hermes --dry-run --json  # 只要 skill 的清单
```

- `plannedActions[].target` 告诉你它要碰哪些文件；出现 `~/.hermes/config.yaml` 就走「MCP 归 hermes CLI、skill 归 vendor」的拆分路线。
- **vendor 生成的注册命令要自己验**：实测其给 Hermes 写的 `npx -y <pkg>@<ver> mcp` 在本机（bin 不在子进程 PATH）直接失败。规则永远是绝对路径。
- vendor 的 `doctor` 报告缺分析引擎之类的 `missing_analysis_engine` 只说明该能力当前不可用，不等于整个服务不能用——按能力表只承诺可用的那部分。

## 故障对照表

| 现象 | 真因 | 处理 |
|---|---|---|
| `sh: <bin>: command not found`（只出现在 stderr） | 用 npx/裸名且 bin 不在子进程 PATH | `command` 改绝对路径（`npm prefix -g` + `/bin/<bin>`） |
| 客户端「连不上」/ 1~2s 超时 | 冷启动接近默认 `mcp_discovery_timeout: 1.5` 秒 | `--connect-timeout 60` |
| `ERR_DLOPEN_FAILED` / `NODE_MODULE_VERSION` | 原生插件按别的 Node ABI 编译，而 Hermes 用托管 Node 跑 stdio | 用 `~/.hermes/tools/node-*/bin/node` 复跑握手定位；按托管 Node 重装/重建依赖 |
| 握手成功但 `tools/list` 为空 | 服务分阶段注册，或需要 env/凭据 | 补 `--env KEY=VALUE`；看子进程 stderr（Hermes 侧落在 `~/.hermes/logs/mcp-stderr.log`） |
| 工具数上百/上千 | 工具表被长期占用 | `hermes mcp configure <name>` 收窄 include；先全量接一次拿清单再收窄 |
| `add` 回显 `Cancelled.` 但退出码 0、`mcp list` 里没这个 server | 两个交互问答只喂了一个空行（`Enable all N tools?` 那一步被判取消），配置根本没写盘 | 用 `printf 'n\ny\n' \| hermes mcp add ...`，并事后 `grep -n -A4 '<name>:' ~/.hermes/config.yaml` 验证落盘 |
| 免鉴权服务却被要求提供 API key | 第一个问题 `Does this server require authentication?` 默认答案就是 Y | 答 `n`；空 key 也能连上，但会留下错误的 auth 语义 |

## 生效与验证

```bash
hermes mcp list                 # 配置与工具数
hermes mcp test <name>          # 真连：这是验收依据
hermes logs mcp --since 10m     # 子进程 stderr 的行级日志
```

### HTTP MCP 的功能验收（跑完整条链，不只看工具数）

```bash
python3 ~/.hermes/skills/autonomous-ai-agents/hermes-config-management/scripts/mcp_http_probe.py \
  <endpoint> --call '<tool名>' --args '{"query":"<检索词>"}'
```

- 探针输出 `server / proto / session / tools` 四行；带 `--call` 时额外打印返回正文（截 1200 字符）。
- SSE 响应要剥 `data: ` 前缀；只回 `event: message` 没解析 = 误报失败。
- 不回 `Mcp-Session-Id` 是 stateless 服务的正常行为，不要因此重试或改接入方式。
- 最后一个判据：返回的是**真实业务内容**（文档正文 chunk / 数据行），不是空 content 或“工具不存在”之类的壳。

- 生效时间：配置写入即时可见（`hermes mcp list`），**会话内的工具表要新会话才刷新**——主动告知用户，别写成「已生效」。
- 为生效而重启网关会消耗微信投递的重试预算（见 `weixin-delivery-loss-recovery`）；能用 `hermes mcp test` / 新会话验证就别重启。
- 回滚一行：`hermes mcp remove <name>`；若同时全局装了 CLI，再 `npm uninstall -g <pkg>`。

## 合规与边界

第三方逆向/抓包类服务通常自带 DISCLAIMER（仅限自有或已获授权目标；商业引擎须自带合法授权）。接入汇报里**提醒一次即可，不阻塞**，也不要替用户下合规结论。
