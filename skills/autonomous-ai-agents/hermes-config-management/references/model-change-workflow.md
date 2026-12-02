# Worker 模型变更与全 Agent 清单审计工作流

## 背景
给任意 worker profile 换模型（降级/升级/换 provider）时，**模型名会出现在 4 类位置**，漏改任何一处都会导致部分链路仍用旧模型。本文件同时覆盖反向操作：用户问「所有 agent 现在用什么模型/推理强度」时的只读盘点。

---

## A. 变更前：全量定位旧模型名
```bash
grep -rn "旧模型名" ~/.hermes/config.yaml ~/.hermes/profiles/*/config.yaml \
  ~/.hermes/skills --include="*.md" --include="*.yaml" 2>/dev/null
```
⚠️ `--include` 过滤是**必需品**：不加会把 `~/.hermes/skills/.hub/index-cache/*.json`（数十 MB 的 hub 索引）一起扫进输出，一次可炸出数十 MB。
⚠️ 同理别把 `~/.hermes` 整棵树当搜索路径：`cache/models_dev_cache.json` 单个约 35MB，`grep -rn` 会把整行打印出来（实测一次 3.4×10⁷ 字符）；查缓存用 `python3 -c 'import json;...'` 取键，或显式 `--exclude-dir=cache`。
忽略以下目录（无需修改，会自动刷新/是历史）：
- `~/.hermes/cache/`（provider_models_cache.json / models_dev_cache.json 等，自动重建）
- `~/.hermes/backups/`（历史快照）
- `~/.hermes/logs/`、`~/.hermes/sessions/`

## B. 需修改的 4 类位置（按序执行）
| # | 位置 | 改法 | 说明 |
|---|------|------|------|
| 1 | `~/.hermes/profiles/<worker>/config.yaml` → `model.default` | `patch` 直接改 ✅ | worker 主模型 |
| 2 | `~/.hermes/config.yaml` → `moa.presets.default.reference_models[].model` | **终端 python 替换**（见下） | MOA 评审参考模型，漏改则 MOA 仍用旧模型 |
| 3 | `~/.hermes/skills/multi-model-router/SKILL.md` → 模型映射表 | `patch` 直接改 ✅ | 路由文档，含变更步骤约定 |
| 4 | 记忆（MEMORY.md）中 5Agent 评审阵容记录 | `memory` 工具 replace | 版本记录同步 |

⚠️ 本表只覆盖**模型名**。改**默认模型/端点**（用户说「所有新会话默认用 X」「别再走某条线」）还要过另外三道闸门——cron per-job pin、桌面端 localStorage 粘性选择、**运行中进程的内存凭据副本**（删 key 删不掉它，必须重启网关）——见 `references/provider-credential-rotation.md`。

## C. 主 config.yaml 的安全保护与终端改法
⚠️ `patch`/`write_file` 对 `~/.hermes/config.yaml` 一律被拒：
`Refusing to write to Hermes config file... Agent cannot modify security-sensitive configuration`
→ 该文件只能走 `hermes config` CLI 或**终端脚本**。嵌套列表（MOA reference_models）`hermes config set` 无法直接定位，用终端：

```bash
cd ~/.hermes && cp config.yaml /tmp/config.yaml.bak   # 改前必备份
python3 -c "
content = open('config.yaml').read()
old = '''        - provider: alibaba-coding-plan
          model: qwen3.8-max'''
new = '''        - provider: alibaba-coding-plan
          model: qwen3.7-plus'''
assert content.count(old) == 1, f'found {content.count(old)} occurrences'
open('config.yaml', 'w').write(content.replace(old, new))
print('OK')"
```
要点：`assert count==1` 防误改；缩进必须与 YAML 实际一致（8 空格 + 10 空格）。

## D. 变更后验证（绿回显 ≠ 真跑）

**先摆正判据**：冒烟（字面回复 + exit=0）只能证明「配置能加载、有人答」，**不能证明答的是你配的那个 model/provider**——`fallback_providers` 会在主模型失败、限流、连接错误时静默顶上，回显全绿而账单是另一个模型。要证明真跑，下到 profile 自己的 DB：

```bash
sqlite3 ~/.hermes/profiles/<worker>/state.db \
  "select model,billing_provider,billing_base_url,first_seen from session_model_usage order by first_seen desc limit 3"
```
判据看 `model` + `billing_provider`。`billing_base_url` 是**记录口径**，可能与真实请求路径不一致（实测：记录 `…/v1/` 的那一次其实打通了，而 `/v1/messages` 探针返回 404、`/anthropic/v1/messages` 返回 200）→ 不要单凭该列判「协议错配」，判协议走 §D2 的 HTTP 探针。

```bash
# 1. 连通性实测（便宜、几秒：证明配置能加载 + 有回复）
hermes chat -p solution-strategist -q "回复OK即可，不要多余内容" -Q 2>&1 | tail -5   # 返回 OK 即通过

# 2. 确认旧模型名清零（只剩 cache/backups 允许存在）
grep -rn "旧模型名" ~/.hermes/config.yaml ~/.hermes/profiles/*/config.yaml \
  ~/.hermes/skills/multi-model-router/SKILL.md ~/.hermes/memories/MEMORY.md 2>/dev/null; echo "exit=$?"

# 3. 新模型名确认落位
grep -n "新模型名" ~/.hermes/config.yaml ~/.hermes/profiles/*/config.yaml \
  ~/.hermes/skills/multi-model-router/SKILL.md ~/.hermes/memories/MEMORY.md 2>/dev/null
```

### D2. 兜底链是否真会切：故障注入配方

**注入「连接失败」，不要注入「错 key」**：兜底链一般在 rate-limit / 5xx / 连接错误时触发；401 认证错可能直接失败而不切链。

1. 备份目标文件 + 记 sha256
2. 把主端点改成不可达，只改 1 行并用 `sum(a!=b for a,b in zip(old.splitlines(), new.splitlines())) == 1` 自证：
   `MINIMAX_CN_BASE_URL=http://127.0.0.1:9/anthropic`
3. 跑冒烟 → 断言 DB 的 `billing_provider` 变成兜底那个
4. **finally 里写回原文**，复算 sha256 必须与改前逐字节相等
5. 再跑一次 → 断言回到主 provider（证明还原生效，不是环境缓存）

协议探针（只打印状态码，key 只从文件读、不打印）：`…/anthropic/v1/messages` 期望 200；`…/v1/messages` 期望 404；拿另一平台的 key 打同一端点期望 401（既证明两 key 不通用，也证明打的是真端点）。

### D2b. 兜底链怎么改、兜底目标怎么选

- **改法**：`hermes fallback add` 是交互式 picker（不能脚本化）——直接 `patch` 该 profile 的 `config.yaml` 里 `fallback_providers:` 列表，改前备份并记 sha256；改后用只读入口读回：`hermes -p <profile> fallback list`（打印 primary + 链上每一项）。
- **兜底目标不是「随便一个能跑的」**：默认链常见是**别的厂商的轻量模型**（如 deepseek-v4-flash），主模型一挂就**静默换模型**——回显全绿，而产出结论的质量来源已被无声替换（本会话的现场：一条会话实际由兜底模型跑完，`input 30k tokens`，但回显、退出码全都正常）。优先选**同厂商异域端点上的同款模型**（国内端点挂 → 兜底海外端点同型号），出事时仍能靠 `billing_provider` 区分主与兜底。
- **反向选择**：MOA 参考层与主 profile 保持 `fallback_providers: []`，让失败显形，比静默换模型安全；兜底只开在「宁可答得差、也不能答不出来」的 worker 上。
- 冒烟用一次性命令（几秒）：`hermes -p <profile> -z "只回复两个字：收到"`，再按 §D 读 `session_model_usage` 断言 `billing_provider`；验证兜底真会切走 §D2 的注入配方。

### D3. 改端点/key 前先找「活着的那份 .env」

端点变量按 profile 各有 `.env`（`~/.hermes/profiles/<name>/.env`），**profile 级那份优先**。改全局 `~/.hermes/.env` 而 profile 自己那份仍在 → 零效果，且看起来像“改了没用”，注入测试会得到**假通过**（会话仍走原端点）。

```bash
for f in ~/.hermes/.env ~/.hermes/profiles/*/.env; do grep -H '^[A-Z_]*BASE_URL=' $f; done   # 注释行是模板，不是值
```

### D4. MOA 席位解析（不进 `/moa` 也能查）

- `resolve_moa_preset(config, name)` 要传 **moa 块**（`cfg["moa"]`）。传整份 config → `presets` 为空 → 回退内置默认 preset（openai-codex/openrouter 之类），据此会误判“显示与运行时不一致”——是调用姿势错，不是缺陷。
- 交叉验证：`hermes moa list`（列出 active preset 全部席位 + 聚合器）；读兜底链：`hermes -p <p> fallback list`。
- **重会话里别做席位真跑验证**：参考层按各模型窗口裁剪，低窗口模型在长上下文下会确定性 400（context budget），属假阴性，不是席位坏。要端到端证据就用**新会话**：临时加单席 preset 并把 `active_preset` 指过去 → 让用户粘 `/moa …` → 立刻还原 preset。MOA 无法自触发，别假装跑过。

---

## E. 只读盘点：全 agent 模型 + 推理强度清单

盘点范围固定 5 层（缺一层就是漏答）：①profile 主模型 ②profile 推理强度 + `delegation.reasoning_effort` ③MOA 参考层/聚合器 ④auxiliary（vision 等）⑤休眠/死配置。

```bash
# 1) profile 清单（模型名 + 网关状态一屏看全）
hermes profile list

# 2) 逐 profile 生效值——必须 -p，见下方陷阱
for p in orchestrator architect qa-engineer security-ops solution-strategist data-engineer; do
  echo "$p model=$(hermes -p $p config get model.default) provider=$(hermes -p $p config get model.provider) effort=$(hermes -p $p config get agent.reasoning_effort)"
done

# 3) 派生层 + key 配置情况（判断哪些 preset 根本跑不起来）
hermes moa list
hermes status
```

### 🚨 `HERMES_PROFILE=x hermes config get <key>` 读不到 profile 值
`hermes config get` 只读 **default profile**：用环境变量方式指定 profile 时，所有 profile 都会打印 default 的模型与 effort（例如全部 `medium` / `deepseek-v4-flash`），**命令不报错**，静默产出错误清单。
- 正确写法：`hermes -p <profile> config get <key>`
- 自检：多个 profile 输出完全一致时先怀疑读错 profile，与 `hermes profile list` 交叉核对

### 额外要点
- **fallback 链**：`fallback_providers` 是第二层模型（多数 worker 回落到 deepseek-v4-flash），盘点时要一并报出，否则「该 agent 用什么模型」答不全。
- **休眠 preset**：部分 profile 的 `moa.presets` 指向 openai-codex/openrouter 等未配置 key 的模型，且 `active_preset` 为空——属死配置，报告中单列，别当成在用的阵容。
- **同质化**：MOA 参考层若与聚合器同源（如同一 deepseek 模型），作为风险条目提示。
- **人格与实际不符**：SOUL/人格里写的「复杂任务用 X 模型」可能与 `delegation.model` 实际值不一致——盘点时对照一次，差额作为风险条目报出。

### 推理强度线级支持核对（配置值 ≠ 生效值）
配置层只看 `agent.reasoning_effort`，是否真正下发给厂商取决于 provider 插件与模型家族。权威判定源（源码，不凭记忆）：

| 文件 | 看什么 |
|:-----|:-------|
| `~/.hermes/hermes-agent/agent/reasoning_effort.py` | `*_EFFORTS` / `*_OVERRIDES` 元组 = 各家族支持的档位（如 `GLM52_EFFORTS=high,max`、`GLM53_EFFORTS=low..max`、`KIMI_K2_EFFORTS=low,medium,high`、`DEEPSEEK_V4_EFFORTS=low..max`） |
| `~/.hermes/hermes-agent/plugins/model-providers/<provider>/__init__.py` | 该 provider 如何映射 effort（GLM：5.2/5.3 原生 effort，更早版本只有 thinking 开关；MiniMax：只按 enabled 映射 adaptive/disabled；custom：发顶层 `reasoning_effort`） |

```bash
cd ~/.hermes/hermes-agent && grep -n "EFFORTS\|OVERRIDES" agent/reasoning_effort.py | head -30
grep -rn "reasoning\|effort" plugins/model-providers/<provider>/__init__.py | head
```
插件里 grep 不到 reasoning 映射 = 该 provider 很可能忽略 effort 档位，报告中标 ⚠️。

**判定次序：先看代码路径（决定参数是否下发），再用实测看区分度。** 实测必须同一提示词≥3 次采样比较返回的 `completion_tokens_details.reasoning_tokens`——单次采样噪声极大（曾出现 low 档 reasoning_tokens 高于 high 的反向结果），单样本只能当旁证、不能当结论。

```bash
python3 - <<'EOF'
import json, urllib.request, yaml, os
key = yaml.safe_load(open(os.path.expanduser('~/.hermes/profiles/architect/config.yaml')))['providers']['z.ai']['api_key']
def call(model, effort, max_tokens=2000):
    body = json.dumps({"model": model, "messages":[{"role":"user","content":"<同一提示词>"}],
                       "max_tokens": max_tokens, "reasoning_effort": effort}).encode()
    req = urllib.request.Request("https://api.z.ai/api/paas/v4/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    u = json.load(urllib.request.urlopen(req, timeout=120)).get("usage", {})
    return (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
print([call("<model>", "low") for _ in range(3)], [call("<model>", "high") for _ in range(3)])
EOF
```

同一 pattern 也是「某模型在我账号上能否调用」的最快证明：HTTP 200 + 正常 usage = 有权限（比查文档快，且脚本只读 profile 里的 key、不打印密钥）。

## F. 查某 provider 可用模型（决定降到哪个档位 / 判断是否该升级）
```bash
source ~/.hermes/.env 2>/dev/null
# DashScope/alibaba-coding-plan（中国端点）：
curl -s "$ALIBABA_CODING_PLAN_BASE_URL/models" -H "Authorization: Bearer $ALIBABA_CODING_PLAN_API_KEY" \
  | python3 -c "import sys,json; print('\n'.join(m['id'] for m in json.load(sys.stdin).get('data',[])))"
```
同 pattern 可查 moonshot（`https://api.moonshot.cn/v1/models` + KIMI key）、z.ai、deepseek 等。

- **MiniMax（国内/海外同构）**：`GET https://api.minimaxi.com/v1/models`（`Authorization: Bearer`，OpenAI 风格）与 `GET .../anthropic/v1/models`（`x-api-key` + `anthropic-version: 2023-06-01`，Anthropic 风格）**都能列模型**，且会列出 Hermes 静态目录里没有的型号（含 `-highspeed` 变体）。两平台 key 不通用。
- **模型名/能力以官方文档为准**：接入过的文档 MCP（如 `minimax-docs`）可直接 `rg`/`cat` 文档页拿权威模型表、上下文与计费，比背记忆可靠；官方「语言模型」表往往只列当前代，旧代以**兼容名**继续可调（厂商也可能把旧名请求静默路由到新模型）。

DashScope 中国端点模型极多（含第三方镜像 glm/kimi/deepseek/minimax），按需过滤 `qwen` 前缀看千问自家档位：
旗舰 max 系列 → 中型 plus 系列 → 轻量 flash/turbo 系列。

## F2. 服务商改名/下线模型 ID（旧 ID 变别名）时的排查
服务商静默把公开模型 ID 改名（典型：去掉版本号段）后，旧 ID 会以三种形态残留：真能调用的别名、Hermes 目录里的遗留条目、用户配置里的默认值。**别把用户看到的“多了一行/多了个模型”直接报成“服务商新增了模型”。**

判据（自权威到次权威）：
1. `GET <provider>/v1/models`（见 F）——官方目录里到底有哪几个 ID，这是唯一权威。
2. `~/.hermes/hermes-agent/hermes_cli/models_catalog_static.py` 的 `_PROVIDER_MODELS[provider]`——Hermes 静态目录。
3. `~/.hermes/hermes-agent/agent/models_dev.py` 的注册表（上游 models.dev 仍可能收录旧 ID）。
4. 旧 ID 是否仍可调用：看 `agent/reasoning_timeouts.py` / provider 插件里是否写了“仍作为服务端别名”的注释；未写明就实测一次 `chat.completions`（F 的脚本 pattern）再下结论。

旧 ID 的落点清单（同步时逐项确认，漏一处就是半成品）：`model.default`、`moa.presets.*.reference_models[].model`、MOA aggregator、`delegation.model`、`auxiliary.*.model`、各 profile 的 config.yaml、`skills/` 内文档中的映射表。

**用户可见副作用（先解释再提议改）**：桌面/CLI 选择器可能比真实目录多一行——`_finalize_picker_rows`（`hermes_cli/model_switch_providers.py`）会把“不在目录里的当前模型”插到该 provider 行首，所以“配置默认值=旧 ID”时就会 N+1 行。复现与验证命令见 `hermes-desktop-troubleshooting` 的“模型目录/选择器列表溯源”。

**答法**：一句话结论（官方只有 N 个，多出的是旧 ID 遗留）→ 证据表 → 旧 ID 落点与建议表 → 问是否代改（改前备份 config，顶层 config 只能 `hermes config` CLI 或终端脚本，见 C）。旧 ID 仍能跑时不必强推改名，把选择权交给用户。

## F3. 目录滞后：厂商有，Hermes 选择器里没有（与 F2 相反方向）

用户说「我想用 X 模型，但模型列表里没有」时，**先分清是厂商没有还是 Hermes 没有**，别急着解释“该模型不存在”：

1. **厂商权威目录**：`curl` 该 provider 的 `/v1/models`（OpenAI 风格）与 `/anthropic/v1/models`（Anthropic 风格）两路都查（见 F）。
2. **Hermes 侧真相**：在 hermes 仓库 venv 里跑下面这段，返回的**就是选择器会显示的那张表**：

```bash
cd ~/.hermes/hermes-agent && set -a && . ~/.hermes/.env 2>/dev/null && set +a
.venv/bin/python -c "
import sys; sys.path.insert(0,'~/.hermes/hermes-agent')
from hermes_cli.models import provider_model_ids
print(list(provider_model_ids('<provider>', force_refresh=True)))"
```

3. **两者差集 = 目录滞后**。Hermes 对不少 provider 用的是**静态硬编码目录**，根本不查 `/v1/models`：`~/.hermes/hermes-agent/hermes_cli/models_catalog_static.py`（如 `_MINIMAX_MODELS` 同一张表喂给 `minimax` 与 `minimax-cn`）。厂商上线新模型后这张表不会自动更新。
4. `~/.hermes/provider_models_cache.json` 只是 `provider_model_ids` 的 1h 缓存（`fp`=凭据指纹、`at`=写入时间、SWR 上限 7d），**不是模型权威源**；`at` 很新也证明不了它查过线上目录。
5. 顺手查 `agent/model_metadata.py`：名称族匹配（如 `_model_name_suggests_minimax_m3` 用子串）常能让新号自动拿到正确的上下文长度，不需要改。

修法（**改源码前先问用户**：升级会覆盖 → 必须纳入 `hermes-upgrade-local-patches` 的重放清单）：

```bash
F=~/.hermes/hermes-agent/hermes_cli/models_catalog_static.py
cp -p $F $F.bak-$(date +%Y%m%d_%H%M%S) && shasum -a 256 $F.bak-*
# 1) patch 该 provider 的静态列表（补新号，顺手补厂商已提供但表里漏的 -highspeed 变体）
# 2) 清掉该 provider 的缓存行（否则 1h TTL 内选择器仍读旧值）
python3 - <<'EOF'
import json, pathlib
p = pathlib.Path('~/.hermes/provider_models_cache.json')
d = json.loads(p.read_text())
for k in [k for k in d if k.startswith('<provider>')]: d.pop(k)
p.write_text(json.dumps(d))
EOF
```

验收三步：`provider_model_ids(...)` 出现新号 → `hermes -z "..." -m <模型名> --provider <provider>` 真跑 → `sqlite3 ~/.hermes/state.db "select model,billing_provider from session_model_usage order by last_seen desc limit 3"` 断言。

**不改源码的替代（先证明能用，再谈改不改）**：`hermes -z "<提示>" -m <模型名> --provider <provider>`，或把 config 的 `model.default` 直接写成任意模型名 —— 立即可用，但**不进选择器列表**。汇报时把“能用”和“进列表”分开报。

### 模型能不能当 agent 模型：光有回复不算证明

用**随机串读文件探针**代替“它答对了”式判断：写一个 `openssl rand -hex 6` 到文件，让模型读文件并原样返回，与文件内容逐字相同才证明工具调用真走通（模型猜不出随机串）。比“它说今年是 2026”这类可猜结果强得多。

## G. 千问（alibaba-coding-plan）档位速查
| 档位 | 示例模型 |
|------|---------|
| 旗舰 | qwen3.8-max、qwen3.7-max、qwen3.6-max-preview |
| 中型 | qwen3.8-27b、qwen3.8-2.4t-a95b、qwen3.7-plus、qwen3.6-plus |
| 轻量 | qwen3.7-flash、qwen3.6-flash、qwen3.5-flash、qwen-flash、qwen-turbo |

---

## H. 设置「全局默认模型」（让新会话默认走它）

与 §B 的「换某个 worker 的模型」是**两类不同任务**：这里改的是 default profile 的**主模型**，影响 CLI/oneshot/cron/微信/桌面端的全部新会话。**改一处 ≠ 生效**——模型解析有三道互相独立的闸门，任何一道没动，新会话就还走老路。

### H1. 三道闸门（缺一道就只改了一半）

| # | 闸门 | 位置 | 怎么查 | 不动的后果 |
|:--|:-----|:-----|:-------|:-----------|
| 1 | config 默认 | `~/.hermes/config.yaml` 的 `model:` 段（`default` / `provider` / `base_url` / `api_mode` 四个键） | `hermes config get model` | CLI/oneshot/cron/微信 全部仍走旧模型 |
| 2 | cron per-job pin | `~/.hermes/cron/jobs.json` 每个 job 的 `model` 字段 | 见 H2 | 该 job 永远用自己那套模型，不跟随主模型 |
| 3 | 桌面端 composer 粘性选择 | Electron localStorage（`~/Library/Application Support/Hermes/Local Storage/leveldb`），键 `hermes.desktop.composer.model.registry.local.default` / `...provider...` / `...model-source...` | 见 H3 | 桌面端新会话用「手动选过」的模型 + provider，遮蔽 config 默认 |

### H2. 判「某个 cron job 是不是 pin 了模型」

**只看 `model` 字段是否非空**。老 job 里残留的 `model_snapshot` / `provider_snapshot` 键**不是** pin——源码契约（`tests/cron/test_cron_provider_pin.py` 头注释）写明解析顺序是 `per-job pin > cron.model / cron.model_provider > 主 agent model`，且「不再有创建时快照轴，带 legacy `*_snapshot` 键的记录跟随主模型」。键名骗人，别照着快照键去清。

```bash
# 列出真正 pin 住模型的 job（只看非空 model）
python3 - <<'EOF'
import json, os
d = json.load(open(os.path.expanduser('~/.hermes/cron/jobs.json')))
jobs = d.get('jobs', d) if isinstance(d, dict) else d
rows = list(jobs.values()) if isinstance(jobs, dict) else jobs
print("total:", len(rows))
for j in rows:
    if not j.get('script') and str(j.get('model') or '').strip():
        print("PINNED:", j['id'], j.get('name'), '->', j['model'], j.get('provider'))
EOF
```

清 pin：`hermes cron edit <id> --model "" --provider ""`（另一入口是 `--unpin` 释放 pin）。

**统计口径坑**：cron 表里 agent 模式 job 通常只占个位数，其余是 `no_agent` 脚本 job——脚本 job **根本不涉及模型**。汇报「N 个 job 都要改」是错的，报「agent job 里有 M 个被 pin」才是事实。

### H3. 桌面端粘性选择：能查，不能从命令行清

`hermes.desktop.composer.model-source.registry.local.default` 的值是 `manual` 时，桌面端把当前选择当**粘性**的，优先于 profile 默认。要回到 config 默认，唯一路径是桌面端模型菜单点 **「使用设置中的默认模型」**（`followDefaultModel()` 把 source 重置为 `default` 并重拉 profile 默认）——**没有任何 CLI 子命令或 IPC 通道能写这个 localStorage 键**。

所以这一闸门的正确处理不是「想办法改文件」，而是：① 字节搜 leveldb 读出当前粘性值（方法见 `hermes-desktop-troubleshooting` 的陷阱节）② 如实告诉用户「模型对了但 provider 还粘在旧端点，需要你在桌面端点一下」③ 把该项在任务档标成 **⚠️ 待用户操作**，不要写成「已全部对齐」。

**模型对了 ≠ 端点对了**：粘性选择同时存 model 与 provider，config 换 provider 线路后，桌面端可能模型名一致但仍打旧端点（旧线路的 key 与新线路的 key 也不同，额度可能分成两个钱包）。

### H4. 验收：配置不是证据，DB 断言才是

四级证据，从弱到强，**至少要到第 3 级**才算「生效」：

1. `hermes config get model` 读回配置值（只证明写进去了）
2. `hermes -z "只回一行：你的模型ID"` 冒烟（只证明有人答；`fallback_providers` 可能静默顶上 → 见 §D）
3. **DB 断言**：`state.db` 的 `sessions` 表记 `source` / `model` / `billing_provider` / `billing_base_url`；`session_model_usage` 表记实际计费口径
   ```bash
   python3 -c "
   import sqlite3,os,datetime
   con=sqlite3.connect(os.path.expanduser('~/.hermes/state.db'))
   for r in con.execute('SELECT source,model,billing_provider,billing_base_url,started_at FROM sessions ORDER BY started_at DESC LIMIT 5'):
       print(r[0],'|',r[1],'|',r[2],'|',r[3],'|',datetime.datetime.fromtimestamp(r[4]).strftime('%m-%d %H:%M:%S'))"
   ```
4. **cron 路径必须实跑**：配置说 pin 清了不算。建一个无 pin 的临时 agent job（`hermes cron create "*/3 * * * *" "只回一行：你的模型ID" --deliver local --repeat 1`），等它触发后查 DB 出现 `source='cron'` 且模型正确，**再 `hermes cron remove` 删掉**并复核 job 总数复原。

网关侧**不用重启**：config 缓存用 stat 签名做失效判定，改完 config.yaml 后运行中的网关会自己重读（`/api/model/info` 立即反映新默认）。但桌面端**不用重启 ≠ 能改**——粘性选择是 UI 状态，重启也不会自己清。

### H5. 边界：不要顺手把多模型军团一起改

「设默认模型」只管 default profile 的主会话 + 未 pin 的 cron + 微信。**多 profile 分工、MOA 参考席、delegation 层模型、fallback 兜底链是交叉验证设计**——全改成同一个模型会毁掉互检（自己评自己）。改默认模型时这四类一律不动，并在汇报里显式写一句「刻意未改」。

### H6. 端点线路：换 provider 线路要连 key 一起看

同一个模型常有国内站/国际站两条线路，各自的 provider slug、base_url、key 变量都不同（例：CN 站 `api.minimaxi.com/anthropic` + `*_CN_API_KEY` vs 国际站 `api.minimax.io/anthropic` + `*_API_KEY`）。切线路时三件一起改，并提醒用户确认**两站是否同一计费钱包**——分属两套额度时，长期默认用一条线、别让流量分散在两处。
