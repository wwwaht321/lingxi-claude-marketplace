#!/usr/bin/env bash
# check-complete.sh — 检查 task_plan.md 所有 phase 是否完成
# 用法：
#   check-complete.sh [PLAN_ID]
# 退出码：
#   0 = ALL PHASES COMPLETE
#   1 = INCOMPLETE（N remaining）
#   2/3/4 = 解析失败
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLAN_DIR="$("$SCRIPT_DIR/resolve-plan-dir.sh" "${1:-}")"
PLAN="$PLAN_DIR/task_plan.md"

if [[ ! -f "$PLAN" ]]; then
  echo "task_plan.md not found at $PLAN" >&2
  exit 3
fi

TOTAL=$(grep -cE '^### Phase' "$PLAN" || true)
DONE=$(grep -cE '^Status: *complete' "$PLAN" || true)
INPROG=$(grep -cE '^Status: *in_progress' "$PLAN" || true)
PENDING=$(grep -cE '^Status: *pending' "$PLAN" || true)

echo "plan: $PLAN_DIR"
echo "phases: total=$TOTAL complete=$DONE in_progress=$INPROG pending=$PENDING"

if [[ "$TOTAL" -gt 0 && "$DONE" -eq "$TOTAL" ]]; then
  echo "ALL PHASES COMPLETE"
  exit 0
else
  echo "INCOMPLETE ($((TOTAL - DONE)) remaining)"
  exit 1
fi
