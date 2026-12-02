#!/usr/bin/env python3
"""Audit one provider's four-layer state: config default, .env/auth.json key presence,
actual DB traffic, and whether the credential has been revoked at the process level.

Never prints key plaintext — only a sha256 fingerprint prefix.

Usage:
    python3 provider_endpoint_audit.py --provider minimax-cn [--hours 6] [--home ~/.hermes]
    python3 provider_endpoint_audit.py --provider minimax --domain minimax.io
"""
from __future__ import annotations

import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys


def fp(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode()).hexdigest()[:12] if value else "-"


def load_yaml(path: str):
    try:
        import yaml
    except ImportError:
        return None
    try:
        with open(path) as fh:
            return yaml.safe_load(fh) or {}
    except Exception:
        return None


def read_env(path: str) -> dict:
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, errors="ignore") as fh:
        for line in fh:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, _, v = s.partition("=")
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", required=True, help="provider slug, e.g. minimax-cn")
    ap.add_argument("--domain", help="substring of the target base_url host, e.g. minimax.io")
    ap.add_argument("--hours", type=float, default=6.0)
    ap.add_argument("--home", default=os.path.expanduser("~/.hermes"))
    args = ap.parse_args()

    home = os.path.abspath(args.home)
    prov = args.provider
    # minimax-cn -> MINIMAX_CN_API_KEY ; minimax -> MINIMAX_API_KEY
    key_env = re.sub(r"(?<!^)(?=[A-Z])", "_", prov.replace("-", "_").upper()) + "_API_KEY"
    domain = args.domain or prov.replace("-cn", "").replace("-", ".")

    print(f"=== provider audit: {prov} (key var guess: {key_env}) | domain: {domain} ===\n")

    # ---- layer 1: config default -------------------------------------------
    print("[1] config default (top-level config.yaml)")
    cfg = load_yaml(os.path.join(home, "config.yaml")) or {}
    model = cfg.get("model") or {}
    print(f"    model.default  = {model.get('default')}")
    print(f"    model.provider = {model.get('provider')}")
    print(f"    model.base_url = {model.get('base_url')}")
    print(f"    model.api_mode = {model.get('api_mode')}")
    fb = cfg.get("fallback_providers") or []
    if fb:
        print("    fallback chain (silent substitution risk):")
        for f in fb:
            print(f"      - {f.get('provider')} / {f.get('model')}")

    # ---- layer 2: cron pins ------------------------------------------------
    print("\n[2] cron per-job pins (agent-mode jobs only)")
    jobs_path = os.path.join(home, "cron", "jobs.json")
    if os.path.isfile(jobs_path):
        try:
            data = json.load(open(jobs_path))
            jobs = data.get("jobs", data) if isinstance(data, dict) else data
            rows = list(jobs.values()) if isinstance(jobs, dict) else jobs
            agent = [j for j in rows if not j.get("script")]
            print(f"    agent-mode jobs: {len(agent)} | total jobs: {len(rows)}")
            for j in agent:
                pinned = bool(str(j.get("model") or "").strip())
                mark = "PINNED" if pinned else "follows default"
                print(f"      {j.get('id')} | {str(j.get('name'))[:34]:34s} | {mark}")
        except Exception as exc:
            print(f"    (read failed: {exc})")
    else:
        print("    (no cron/jobs.json)")

    # ---- layer 3: desktop sticky selection --------------------------------
    print("\n[3] desktop localStorage sticky selection")
    ldb = os.path.expanduser("~/Library/Application Support/Hermes/Local Storage/leveldb")
    found = False
    for f in sorted(glob.glob(os.path.join(ldb, "*"))):
        if not os.path.isfile(f):
            continue
        try:
            blob = open(f, "rb").read()
        except OSError:
            continue
        for m in re.finditer(rb"[\x20-\x7e]{6,}", blob):
            s = m.group().decode(errors="ignore")
            if "composer.model" in s or "composer.provider" in s or "model-source" in s:
                print(f"    {os.path.basename(f)} @{m.start()} {s[:70]}")
                found = True
    if not found:
        print("    (no composer.* keys found)")

    # ---- layer 4: credential presence on disk ------------------------------
    print("\n[4] credential presence on disk (fingerprints only)")
    env_files = [os.path.join(home, ".env")] + sorted(
        glob.glob(os.path.join(home, "profiles", "*", ".env"))
    )
    for ef in env_files:
        env = read_env(ef)
        rel = ef.replace(home, "~")
        if key_env in env:
            print(f"    {rel:44s} {key_env} PRESENT  {fp(env[key_env])}")
        else:
            print(f"    {rel:44s} {key_env} absent")
    for af in [os.path.join(home, "auth.json")] + sorted(
        glob.glob(os.path.join(home, "profiles", "*", "auth.json"))
    ):
        if not os.path.isfile(af):
            continue
        try:
            auth = json.load(open(af))
        except Exception:
            continue
        pool = (auth.get("credential_pool") or {}).get(prov)
        rel = af.replace(home, "~")
        if pool:
            entry = pool[0] if isinstance(pool, list) and pool else pool
            print(
                f"    {rel:44s} credential_pool[{prov}] PRESENT  "
                f"{entry.get('secret_fingerprint', '?')} base={entry.get('base_url')}"
            )
        else:
            print(f"    {rel:44s} credential_pool[{prov}] absent")

    # ---- DB traffic ---------------------------------------------------------
    print(f"\n[5] actual traffic (last {args.hours}h) — the only trustworthy evidence")
    cut = datetime.datetime.now().timestamp() - args.hours * 3600
    dbs = [("default", os.path.join(home, "state.db"))]
    dbs += [
        (os.path.basename(os.path.dirname(p)), p)
        for p in sorted(glob.glob(os.path.join(home, "profiles", "*", "state.db")))
    ]
    target_rows = []
    for label, db in dbs:
        if not os.path.isfile(db):
            continue
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = list(
                con.execute(
                    "SELECT source,model,billing_provider,billing_base_url,api_call_count,started_at "
                    "FROM sessions WHERE started_at>? ORDER BY started_at DESC",
                    (cut,),
                )
            )
            con.close()
        except Exception as exc:
            print(f"    {label}: read failed ({exc})")
            continue
        if not rows:
            continue
        print(f"  -- {label} --")
        for r in rows:
            ts = datetime.datetime.fromtimestamp(r[5]).strftime("%m-%d %H:%M:%S")
            host = (r[3] or "").split("/")[2] if r[3] and "://" in r[3] else (r[3] or "-")
            print(f"    {ts} {r[0]:8s} {r[1]:22s} {r[2]:20s} {host} calls={r[4]}")
            if domain and domain in (r[3] or ""):
                target_rows.append((label, ts, r[3]))
        con.close()

    print("\n[6] revocation verdict")
    if not target_rows:
        print(f"    OK: no traffic to *{domain}* in the last {args.hours}h")
        print("    (if the credential was expected to be revoked, this is the pass condition)")
        return 0
    latest = max(target_rows, key=lambda t: t[1])
    print(f"    TRAFFIC STILL PRESENT to *{domain}*:")
    for label, ts, url in target_rows:
        print(f"      {label} {ts} {url}")
    print(
        "    likely cause: a long-running process (launchd ai.hermes.gateway) still holds the\n"
        "    credential in memory. Deleting it from .env/auth.json does not revoke it."
    )
    print("    Fix: restart the gateway from a shell OUTSIDE the gateway process.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
