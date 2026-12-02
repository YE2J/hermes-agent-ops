#!/usr/bin/env python3
"""predict_replay_sha.py -- 只读预测「某个 patch 重放到当前文件」后的 sha256。

场景：升级后勘察 / 重放前预判。**不写任何文件**（纯内存应用 unified diff），
因此可以在「只读勘察、禁止改文件」阶段使用。

先自检，再预测（自检不命中就不要信预测值）：

    # 1) 自检：对 patch 记录的 index <old>..<new> 前像 blob 重放，结果必须等于 <new> 的 sha256
    python3 predict_replay_sha.py --repo ~/.hermes/hermes-agent \
        --patch P.patch --path agent/moa_loop.py --self-check

    # 2) 预测：同一 patch 重放到当前 HEAD 的该文件
    python3 predict_replay_sha.py --repo ~/.hermes/hermes-agent \
        --patch P.patch --path agent/moa_loop.py --expect-sha 3cc188ce...

输出：当前文件 sha、重放后 sha、是否等于 --expect-sha、两个 hunk 的落点行号。
退出码：0 成功；1 失败（上下文定位不到 / 自检不匹配 / git 取 blob 失败）。

为什么值得跑：重放后的 sha 只有在真重放后才「看得见」，而这一步能让阶段一（只读）
就拿到确切的新基线，并把「sha 不等于旧基线」提前判定为漂移（正常）而不是损坏（异常）。
"""
import argparse
import hashlib
import re
import subprocess
import sys


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("git %s failed: %s" % (" ".join(args), r.stderr.decode()[:300]))
    return r.stdout.decode()


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def pick_section(patch_text, path):
    """从（可能多文件的）patch 里取出目标文件那一段；单文件 diff 直接整份返回。"""
    if not re.search(r"(?m)^diff --git ", patch_text):
        return patch_text
    name = path.split("/")[-1]
    for part in re.split(r"(?m)^diff --git ", patch_text)[1:]:
        if name in part.split("\n", 1)[0]:
            return "diff --git " + part
    raise RuntimeError("patch 里没有 %s 的段" % path)


def parse_hunks(section):
    hunks, cur = [], None
    for line in section.split("\n"):
        if line.startswith("@@"):
            m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
            if not m:
                continue
            cur = (int(m.group(1)), [])
            hunks.append(cur)
        elif cur is not None:
            if line.startswith(("--- ", "+++ ", "diff --git ", "index ")):
                cur = None
                continue
            if line == "":
                continue  # 尾部空行是 diff 产物；真正的空上下文行以单个空格开头
            if line[0] in " +-":
                cur[1].append(line)
    if not hunks:
        raise RuntimeError("没有解析到任何 hunk")
    return hunks


def apply_hunks(base_lines, hunks):
    """按 hunk 应用；先试记录位置，再向后模糊搜索上下文（等价于 patch 的 fuzz）。"""
    out, pos, landed = [], 0, []
    for old_start, body in hunks:
        old_seq = [l[1:] for l in body if l[0] in " -"]
        candidates = [old_start - 1] + list(range(0, max(0, len(base_lines) - len(old_seq) + 1)))
        found = None
        for c in candidates:
            if c < pos:
                continue
            if base_lines[c:c + len(old_seq)] == old_seq:
                found = c
                break
        if found is None:
            raise RuntimeError("hunk @-%d 的上下文在当前文件里找不到（上游改过这一段）" % old_start)
        out.extend(base_lines[pos:found])
        for l in body:
            if l[0] == " ":
                out.append(l[1:])
            elif l[0] == "+":
                out.append(l[1:])
        pos = found + len(old_seq)
        landed.append((old_start, found + 1))
    out.extend(base_lines[pos:])
    return out, landed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--patch", required=True)
    ap.add_argument("--path", required=True, help="仓库相对路径，如 agent/moa_loop.py")
    ap.add_argument("--base-rev", help="默认 HEAD:<path>")
    ap.add_argument("--expect-sha", help="期望的重放后 sha256（通常是旧基线）")
    ap.add_argument("--self-check", action="store_true",
                    help="对 patch 的 index <old>..<new> 前像 blob 重放，断言等于 <new>")
    a = ap.parse_args()

    section = pick_section(open(a.patch, encoding="utf-8").read(), a.path)
    hunks = parse_hunks(section)
    idx = re.search(r"(?m)^index ([0-9a-f]{7,64})\.\.([0-9a-f]{7,64})", section)

    if a.self_check:
        if not idx:
            print("SKIP 该 patch 没有 index 行，无法自检；请改用 --expect-sha 人工对照")
            return 1
        base = git(a.repo, "cat-file", "blob", idx.group(1))
        got, _ = apply_hunks(base.split("\n"), hunks)
        want = sha256(git(a.repo, "cat-file", "blob", idx.group(2)))
        real = sha256("\n".join(got))
        print("self-check: %s\n  前像 blob %s -> 重放 %s\n  目标 blob %s -> sha %s" %
              ("MATCH" if real == want else "MISMATCH", idx.group(1), real[:16], idx.group(2), want[:16]))
        return 0 if real == want else 1

    base_rev = a.base_rev or ("HEAD:" + a.path)
    base = git(a.repo, "show", base_rev)
    cur = sha256(base)
    got, landed = apply_hunks(base.split("\n"), hunks)
    after = sha256("\n".join(got))
    print("file %s (%s)" % (a.path, base_rev))
    print("  当前 sha256      %s" % cur)
    print("  重放后 sha256    %s" % after)
    print("  hunk 落点行号    %s" % ", ".join("@-%d->L%d" % x for x in landed))
    if idx:
        drift = "否（上游零漂移，重放后应精确等于旧基线）" if cur == sha256(git(a.repo, "cat-file", "blob", idx.group(1))) else "是（重放后 sha 必然变化，旧基线须更新）"
        print("  上游是否漂移    %s" % drift)
    if a.expect_sha:
        print("  等于期望值?     %s" % ("是" if after == a.expect_sha else "否 -> 新基线应取上面的重放后值"))
    print("注意：预测值来自内存应用器，与真实 patch(1) 的空白处理可能有差；重放后必须以真实 shasum 复核再写入脚本基线。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as exc:
        print("FAIL %s" % exc)
        sys.exit(1)
