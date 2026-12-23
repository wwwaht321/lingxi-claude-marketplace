#!/usr/bin/env bash
set -euo pipefail
export PYTHONIOENCODING=utf-8

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# Do not trust command discovery alone: Windows aliases / broken DLLs can exit 127.
# This probe uses only the standard library and never installs anything.
json_string() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  value="${value//$'\n'/\\n}"
  value="${value//$'\r'/\\r}"
  value="${value//$'\t'/\\t}"
  value="${value//$'\b'/\\b}"
  value="${value//$'\f'/\\f}"
  printf '"%s"' "$value"
}

attempts=""
found=0
selected=()
selected_path="$PATH"
selected_library=""
probe_python() {
  local executable="$1" output status resolved directory library="" candidate_path="$PATH"
  shift
  resolved="$(command -v -- "$executable" 2>/dev/null || true)"
  if [[ -z "$resolved" ]]; then
    status=127
    output="not-found"
  else
    found=1
    # Probe and execute with the SAME process-local DLL search path.
    # Existing portable runtimes only: no installation or global PATH writes.
    case "$(uname -s)" in
      MINGW*|MSYS*|CYGWIN*)
        if [[ -f "$resolved" ]]; then
          directory="$(cd -- "$(dirname -- "$resolved")" && pwd -P)"
          if [[ -d "$directory/Library/bin" ]]; then
            library="$directory/Library/bin"
            candidate_path="$library:$directory/Scripts:$directory:$PATH"
          fi
        fi ;;
    esac
    if output="$(PATH="$candidate_path" "$resolved" "$@" -B -c 'import sys; print("pdf-builder-python-ok" if sys.version_info >= (3, 10) else "python-too-old"); sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>&1)"; then
      status=0
    else
      status=$?
    fi
    output="${output//$'\r'/}"
    if [[ "$status" == 0 && "$output" == "pdf-builder-python-ok" ]]; then
      selected=("$resolved" "$@")
      selected_path="$candidate_path"
      selected_library="$library"
      return 0
    fi
  fi
  [[ -z "$attempts" ]] || attempts+=","
  attempts+="{\"executable\":$(json_string "$executable"),\"exitCode\":$status,\"reason\":$(json_string "${output:-interpreter-did-not-start}")}"
  return 1
}

if [[ "${PDF_BUILDER_PYTHON+x}" == x ]]; then
  # An explicit interpreter is authoritative, including an invalid or empty value.
  probe_python "$PDF_BUILDER_PYTHON" || true
else
  for candidate in python python3 py; do
    if [[ "$candidate" == py ]]; then
      if probe_python "$candidate" -3; then break; fi
    else
      if probe_python "$candidate"; then break; fi
    fi
  done
fi

if [[ ${#selected[@]} -eq 0 ]]; then
  code=PYTHON_INTERPRETER_MISSING
  [[ "$found" == 0 ]] || code=PYTHON_INTERPRETER_UNAVAILABLE
  printf '{"ok":false,"command":%s,"errorType":"EnvironmentError","errorCode":"%s","error":"No working Python 3.10+ interpreter; configure PDF_BUILDER_PYTHON with an executable path. See attempts; do not retry browser installation.","attempts":[%s]}\n' \
    "$(json_string "${PDF_SKILL_COMMAND:-${1:-}}")" "$code" "$attempts"
  exit 1
fi

export PATH="$selected_path"
export PDF_SKILL_PYTHON_LAUNCHER="$SCRIPT_DIR/pdf_python.sh"
export PDF_SKILL_PYTHON_LIBRARY_BIN="$selected_library"
exec "${selected[@]}" -B "$@"
