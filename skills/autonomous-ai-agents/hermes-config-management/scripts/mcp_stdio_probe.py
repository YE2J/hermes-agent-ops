#!/usr/bin/env python3
"""Bare-hands MCP stdio handshake probe — run BEFORE registering a server in Hermes.

Turns "can this be used?" into numbers (serverInfo, tool count, startup time) and
flushes out PATH / native-ABI problems that a config-only registration hides as
"cannot connect".

Usage:
  python3 mcp_stdio_probe.py [options] -- <command> [args...]

Examples:
  # a globally installed CLI (absolute path always)
  python3 mcp_stdio_probe.py -- /Users/me/.npm-global/bin/foo mcp
  # Hermes' managed node, to check native-addon ABI compatibility
  python3 mcp_stdio_probe.py -- ~/.hermes/tools/node-26.7.0-*/bin/node /path/to/bin.mjs mcp
  # reproduce the "bin not on PATH" failure mode deliberately
  python3 mcp_stdio_probe.py --path /usr/bin:/bin -- npx -y pkg@1.2.3 mcp

Exit 0 = initialize + tools/list both answered.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time


def main() -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--wait", type=float, default=20.0, help="seconds to wait for tools/list (default 20)")
    ap.add_argument("--path", default=None,
                    help="PATH for the child; omit to inherit, pass a minimal one to test PATH dependence")
    ap.add_argument("--names", action="store_true", help="print all tool names as JSON")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="-- <command> [args...]")
    args = ap.parse_args()

    cmd = args.cmd[1:] if args.cmd and args.cmd[0] == "--" else args.cmd
    if not cmd:
        ap.error("no command given; use: ... -- <command> [args...]")

    env = dict(os.environ)
    if args.path is not None:
        env["PATH"] = args.path

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    out: list[str] = []
    err: list[str] = []
    threading.Thread(target=lambda: [out.append(line) for line in proc.stdout], daemon=True).start()
    threading.Thread(target=lambda: [err.append(line) for line in proc.stderr], daemon=True).start()

    def send(msg: dict) -> None:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    started = time.time()
    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "hermes-mcp-probe", "version": "1"}}})
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    except Exception as exc:  # child died immediately (missing bin, bad args)
        print(f"write failed: {exc}")

    info = None
    tools = None
    while time.time() - started < args.wait:
        for line in list(out):
            try:
                msg = json.loads(line)
            except Exception:
                continue
            if msg.get("id") == 1 and info is None:
                info = msg.get("result", {}).get("serverInfo")
            if msg.get("id") == 2 and tools is None:
                tools = msg.get("result", {}).get("tools") or []
        if tools is not None:
            break
        time.sleep(0.2)
    proc.kill()

    tail = "".join(err)[-600:]
    if tools is None:
        print(f"FAIL: no tools/list within {args.wait:.0f}s — server did not answer")
        print("child stderr:", tail.strip() or "(empty)")
        return 1

    elapsed = time.time() - started
    print(f"serverInfo: {info} | initialize+tools/list: {elapsed:.2f}s")
    print(f"tools: {len(tools)} | description chars: {sum(len(t.get('description') or '') for t in tools)}")
    if args.names:
        print(json.dumps([t.get("name") for t in tools], ensure_ascii=False))
    else:
        print("first:", ", ".join(t.get("name", "?") for t in tools[:8]))
    if tail.strip():
        print("child stderr (tail):", tail.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
