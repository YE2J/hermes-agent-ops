#!/usr/bin/env bash
# 安装 hermes-review-fleet 的 skills 到目标技能库。
#
#   ./scripts/install.sh                 # 默认 ~/.hermes/skills
#   ./scripts/install.sh /path/to/skills # 自定义目标
#   ./scripts/install.sh /path/to/skills --force   # 覆盖已存在的目录
#
# 幂等：已存在的目录默认跳过（加 --force 覆盖）。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${1:-$HOME/.hermes/skills}"
FORCE=0
if [ "${2:-}" = "--force" ]; then FORCE=1; fi

if [ ! -d "$TARGET" ]; then
  echo "目标目录不存在：$TARGET"
  echo "请先创建，或指定其他目录：./scripts/install.sh <target-dir>"
  exit 1
fi

installed=0
skipped=0
# skill 目录形如 skills/<category>/<skill-name>/
for skill_dir in "$REPO_ROOT"/skills/*/*/; do
  [ -f "$skill_dir/SKILL.md" ] || continue
  rel="${skill_dir#"$REPO_ROOT"/skills/}"      # e.g. autonomous-ai-agents/kanban-parallel-review/
  rel="${rel%/}"
  dest="$TARGET/$rel"
  if [ -e "$dest" ] && [ "$FORCE" -eq 0 ]; then
    echo "  跳过（已存在）：$rel"
    skipped=$((skipped+1))
    continue
  fi
  mkdir -p "$(dirname "$dest")"
  rm -rf "$dest"
  cp -R "$skill_dir" "$dest"
  echo "  安装：$rel"
  installed=$((installed+1))
done

echo
echo "完成：安装 $installed 个，跳过 $skipped 个 → $TARGET"
echo "提示：Hermes 会在新会话加载技能目录；如未生效请确认目标路径在 skills 搜索范围内。"
