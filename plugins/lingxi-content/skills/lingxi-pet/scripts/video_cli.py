#!/usr/bin/env python3
"""视频生成 Skill 的唯一命令行入口。每次执行只输出一个最终 JSON。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

# 缺 requests 等依赖时仍能运行预检并返回一个 JSON，避免模块加载阶段直接崩溃。
_CLIENT_IMPORT_ERROR = None
try:
    if __package__:
        from .media_resolver import MediaResolveError, resolve_media_inputs
        from .video_api import VideoAPIClient, VideoAPIError
    else:
        from media_resolver import MediaResolveError, resolve_media_inputs
        from video_api import VideoAPIClient, VideoAPIError
except ImportError as exc:
    _CLIENT_IMPORT_ERROR = exc


REQUIRED_FIELDS = ("brief", "prompt", "size", "duration", "ratio")
MEDIA_LIST_FIELDS = ("reference_images", "input_videos", "audios")
ALLOWED_FIELDS = {
    *REQUIRED_FIELDS,
    "first_frame",
    "last_frame",
    *MEDIA_LIST_FIELDS,
    "enable_web_search",
    "generate_audio",
    "mode",
}
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
TASK_ID = re.compile(r"^[0-9]+$")


class CLIError(ValueError):
    """可供模型纠正参数的命令行错误。"""

    def __init__(
        self,
        message: str,
        *,
        field: str = "",
        path: str = "",
        allowed_values: Sequence[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.field = field
        self.path = path
        self.allowed_values = list(allowed_values) if allowed_values is not None else None


class JSONArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CLIError(f"命令行参数错误：{message}")


def build_parser() -> argparse.ArgumentParser:
    parser = JSONArgumentParser(description="提交和查询异步视频生成任务")
    commands = parser.add_subparsers(dest="command", required=True)
    capabilities = commands.add_parser("capabilities", help="查询当前可用业务参数范围")
    capabilities.add_argument("--out", type=Path, help="保存 UTF-8 能力 JSON，供离线请求构建使用")

    submit = commands.add_parser("submit", help="校验请求、上传本地素材并提交任务")
    submit.add_argument("--request", required=True, help="视频请求 JSON 文件")

    query = commands.add_parser("query", help="查询一次任务状态，成功时自动下载结果")
    query.add_argument("--task-id", required=True, help="Server 返回的视频任务 ID")
    query.add_argument("--output-dir", help="结果下载目录；默认使用恢复目录")
    query.add_argument("--basename", help="下载文件基础名，例如 segment_1")
    query.add_argument("--redownload", action="store_true",
                       help="忽略已存在的同名文件强制重新下载（状态可疑时排查用）")

    commands.add_parser("recent", help="列出当前会话最近两天的视频任务")
    return parser


def command_capabilities(api: VideoAPIClient) -> dict[str, Any]:
    return api.capabilities()


def command_submit(request_file: str, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    request = _load_request(request_file, workspace)
    request["mode"] = "pet"
    _validate_fixed_request(request)
    capabilities = api.capabilities()
    _validate_capabilities(request, capabilities)
    resolved = resolve_media_inputs(request, workspace_dir=workspace, api=api)
    result = api.submit(resolved)
    return _select(result, ("task_id", "brief", "status", "created_at", "size"))


def command_query(
    task_id: str,
    *,
    output_dir: str | None,
    basename: str | None,
    redownload: bool = False,
    api: VideoAPIClient,
    workspace: Path,
) -> dict[str, Any]:
    task_id = task_id.strip()
    if not TASK_ID.fullmatch(task_id):
        raise CLIError("task_id 必须是 submit 或 recent 返回的数字任务 ID", field="task_id")
    result = api.get_task(task_id)
    if result.get("status") != "succeeded":
        return result
    target_dir = _resolve_output_dir(output_dir, workspace, task_id)
    base = _validate_basename(basename or "video")
    videos = result.get("videos")
    if not isinstance(videos, list):
        videos = []
    downloaded: list[dict[str, Any]] = []
    try:
        for index, item in enumerate(videos, start=1):
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            suffix = "" if len(videos) == 1 else f"_{index}"
            video_url = item.get("url")
            if isinstance(video_url, str) and video_url.strip():
                entry["local_path"] = str(
                    api.download(video_url.strip(), target_dir / f"{base}{suffix}.mp4", refresh=redownload)
                )
            last_frame_url = item.get("last_frame_url")
            if isinstance(last_frame_url, str) and last_frame_url.strip():
                entry["last_frame_path"] = str(
                    api.download(last_frame_url.strip(), target_dir / f"{base}{suffix}_last_frame.png", refresh=redownload)
                )
            downloaded.append(entry)
    except VideoAPIError as exc:
        output = dict(result)
        output["videos"] = downloaded + [item for item in videos[len(downloaded) :] if isinstance(item, dict)]
        output["download_status"] = "failed"
        output["download_error"] = str(exc)
        output["output_dir"] = str(target_dir)
        return output
    output = dict(result)
    output["videos"] = downloaded
    output["download_status"] = "succeeded"
    output["output_dir"] = str(target_dir)
    return output


def command_recent(api: VideoAPIClient) -> dict[str, Any]:
    return {"tasks": api.recent()}


def _load_request(raw_path: str, workspace: Path) -> dict[str, Any]:
    request_path = Path(raw_path).expanduser()
    if not request_path.is_absolute():
        request_path = workspace / request_path
    try:
        request_path = request_path.resolve(strict=True)
        request_path.relative_to(workspace)
    except FileNotFoundError as exc:
        raise CLIError("请求 JSON 文件不存在", field="request", path=str(request_path)) from exc
    except ValueError as exc:
        raise CLIError("请求 JSON 文件必须位于 WORKSPACE_DIR 内", field="request", path=str(request_path)) from exc
    if not request_path.is_file():
        raise CLIError("请求路径不是普通文件", field="request", path=str(request_path))
    try:
        value = json.loads(request_path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise CLIError("请求文件必须使用 UTF-8 编码", field="request", path=str(request_path)) from exc
    except json.JSONDecodeError as exc:
        raise CLIError(f"请求文件不是有效 JSON：第 {exc.lineno} 行第 {exc.colno} 列", field="request", path=str(request_path)) from exc
    except OSError as exc:
        raise CLIError(f"无法读取请求文件：{exc}", field="request", path=str(request_path)) from exc
    if not isinstance(value, dict):
        raise CLIError("请求 JSON 顶层必须是对象", field="request", path=str(request_path))
    return value


def _validate_fixed_request(request: dict[str, Any]) -> None:
    unknown = sorted(set(request) - ALLOWED_FIELDS)
    if unknown:
        raise CLIError(f"请求包含不支持的字段：{', '.join(unknown)}", field=unknown[0])
    for field in REQUIRED_FIELDS:
        if field not in request:
            raise CLIError(f"缺少必填字段 {field}", field=field)
    for field in ("brief", "prompt", "size", "ratio"):
        value = request.get(field)
        if not isinstance(value, str) or not value.strip():
            raise CLIError(f"{field} 必须是非空字符串", field=field)
        request[field] = value.strip()
    duration = request.get("duration")
    if isinstance(duration, bool):
        raise CLIError("duration 必须是整数或整数字符串", field="duration")
    try:
        if isinstance(duration, int):
            normalized_duration = duration
        elif isinstance(duration, str) and duration.strip():
            normalized_duration = int(duration.strip())
        else:
            raise ValueError
    except ValueError as exc:
        raise CLIError("duration 必须是整数或整数字符串", field="duration") from exc
    request["duration"] = str(normalized_duration)
    for field in ("enable_web_search", "generate_audio"):
        if field in request and type(request[field]) is not bool:
            raise CLIError(f"{field} 必须是布尔值 true 或 false", field=field)
    if "mode" in request:
        request["mode"] = str(request["mode"]).strip().lower()
    for field in MEDIA_LIST_FIELDS:
        if field in request and not isinstance(request[field], list):
            raise CLIError(f"{field} 必须是数组", field=field)
    for field in ("first_frame", "last_frame"):
        if field in request and request[field] is None:
            raise CLIError(f"{field} 已提供时必须是 path/url 对象", field=field)
    if request.get("reference_images") and (request.get("first_frame") is not None or request.get("last_frame") is not None):
        raise CLIError("reference_images 不能与 first_frame 或 last_frame 同时传入", field="reference_images")


def _validate_capabilities(request: Mapping[str, Any], capabilities: Mapping[str, Any]) -> None:
    _validate_choice(request["size"], capabilities.get("supported_sizes"), "size")
    _validate_choice(request["ratio"], capabilities.get("supported_ratios"), "ratio")
    duration = int(str(request["duration"]))
    minimum = _capability_int(capabilities, "min_duration")
    maximum = _capability_int(capabilities, "max_duration")
    if duration != -1 and (duration < minimum or duration > maximum):
        raise CLIError(
            f"duration 必须为 -1，或在 {minimum} 到 {maximum} 之间",
            field="duration",
        )
    limits = {
        "reference_images": "max_reference_images",
        "input_videos": "max_input_videos",
        "audios": "max_input_audios",
    }
    for field, capability in limits.items():
        count = len(request.get(field) or [])
        maximum_count = _capability_int(capabilities, capability)
        if count > maximum_count:
            raise CLIError(f"{field} 最多允许 {maximum_count} 个素材，当前为 {count} 个", field=field)


def _validate_choice(value: Any, raw_allowed: Any, field: str) -> None:
    if not isinstance(raw_allowed, list) or not all(isinstance(item, str) for item in raw_allowed):
        raise VideoAPIError(f"能力接口缺少有效字段 {field}")
    if value not in raw_allowed:
        raise CLIError(f"{field} 不受当前视频能力支持", field=field, allowed_values=raw_allowed)


def _capability_int(capabilities: Mapping[str, Any], field: str) -> int:
    value = capabilities.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise VideoAPIError(f"能力接口缺少有效字段 {field}")
    return value


def _workspace() -> Path:
    raw = os.environ.get("WORKSPACE_DIR", "").strip()
    if not raw:
        raise CLIError("缺少环境变量 WORKSPACE_DIR", field="WORKSPACE_DIR")
    path = Path(raw).expanduser().resolve()
    if not path.is_dir():
        raise CLIError("WORKSPACE_DIR 不是有效目录", field="WORKSPACE_DIR", path=str(path))
    return path


def _resolve_output_dir(raw: str | None, workspace: Path, task_id: str) -> Path:
    path = Path(raw).expanduser() if raw else workspace / "output" / "video-maker" / "recovered" / task_id
    if not path.is_absolute():
        path = workspace / path
    path = path.resolve()
    try:
        path.relative_to(workspace)
    except ValueError as exc:
        raise CLIError("output_dir 必须位于 WORKSPACE_DIR 内", field="output_dir", path=str(path)) from exc
    return path


def _validate_basename(value: str) -> str:
    value = value.strip()
    if not value or value in (".", "..") or not SAFE_NAME.fullmatch(value):
        raise CLIError("basename 只能包含字母、数字、点、下划线和短横线", field="basename")
    return value


def _select(value: Mapping[str, Any], fields: Sequence[str]) -> dict[str, Any]:
    return {field: value[field] for field in fields if field in value}


def _error_payload(exc: BaseException) -> dict[str, Any]:
    payload: dict[str, Any] = {"error": str(exc)}
    if isinstance(exc, CLIError):
        if exc.field:
            payload["field"] = exc.field
        if exc.path:
            payload["path"] = exc.path
        if exc.allowed_values is not None:
            payload["allowed_values"] = exc.allowed_values
    elif _CLIENT_IMPORT_ERROR is None and isinstance(exc, MediaResolveError):
        payload["field"] = exc.field
        if exc.path:
            payload["path"] = exc.path
    elif _CLIENT_IMPORT_ERROR is None and isinstance(exc, VideoAPIError):
        if exc.http_status is not None:
            payload["http_status"] = exc.http_status
        if exc.error_code is not None:
            payload["error_code"] = exc.error_code
        if exc.result:
            payload["result"] = exc.result
    return payload


def _dispatch_capabilities(_: argparse.Namespace, api: VideoAPIClient, __: Path) -> dict[str, Any]:
    return command_capabilities(api)


def _dispatch_submit(args: argparse.Namespace, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    return command_submit(args.request, api, workspace)


def _dispatch_query(args: argparse.Namespace, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    return command_query(
        args.task_id,
        output_dir=args.output_dir,
        basename=args.basename,
        redownload=args.redownload,
        api=api,
        workspace=workspace,
    )


def _dispatch_recent(_: argparse.Namespace, api: VideoAPIClient, __: Path) -> dict[str, Any]:
    return command_recent(api)


# 所有对外命令在一个映射中集中注册。
COMMANDS = {
    "capabilities": _dispatch_capabilities,
    "submit": _dispatch_submit,
    "query": _dispatch_query,
    "recent": _dispatch_recent,
}


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        if args.command == "submit":
            from check_deps import check
            report = check("video")
            if not report["ok"]:
                missing = [c.get("name") or c.get("requirement") or str(c) for c in report.get("checks", []) if not c.get("ok")]
                missing_str = ", ".join(missing) if missing else "未知缺失"
                err_msg = (
                    f"视频提交前依赖预检失败（当前解释器: {sys.executable}，缺失项: {missing_str}）；"
                    f"请使用托管解释器执行，或运行 bootstrap.py --profile video"
                )
                print(json.dumps({"error": err_msg,
                    "code": "dependency_preflight_failed", "preflight": report}, ensure_ascii=False))
                return 1
        if _CLIENT_IMPORT_ERROR is not None:
            print(json.dumps({"error": "视频接口依赖不可用，请运行 bootstrap.py --profile video 后使用返回的解释器",
                              "code": "video_client_unavailable"}, ensure_ascii=False))
            return 1
        workspace = _workspace()
        api = VideoAPIClient.from_environment()
        output = COMMANDS[args.command](args, api, workspace)
        if args.command == "capabilities" and args.out:
            from build_requests import atomic_json
            atomic_json(args.out, output)
        exit_code = 0
    except CLIError as exc:
        output = _error_payload(exc)
        exit_code = 1
    except Exception as exc:  # 防止异常栈污染模型输入，同时仍保持单 JSON 输出契约。
        if _CLIENT_IMPORT_ERROR is None and isinstance(exc, (MediaResolveError, VideoAPIError)):
            output = _error_payload(exc)
        else:
            output = {"error": f"视频命令执行失败：{exc}"}
        exit_code = 1
    print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
