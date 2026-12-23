#!/usr/bin/env bash
# 视频生成异步任务统一入口。
#
# 用法:
#   video.sh capabilities
#   video.sh estimate --request <request.json> [--request <request.json> ...]
#   video.sh submit --request <request.json>
#   video.sh query --task-id <task_id> [--output-dir <dir>] [--basename <name>]
SCRIPT_DIR="$(dirname "$0")"
# stderr（traceback、阶段日志）与 stdout（单份结果 JSON）分离，保证 stdout 可被直接解析。
python "$SCRIPT_DIR/video_cli.py" "$@"
