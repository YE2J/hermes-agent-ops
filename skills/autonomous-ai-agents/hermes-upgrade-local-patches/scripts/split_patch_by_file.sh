#!/usr/bin/env bash
# 从一个多文件工作区 patch 里按文件拆出单文件子 patch，并对每个子 patch 做
# 「干净落地」试跑。用于上游重构/搬迁了某个被补丁文件时的分件重放决策。
#
# 用法:
#   split_patch_by_file.sh <canonical.patch> [输出目录]
#
# 输出: <输出目录>/<路径替换后>.patch  每个只含一个文件的 patch
#       并在 stdout 打印每个文件的 REPLAYABLE / CONFLICT 判定
#
# 判据来源: `git apply --check` 成功 = 可重放 (REPLAYABLE)；
#            失败 = 需人工移植 (CONFLICT)，不要用 -3 硬合。
#
# ⚠️ 铁律（2026-11-12 实测踩坑后修正）：
#   **绝不能用 `git apply --include=<f> <patch>` 来「抽取」子 patch。**
#   git apply 的 --include 是**过滤器**，不是**导出器**：它会把匹配文件真的
#   **写进当前工作树**，同时 stdout 为空 → 产出的子 patch 文件是 0 字节，
#   而工作树已被污染。实测：一次拆分诊断误把 12 个文件写进了生产工作树。
#   正确做法 = 用 awk 按 diff 头切片（见下方），它只读文件、不碰工作树。
#   任何「探测 patch 能否落地」的动作都必须带 --check 或 --stat。
#
#   ⚠️ 另：必须 **bash 3.2 兼容**（macOS 自带 bash 3.2，无 bash 5）——
#   `mapfile`/`readarray` 是 bash 4+ 特性，用了直接 `command not found`
#   → rc=1、0 个子 patch。实测 2026-11-14：初版用 mapfile 在本机跑出 rc=1 且无产出。

set -uo pipefail

PATCH=${1:?用法: split_patch_by_file.sh <canonical.patch> [outdir]}
OUTDIR=${2:-$(dirname "$PATCH")/split_by_file}

[ -f "$PATCH" ] || { echo "找不到 patch: $PATCH" >&2; exit 1; }
mkdir -p "$OUTDIR"

# 抽出 patch 里涉及的每个文件路径（取 a/ 与 b/ 两侧的并集）
# ⚠️ 不用 mapfile（macOS 自带 bash 3.2 没有它，实测 2026-11-14 直接崩 rc=1）
FILES=()
while IFS= read -r _f; do
  FILES[${#FILES[@]}]="$_f"
done < <(
  grep -E '^(diff --git |\+\+\+ b/|--- a/)' "$PATCH" \
    | sed -E 's#^diff --git a/([^ ]+) b/.*#\1#; s#^\+\+\+ b/##; s#^--- a/##' \
    | grep -v '/dev/null' | sort -u
)

[ ${#FILES[@]} -gt 0 ] || { echo "patch 里没解析出文件路径" >&2; exit 1; }

echo "共 ${#FILES[@]} 个文件"
echo

# 安全阀：脚本运行前后工作树必须完全一致（防止任何意外的写操作）
REPO="$(git rev-parse --show-toplevel 2>/dev/null || echo "")"
BEFORE=""
if [ -n "$REPO" ]; then
  BEFORE="$(cd "$REPO" && git status --porcelain | shasum -a 256 | cut -d' ' -f1)"
fi

for f in "${FILES[@]}"; do
  sub="$OUTDIR/$(echo "$f" | tr '/' '_').patch"

  # ✅ 只读切片：按 diff 头保留属于该文件的那一段（不写工作树）
  awk -v want="b/$f" '
    /^diff --git / { keep = ($0 ~ (" " want "$")) }
    keep { print }
  ' "$PATCH" > "$sub"

  if [ ! -s "$sub" ]; then
    echo "EMPTY     $f  (patch 中无此文件内容)"
    continue
  fi

  # 试跑：能干净落地 = 可重放（--check 是只读的，不改工作树）
  if git apply --check "$sub" 2>/dev/null; then
    echo "REPLAYABLE  $f  -> $sub"
  else
    echo "CONFLICT    $f  -> $sub  (需人工移植，不要 -3 硬合)"
  fi
done

# 安全阀复核：工作树必须与运行前逐字节一致
if [ -n "$REPO" ] && [ -n "$BEFORE" ]; then
  AFTER="$(cd "$REPO" && git status --porcelain | shasum -a 256 | cut -d' ' -f1)"
  if [ "$BEFORE" != "$AFTER" ]; then
    echo
    echo "❌ FATAL 本脚本运行前后工作树不一致（before=$BEFORE after=$AFTER）"
    echo "   说明有写操作泄漏，请检查 git status 并回退。"
    exit 1
  fi
  echo
  echo "✅ 安全阀复核：工作树运行前后一致（未污染）"
fi

echo
echo "重放某个可落地的子 patch:  git apply -p1 <上面给出的 .patch 路径>"
echo "判据三态: PASS(特征串命中) / FAIL(补丁丢失) / NEEDS_PORT(上游重构, 人工移植)"
