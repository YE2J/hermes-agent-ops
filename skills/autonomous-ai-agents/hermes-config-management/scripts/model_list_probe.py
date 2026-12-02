#!/usr/bin/env python3
"""打印某 provider 在 Hermes 两个面上的模型清单，用于判断
「厂商 /v1/models 有、选择器里选不到」是不是静态清单缺失。

用法：python3 scripts/model_list_probe.py <provider>      # 例: minimax-cn

输出两面：
  static  _PROVIDER_MODELS  → 静态表（选择器列表的数据源）
  picker  provider_model_ids → /model 与桌面端下拉实际拿到的清单（含缓存刷新）
改前/改后各跑一次做对照；要证明「来源就是静态表」，见
references/model-change-workflow.md §H 的内存模拟片段。
"""
import os
import subprocess
import sys

REPO = os.path.expanduser("~/.hermes/hermes-agent")
provider = sys.argv[1] if len(sys.argv) > 1 else "minimax-cn"

PROBE = '''
import sys
sys.path.insert(0, {repo!r})
p = {provider!r}
import hermes_cli.models as M
print("static   _PROVIDER_MODELS  :", M._PROVIDER_MODELS.get(p))
print("picker   provider_model_ids:", list(M.provider_model_ids(p, force_refresh=True)))
'''

code = PROBE.format(repo=REPO, provider=provider)
# 仓库自带的 .venv 才装齐 hermes_cli 的依赖（ruamel 等）；裸 python3 兜底再试一次。
for py in (os.path.join(REPO, ".venv/bin/python"), sys.executable):
    if not py or not os.path.exists(py):
        continue
    result = subprocess.run([py, "-c", code], capture_output=True, text=True)
    if result.returncode == 0:
        print("[interpreter]", py)
        print(result.stdout.rstrip())
        break
    tail = (result.stderr or "").strip().splitlines()
    print("[skip]", py, "->", tail[-1] if tail else f"rc={result.returncode}")
else:
    sys.exit("no working interpreter found — 在 ~/.hermes/hermes-agent 下找可 import hermes_cli 的 python")
