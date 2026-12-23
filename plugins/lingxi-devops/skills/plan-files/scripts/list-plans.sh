#!/usr/bin/env bash
# list-plans.sh — 列出 .planning/ 下所有 plan 及完成度
set -euo pipefail

ROOT="$(pwd)"
DIR="$ROOT/.planning"

if [[ ! -d "$DIR" ]]; then
  echo "(no plans: $DIR not found)"
  exit 0
fi

ACTIVE=""
[[ -f "$DIR/.active_plan" ]] && ACTIVE="$(cat "$DIR/.active_plan")"

FOUND=0
for D in "$DIR"/*/; do
  [[ -f "$D/task_plan.md" ]] || continue
  FOUND=1
  ID="$(basename "$D")"
  TOTAL=$(grep -cE '^### Phase' "$D/task_plan.md" || true)
  DONE=$(grep -cE '^Status: *complete' "$D/task_plan.md" || true)
  MODE=""
  [[ -f "$D/.mode" ]] && MODE="$(cat "$D/.mode")"
  MARK=""
  [[ "$ID" == "$ACTIVE" ]] && MARK=" [active]"
  MODETXT=""
  [[ -n "$MODE" ]] && MODETXT=" mode=$MODE"
  echo "$ID$MARK  ($DONE/$TOTAL phases$MODETXT)"
done

if [[ "$FOUND" -eq 0 ]]; then
  echo "(no plans under $DIR)"
fi
