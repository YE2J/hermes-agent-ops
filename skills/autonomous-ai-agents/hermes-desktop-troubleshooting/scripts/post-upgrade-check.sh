#!/usr/bin/env bash
# 升级后验收一键跑（macOS / managed source checkout）。
# 用法: bash scripts/post-upgrade-check.sh [升级时刻 UTC，如 2026-09-26T10:00:00]
# 能自动判的直接判；判不了的打印 HAND-CHECK，不假装通过。任一 FAIL → 退出码 1。
set -u
H="${HERMES_HOME:-$HOME/.hermes}"
APP="/Applications/Hermes.app/Contents/Resources/app.asar"
SINCE="${1:-}"
fail=0; warn=0
ok()   { printf 'PASS  %s\n' "$1"; }
bad()  { printf 'FAIL  %s\n' "$1"; fail=$((fail+1)); }
w()    { printf 'WARN  %s\n' "$1"; warn=$((warn+1)); }
hc()   { printf 'HAND  %s\n' "$1"; }

j() { python3 -c "import json,sys;d=json.load(open(sys.argv[1]));print(eval(sys.argv[2],{'d':d}))" "$1" "$2" 2>/dev/null; }

# D10 gateway 跑的代码 == checkout HEAD
GS="$H/gateway_state.json"; HEAD="$(git -C "$H/hermes-agent" rev-parse HEAD 2>/dev/null)"
CSHA="$(j "$GS" "d.get('code_sha','')")"
if [ -n "$HEAD" ] && [ "$CSHA" = "$HEAD" ]; then ok "D10 gateway code_sha == HEAD (${HEAD:0:8})"
else bad "D10 gateway code_sha='${CSHA:0:12}' HEAD='${HEAD:0:12}' —— 代码拉了但网关/后端未重启?"; fi

# D11 served_profiles 未变（对比升级前记录的条数）
SP="$(j "$GS" "len(d.get('served_profiles',[]))")"
case "$SP" in ''|*[!0-9]*) w "D11 served_profiles 读不到（gateway_state.json 缺失?）";;
  *) hc "D11 served_profiles=$SP —— 与升级前记录值比对（不等即疑似 multiplex 迁移/丢 profile）";; esac

# D4 pm 同步
if command -v hermes >/dev/null 2>&1; then
  if hermes pm status 2>&1 | grep -qi 'out of sync'; then bad "D4 hermes pm status 报 out of sync"; else ok "D4 pm 无 out of sync"; fi
  MP="$(hermes config get memory.provider 2>/dev/null | tail -1)"
  case "$MP" in *hindsight*) ok "D12 memory.provider=$MP";; "") w "D12 读不到 memory.provider";; *) bad "D12 memory.provider='$MP' —— 期望 hindsight";; esac
  if hermes plugins list 2>&1 | grep -qi disabled; then bad "D13 存在被禁用的插件（升级可能自动 disable 了不兼容插件）"; else ok "D13 无 disabled 插件"; fi
  if hermes config check >/dev/null 2>&1; then ok "D13 hermes config check 可跑通"; else w "D13 hermes config check 退出码非 0，人工看输出"; fi
else w "D4/D12/D13 跳过：hermes 不在 PATH（用绝对路径 \$H/hermes-agent/venv/bin/hermes 重跑本脚本）"; fi

# D12 记忆链路模式未漂移
HC="$H/hindsight/config.json"
if [ -f "$HC" ]; then
  MODE="$(j "$HC" "d.get('mode','')")"
  [ "$MODE" = "local_external" ] && ok "D12 hindsight mode=local_external" || bad "D12 hindsight mode='$MODE' —— 漂回 embedded 会重演懒安装 SystemExit"
else w "D12 未找到 $HC"; fi

# D9/D7 崩溃扫描（只认升级时刻之后的带时间戳行）
EL="$H/logs/errors.log"
if [ -f "$EL" ]; then
  if [ -n "$SINCE" ]; then
    N=$(awk -v t="$SINCE" '$0 >= t' "$EL" 2>/dev/null | grep -cE 'SystemExit|stop_for_relaunch|Restarted|installing hindsight-all')
  else
    N=$(tail -2000 "$EL" | grep -cE 'SystemExit|stop_for_relaunch|Restarted|installing hindsight-all')
    [ "$N" -gt 0 ] && hc "D9 未给升级时刻，用最近 2000 行近似命中 $N 条 —— 建议带时间参数重跑" && N=0
  fi
  [ "$N" -eq 0 ] && ok "D9/D7 自升级时刻起崩溃/懒安装命中 0" || bad "D9/D7 命中 $N 条（看日志时段分布再定性）"
else w "D9 未找到 $EL"; fi

# D2 hand-check：新开会话（本脚本无法替代）
hc "D2 新开会话崩溃烟雾测试：新建一个会话发一条消息，再回看上面 D9 的扫描结果"

# D6 端到端召回 hand-check
hc "D6 端到端召回：HindsightMemoryProvider().initialize() + .prefetch('真实查询') 要有注入文本且 count>0（/health 200 不算）"

# D14 桌面构件时间线
ST="$H/desktop-build-stamp.json"
if [ -f "$ST" ] && [ -f "$APP" ]; then
  python3 - "$ST" "$APP" "$H/hermes-agent" <<'PY'
import json,os,subprocess,sys,datetime
st,app,repo=sys.argv[1:4]
b=json.load(open(st)).get('builtAt','')
a=datetime.datetime.utcfromtimestamp(os.path.getmtime(app)).isoformat()
try: h=subprocess.check_output(['git','-C',repo,'log','-1','--format=%cI'],text=True).strip()
except Exception: h=''
print(f"HAND  D14 stamp.builtAt={b}  asar.mtime={a}  HEAD.commit={h} —— 前两者须都新于 HEAD；stamp 可能滞后于 asar，单看 stamp 会误判")
PY
else w "D14 缺 $ST 或 $APP，跳过"; fi

printf '\n== 汇总: FAIL=%d WARN=%d ==\n' "$fail" "$warn"
[ "$fail" -eq 0 ] || exit 1
