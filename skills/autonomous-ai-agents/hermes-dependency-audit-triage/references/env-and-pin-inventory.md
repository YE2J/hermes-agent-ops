# 环境清点 / 依赖反查 / 与上游对版本

三段都可直接跑；`tomllib` 需 py3.11+（用某个环境的 `bin/python` 跑）。

## 1. 全机 venv 清点 + 用组件数对上报告

```bash
cd ~ && python3 - <<'EOF'
import os, subprocess, glob
cands=set()
for r in ['/Users/<user>/.hermes','/Users/<user>/.hindsight','/Users/<user>']:
    for pat in ('*/pyvenv.cfg','*/*/pyvenv.cfg','*/*/*/pyvenv.cfg','*/*/*/*/pyvenv.cfg','*/*/*/*/*/pyvenv.cfg'):
        for f in glob.glob(os.path.join(r,pat)):
            cands.add(os.path.dirname(f))
cands={c for c in cands if os.path.exists(os.path.join(c,'bin/python'))}
targets=['PyJWT','httpx2','httpcore2','urllib3','multidict','oauthlib','mcp','tornado']
code='''
import importlib.metadata as md, sys
n=len(list(md.distributions()))
out={}
for p in %r:
    try: out[p]=md.version(p)
    except Exception: out[p]=None
print(sys.version.split()[0], n, out)
''' % targets
for v in sorted(cands):
    r=subprocess.run([os.path.join(v,'bin/python'),'-c',code],capture_output=True,text=True,timeout=90)
    print(v, '->', (r.stdout.strip().split('\n')[-1] if r.stdout else r.stderr[-200:]))
EOF
```

判据：报告顶端 `across N component(s)` 的 N 等于哪个 venv 的 `n`，那个就是被扫环境。
注意：`~/.hermes/installs/<install>/environments/<env>/venv` 在 5 层深度，glob 层数不够会**静默漏掉**——这就是最容易把 install 环境误认成 checkout venv 的原因。

活动环境另查：`~/.hermes/installs/<install>/facts.json` → `packages.venv.environment`。

## 2. 依赖反查（这个包是谁拉进来的）

```bash
<V>/bin/python - <<'EOF'
import importlib.metadata as md, re, collections
rev=collections.defaultdict(list)
for d in md.distributions():
    name=d.metadata['Name']
    for r in (d.requires or []):
        m=re.match(r'^\s*([A-Za-z0-9._-]+)', r)
        if m: rev[m.group(1).lower().replace('_','-')].append(name)
for t in ['pyjwt','tornado','urllib3','multidict','oauthlib','mcp','httpx2','httpcore2']:
    print(t, sorted(set(rev.get(t,[]))))
EOF
```

## 3. 与上游对版本（决定「升级能不能修」）

```bash
cd ~/.hermes/hermes-agent
git fetch --quiet origin                      # 不 fetch 就没有可比基线
git rev-parse --short HEAD; git rev-list --count HEAD..origin/main   # 落后多少
./venv/bin/python - <<'EOF'
import re, tomllib, importlib.metadata as md
fix={'pyjwt':'2.15.0','httpx2':'2.12.0','httpcore2':'2.10.0','mcp':'2.2.0',
     'urllib3':'2.8.0','multidict':'6.9.1','oauthlib':'4.0.0','tornado':'6.5.9'}  # 换成报告里的 fixed in
lock=lambda p:{x['name'].lower():x['version'] for x in tomllib.load(open(p,'rb')).get('package',[])}
org=lock('/tmp/lock_origin.toml')              # git show origin/main:uv.lock > /tmp/lock_origin.toml
vk=lambda v:tuple(int(x) for x in re.split(r'[^0-9]+',v) if x)
for p,need in fix.items():
    try: inst=md.version(p)
    except Exception: inst='-'
    o=org.get(p,'-')
    print(f"{p:10s} inst={inst:8s} origin={o:8s} need>={need:8s} {'YES' if o!='-' and vk(o)>=vk(need) else 'NO'}")
EOF
```

同时看 pin 落在哪个 extra（同包可能在多个 extra 里）：

```bash
git show origin/main:pyproject.toml | grep -n -E '"(mcp|httpx2|httpcore2|urllib3|PyJWT|tornado|multidict|oauthlib)'
git show <bump-commit> -- pyproject.toml | head -60     # 确认它改的是哪个 extra
```

## 4. 组件数/条目数去重

```python
import re, collections
txt=open('<报告文件>').read()
rows=re.findall(r'^\s*(CRITICAL|HIGH|MODERATE|UNKNOWN)\s+(\S+?)(?:==([\d.]+))?\s+(\S+)$', txt, re.M)
ids={r[3] for r in rows}
print('条目', len(rows), '唯一 ID', len(ids), 'GHSA', sum(i.startswith('GHSA') for i in ids))
print(collections.Counter(r[1] for r in rows).most_common())
```
