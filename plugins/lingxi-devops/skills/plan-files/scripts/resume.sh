#!/usr/bin/env bash
# resume.sh — 输出 5-question 摘要，用于跨会话/崩溃恢复
# 用法：resume.sh [PLAN_ID]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PLAN_DIR="$("$SCRIPT_DIR/resolve-plan-dir.sh" "${1:-}")"
ID="$(basename "$PLAN_DIR")"

PLAN="$PLAN_DIR/task_plan.md"
FIND="$PLAN_DIR/findings.md"
PROG="$PLAN_DIR/progress.md"

echo "===== PLAN RESUME: $ID ($PLAN_DIR) ====="

echo
echo "## Goal"
awk '/^## Goal/{flag=1; next} flag && /^##/{exit} flag && NF{print}' "$PLAN"

echo
echo "## Next Step"
awk '/^## Next Step/{flag=1; next} flag && /^##/{exit} flag && NF{print}' "$PLAN"

echo
echo "## In-progress phase"
awk '
  /^### Phase/{phase=$0}
  /^Status: *in_progress/{ if (phase!="") {print phase; exit} }
' "$PLAN" || true

echo
echo "## Findings (tail)"
[[ -f "$FIND" ]] && tail -n 20 "$FIND" || echo "(none)"

echo
echo "## Progress (tail)"
[[ -f "$PROG" ]] && tail -n 20 "$PROG" || echo "(none)"
