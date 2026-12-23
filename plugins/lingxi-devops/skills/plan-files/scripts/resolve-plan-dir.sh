#!/usr/bin/env bash
# resolve-plan-dir.sh — 解析当前选中的 plan 目录，stdout 打印目录路径
# 用法：
#   resolve-plan-dir.sh            # 自动解析
#   resolve-plan-dir.sh <PLAN_ID>  # 显式指定
#
# 解析顺序：
#   1. 参数 PLAN_ID（必须存在；不存在则 exit 3）
#   2. .planning/.active_plan 指针
#   3. .planning/ 下唯一子目录
#   4. legacy：cwd 根存在 task_plan.md
# 歧义（多个 .planning 子目录且无指针）时 exit 2。
set -euo pipefail

ROOT="$(pwd)"
DIR="${1:-}"
PWF="$ROOT/.planning"

if [[ -n "$DIR" ]]; then
  if [[ ! -d "$PWF/$DIR" ]]; then
    echo "plan id not found: $DIR" >&2
    exit 3
  fi
  echo "$PWF/$DIR"
  exit 0
fi

if [[ -f "$PWF/.active_plan" ]]; then
  ACTIVE="$(cat "$PWF/.active_plan")"
  if [[ -d "$PWF/$ACTIVE" ]]; then
    echo "$PWF/$ACTIVE"
    exit 0
  fi
  echo "stale .active_plan: $ACTIVE" >&2
  exit 3
fi

SUBS="$(find "$PWF" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | grep -v '\.active_plan$' | sort)"
COUNT="$(echo "$SUBS" | grep -c '^' || true)"

if [[ "$COUNT" -eq 1 ]]; then
  echo "$SUBS"
  exit 0
fi

if [[ "$COUNT" -eq 0 && -f "$ROOT/task_plan.md" ]]; then
  echo "$ROOT"
  exit 0
fi

if [[ "$COUNT" -gt 1 ]]; then
  echo "ambiguous: $COUNT plans under .planning/, no .active_plan set. Specify PLAN_ID." >&2
  exit 2
fi

echo "no plan found. Run init.sh first." >&2
exit 4
