#!/usr/bin/env bash
# init.sh — 初始化 plan 目录与 3 个模板文件
# 用法：
#   init.sh                              # legacy：在 cwd 根创建 .planning/active/
#   init.sh "Task Name"                  # 创建 .planning/YYYY-MM-DD-slug/，stdout 打印 PLAN_ID
#   init.sh "Task Name" --gated          # 同上 + .mode=gate（完成门）
#   init.sh "Task Name" --autonomous     # 同上 + .mode=auto
#   init.sh "Task Name" --root /path     # 在指定项目根初始化（cwd 不变）
set -euo pipefail

ROOT="$(pwd)"
TASK=""
MODE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gated) MODE="gate"; shift ;;
    --autonomous) MODE="auto"; shift ;;
    --root) ROOT="$2"; shift 2 ;;
    -*) echo "unknown flag: $1" >&2; exit 2 ;;
    *) TASK="$1"; shift ;;
  esac
done

SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PWF_DIR="$ROOT/.planning"

if [[ -n "$TASK" ]]; then
  DATE="$(date +%Y-%m-%d)"
  SLUG="$(echo "$TASK" | tr 'A-Z' 'a-z' | LC_ALL=C sed 's/[^a-z0-9]/-/g' | sed 's/^-//;s/-$//;s/--*/-/g')"
  [[ -z "$SLUG" ]] && SLUG="task"
  ID="${DATE}-${SLUG}"
  N=0
  while [[ -d "$PWF_DIR/$ID" ]]; do
    N=$((N+1))
    ID="${DATE}-${SLUG}-${N}"
  done
  PLAN_DIR="$PWF_DIR/$ID"
else
  PLAN_DIR="$PWF_DIR/active"
fi

mkdir -p "$PLAN_DIR"

TITLE="${TASK:-Untitled Task}"
for f in task_plan.md findings.md progress.md; do
  if [[ ! -f "$PLAN_DIR/$f" ]]; then
    sed "s|<TITLE>|$TITLE|g" "$SKILL_DIR/assets/$f" > "$PLAN_DIR/$f"
  fi
done

if [[ -n "$MODE" ]]; then
  echo "$MODE" > "$PLAN_DIR/.mode"
fi

echo "$ID"
