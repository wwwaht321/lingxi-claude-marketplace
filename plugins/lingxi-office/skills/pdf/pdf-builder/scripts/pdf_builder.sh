#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
export PDF_SKILL_COMMAND="${1:-}"
exec bash "$SCRIPT_DIR/pdf_python.sh" "$SCRIPT_DIR/pdf_builder.py" "$@"
