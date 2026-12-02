#!/usr/bin/env python3
"""裸手 HTTP MCP 探针：initialize -> tools/list -> (可选) tools/call。

用法:
  python3 mcp_http_probe.py https://host/mcp
  python3 mcp_http_probe.py https://host/mcp --call search_docs --args '{"query":"pricing"}'

要点:
- 只依赖标准库；默认不读、不打印任何凭据。
- 鉴权用 --header-env 'x-api-key=MY_ENV_VAR'（比 --header 明文贴 key 安全）。
- 同时兼容 JSON 与 SSE 两种响应；stateless 服务不回 Mcp-Session-Id 属正常。
- 退出码 0 = 握手 + 工具发现成功；带 --call 时还要看到返回正文才算真通过。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def parse_body(raw: bytes, content_type: str):
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None
    if "text/event-stream" in (content_type or "") or text.startswith("event:"):
        payloads = []
        for line in text.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if not chunk:
                    continue
                try:
                    payloads.append(json.loads(chunk))
                except json.JSONDecodeError:
                    continue
        return payloads[-1] if payloads else None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def post(url, payload, headers, session_id=None, timeout=40.0):
    h = dict(headers)
    h["Content-Type"] = "application/json"
    h["Accept"] = "application/json, text/event-stream"
    if session_id:
        h["Mcp-Session-Id"] = session_id
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers=h, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        return resp.headers.get("Mcp-Session-Id"), ctype, parse_body(resp.read(), ctype)


def main():
    ap = argparse.ArgumentParser(description="Probe an HTTP MCP endpoint (initialize/tools-list/call).")
    ap.add_argument("url")
    ap.add_argument("--call", help="tool name to invoke after discovery")
    ap.add_argument("--args", default="{}", help="JSON object for tools/call (default {})")
    ap.add_argument("--header", action="append", default=[], help="'Name: value' (avoid pasting secrets)")
    ap.add_argument("--header-env", action="append", default=[], metavar="Name=ENVVAR",
                    help="header whose value comes from an env var")
    ap.add_argument("--timeout", type=float, default=40.0)
    a = ap.parse_args()

    headers = {}
    for spec in a.header:
        name, _, value = spec.partition(":")
        headers[name.strip()] = value.strip()
    for spec in a.header_env:
        name, _, env = spec.partition("=")
        value = os.environ.get(env.strip())
        if not value:
            sys.exit(f"env var {env.strip()} is empty — refusing to send an empty credential")
        headers[name.strip()] = value

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "hermes-mcp-probe", "version": "1.0"},
        },
    }
    try:
        session_id, _, init = post(a.url, init_payload, headers, timeout=a.timeout)
    except urllib.error.HTTPError as e:
        sys.exit(f"initialize HTTP {e.code}: {e.read()[:300]!r}")
    except Exception as e:  # noqa: BLE001 - probe wants the raw reason
        sys.exit(f"initialize failed: {e!r}")
    if not init or "result" not in init:
        sys.exit(f"initialize: no result — {json.dumps(init)[:400] if init else 'empty/unknown body'}")

    info = init["result"].get("serverInfo") or {}
    print(f"server : {info.get('name')} v{info.get('version')}")
    print(f"proto  : {init['result'].get('protocolVersion')}")
    print(f"session: {session_id or '(stateless)'}")

    try:
        post(a.url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, headers, session_id, a.timeout)
    except Exception:  # noqa: BLE001 - a stateless server may reject the notification; harmless
        pass

    try:
        _, _, listed = post(a.url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, headers, session_id, a.timeout)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"tools/list failed: {e!r}")
    tools = ((listed or {}).get("result") or {}).get("tools") or []
    print(f"tools  : {len(tools)}")
    for tool in tools:
        desc = (tool.get("description") or "").replace("\n", " ")[:80]
        print(f"  - {tool.get('name')}: {desc}")

    if not a.call:
        return
    try:
        call_args = json.loads(a.args)
    except json.JSONDecodeError as e:
        sys.exit(f"--args is not valid JSON: {e}")

    payload = {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
               "params": {"name": a.call, "arguments": call_args}}
    try:
        _, _, result = post(a.url, payload, headers, session_id, a.timeout)
    except Exception as e:  # noqa: BLE001
        sys.exit(f"tools/call failed: {e!r}")
    if not result or "result" not in result:
        sys.exit(f"tools/call: no result — {json.dumps(result)[:600] if result else 'empty body'}")

    blocks = result["result"].get("content") or []
    texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
    print(f"call   : {len(texts)} text block(s), {sum(len(t) for t in texts)} chars")
    print(texts[0][:1200] if texts else json.dumps(result)[:1200])


if __name__ == "__main__":
    main()
