#!/usr/bin/env bash
# 必须复用预检确定的解释器，避免命中缺少视频依赖的宿主 Python。
SCRIPT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
if [[ -z "${LINGXI_PET_PYTHON:-}" ]]; then
  echo "LINGXI_PET_PYTHON is required. Set it once to the python path returned by check_deps." >&2
  exit 2
fi
exec "$LINGXI_PET_PYTHON" "$SCRIPT_DIR/video_entry.py" "$@"
