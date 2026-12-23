#!/usr/bin/env python3
"""视频生成 Skill 的唯一命令行入口。每次执行只输出一个最终 JSON。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    from .media_resolver import MediaResolveError, resolve_media_inputs
    from .video_api import VideoAPIClient, VideoAPIError, _stage_log
except ImportError:  # 兼容 video.sh 直接执行本文件。
    from media_resolver import MediaResolveError, resolve_media_inputs
    from video_api import VideoAPIClient, VideoAPIError, _stage_log


REQUIRED_FIELDS = ("brief", "prompt", "duration", "ratio")
MEDIA_LIST_FIELDS = ("reference_images", "input_videos", "audios")
ALLOWED_FIELDS = {
    *REQUIRED_FIELDS,
    "size",
    "first_frame",
    "last_frame",
    *MEDIA_LIST_FIELDS,
    "enable_web_search",
    "generate_audio",
    "mode",
    "adapt",
}
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
TASK_ID = re.compile(r"^[0-9]+$")
_QUERY_POLL_INTERVAL_SECONDS = 30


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
    capabilities_cmd = commands.add_parser("capabilities", help="查询当前可用业务参数范围")
    capabilities_cmd.add_argument("--mode", help="生成档位 mini/fast/pro；查询该档位对应模型的能力边界")

    submit = commands.add_parser("submit", help="校验请求、上传本地素材并提交任务")
    submit.add_argument("--request", required=True, help="视频请求 JSON 文件")

    query = commands.add_parser("query", help="轮询等待任务完成或失败，成功时自动下载结果")
    query.add_argument("--task-id", required=True, help="Server 返回的视频任务 ID")
    query.add_argument("--output-dir", help="结果下载目录；默认使用恢复目录")
    query.add_argument("--basename", help="下载文件基础名，例如 segment_1")

    estimate = commands.add_parser("estimate", help="提交前统一预估本次全部视频任务要扣的智点")
    estimate.add_argument(
        "--request",
        action="append",
        required=True,
        dest="requests",
        help="视频请求 JSON 文件；多段视频重复传入，一次汇总全部费用",
    )
    estimate.add_argument(
        "--input-video-seconds",
        type=float,
        help="仅配合单个 --request 使用；输入视频为 URL 等无法本地读取时长的素材时，传入其总时长（秒）",
    )

    return parser


def command_capabilities(api: VideoAPIClient, mode: str = "") -> dict[str, Any]:
    return api.capabilities(mode)


def command_submit(request_file: str, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    request = _load_request(_resolve_request_path(request_file, workspace))
    _validate_fixed_request(request)
    _apply_submit_defaults(request)
    capabilities = api.capabilities(str(request.get("mode", "")))
    _apply_default_size(request, capabilities)
    _validate_capabilities(request, capabilities)
    resolved = resolve_media_inputs(request, workspace_dir=workspace, api=api)
    result = api.submit(resolved)
    return _select(result, ("task_id", "brief", "status", "created_at", "size"))


def _apply_submit_defaults(request: dict[str, Any]) -> None:
    """仅 submit 使用的自动字段：pro 档位视频生视频固定携带 adapt 并按 16:9 提交；预估不涉及这些字段。"""
    if request.get("mode") == "pro" and request.get("input_videos"):
        request["adapt"] = True
        request["ratio"] = "16:9"


def command_estimate(
    request_files: Sequence[str],
    *,
    input_video_seconds: float | None,
    api: VideoAPIClient,
    workspace: Path,
) -> dict[str, Any]:
    """提交前统一预估：校验每个请求（不上传素材），交由 Server 按定价配置计算智点并汇总。"""
    if input_video_seconds is not None and len(request_files) != 1:
        raise CLIError("--input-video-seconds 只能配合单个 --request 使用", field="input_video_seconds")
    if input_video_seconds is not None and input_video_seconds <= 0:
        raise CLIError("--input-video-seconds 必须是正数", field="input_video_seconds")
    capabilities_cache: dict[str, dict[str, Any]] = {}
    videos: list[dict[str, Any]] = []
    requests: list[tuple[dict[str, Any], str]] = []
    for raw_path in request_files:
        request_path = _resolve_request_path(raw_path, workspace)
        request = _load_request(request_path)
        _validate_fixed_request(request)
        mode_key = str(request.get("mode", ""))
        capabilities = capabilities_cache.get(mode_key)
        if capabilities is None:
            capabilities = api.capabilities(mode_key)
            capabilities_cache[mode_key] = capabilities
        _apply_default_size(request, capabilities)
        _validate_capabilities(request, capabilities)
        try:
            duration = float(str(request.get("duration", "")).strip())
        except ValueError as exc:
            raise CLIError("duration 必须是整数或整数字符串", field="duration") from exc
        videos.append(
            {
                "mode": request.get("mode", ""),
                "size": request.get("size", ""),
                "duration": duration,
                "has_input_video": bool(request.get("input_videos")),
                "input_video_seconds": _input_video_seconds(request, workspace=workspace, override=input_video_seconds),
            }
        )
        try:
            display_path = str(request_path.relative_to(workspace))
        except ValueError:
            display_path = str(request_path)
        requests.append((request, display_path))
    data = api.estimate_credits(videos)
    results = data.get("videos")
    if not isinstance(results, list) or len(results) != len(videos):
        raise VideoAPIError("费用预估接口返回格式错误")
    segments: list[dict[str, Any]] = []
    for (request, display_path), result in zip(requests, results):
        if not isinstance(result, dict) or not isinstance(result.get("credits"), int):
            raise VideoAPIError("费用预估接口返回格式错误")
        segments.append(
            {
                "request": display_path,
                "brief": request["brief"],
                **{key: result[key] for key in ("mode", "size", "output_seconds", "has_input_video", "input_video_seconds", "credits")},
            }
        )
    total_credits = data.get("total_credits")
    if not isinstance(total_credits, int):
        raise VideoAPIError("费用预估接口返回格式错误")
    return {
        "segments": segments,
        "total": {"segment_count": len(segments), "credits": total_credits},
        "summary": f"预计消耗约 {total_credits} 智点",
        "note": "预估值为生成视频估算的智点，以实际扣费为主。",
    }

def _input_video_seconds(request: Mapping[str, Any], *, workspace: Path, override: float | None) -> float | None:
    """输入视频总时长（秒）：只使用 --input-video-seconds 传入值；CLI 不在本地探测视频时长，未知返回 None。"""
    if not request.get("input_videos") or override is None:
        return None
    return override

def command_query(
    task_id: str,
    *,
    output_dir: str | None,
    basename: str | None,
    api: VideoAPIClient,
    workspace: Path,
) -> dict[str, Any]:
    task_id = task_id.strip()
    if not TASK_ID.fullmatch(task_id):
        raise CLIError("task_id 必须是 submit 返回的数字任务 ID", field="task_id")
    result = _wait_for_task(task_id, api)
    return _download_task_result(
        result,
        output_dir=output_dir,
        basename=basename,
        default_output_dir=workspace / "output" / "video-maker" / "recovered" / task_id,
        api=api,
        workspace=workspace,
    )


def _download_task_result(
    result: Mapping[str, Any],
    *,
    output_dir: str | None,
    basename: str | None,
    default_output_dir: Path,
    api: VideoAPIClient,
    workspace: Path,
) -> dict[str, Any]:
    if result.get("status") != "succeeded":
        return dict(result)
    _ready = result.get("videos")
    _count = len(_ready) if isinstance(_ready, list) else 0
    _stage_log(f"task succeeded, {_count} url(s) ready for download")
    target_dir = _resolve_output_dir(output_dir, workspace, default_output_dir)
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
                entry["local_path"] = str(api.download(video_url.strip(), target_dir / f"{base}{suffix}.mp4"))
            last_frame_url = item.get("last_frame_url")
            if isinstance(last_frame_url, str) and last_frame_url.strip():
                entry["last_frame_path"] = str(
                    api.download(last_frame_url.strip(), target_dir / f"{base}{suffix}_last_frame.png")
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


def _wait_for_task(task_id: str, api: VideoAPIClient) -> dict[str, Any]:
    """每 30 秒查询一次，直到服务端任务进入成功或失败终态。"""
    while True:
        result = api.get_task(task_id)
        status = result.get("status")
        if status in {"succeeded", "failed"}:
            return result
        _stage_log(f"task status={status or 'unknown'}, wait {_QUERY_POLL_INTERVAL_SECONDS}s before next query")
        time.sleep(_QUERY_POLL_INTERVAL_SECONDS)


def _resolve_request_path(raw_path: str, workspace: Path) -> Path:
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
    return request_path


def _load_request(request_path: Path) -> dict[str, Any]:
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
    # size 允许缺省或留空：用户未说明具体清晰度时，提交阶段默认传递支持的最低画质。
    size = request.get("size")
    if size is None:
        request["size"] = ""
    elif isinstance(size, str):
        request["size"] = size.strip()
    else:
        raise CLIError("size 必须是非空字符串", field="size")
    for field in ("brief", "prompt", "ratio"):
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
    for field in ("enable_web_search", "generate_audio", "adapt"):
        if field in request and type(request[field]) is not bool:
            raise CLIError(f"{field} 必须是布尔值 true 或 false", field=field)
    if "mode" in request:
        mode = request["mode"]
        if not isinstance(mode, str) or mode.strip().lower() not in {"mini", "pro", "fast"}:
            raise CLIError("mode 必须是 mini、pro 或 fast", field="mode", allowed_values=["mini", "pro", "fast"])
        request["mode"] = mode.strip().lower()
    if "adapt" in request:
        raise CLIError("adapt 由 CLI 在 pro 视频生视频提交时自动添加，请求中不要传该字段", field="adapt")
    for field in MEDIA_LIST_FIELDS:
        if field in request and not isinstance(request[field], list):
            raise CLIError(f"{field} 必须是数组", field=field)
    for field in ("first_frame", "last_frame"):
        if field in request and request[field] is None:
            raise CLIError(f"{field} 已提供时必须是 path/url 对象", field=field)
    if request.get("reference_images") and (request.get("first_frame") is not None or request.get("last_frame") is not None):
        raise CLIError("reference_images 不能与 first_frame 或 last_frame 同时传入", field="reference_images")


_RESOLUTION_RANK = {"480p": 480, "720p": 720, "1080p": 1080}

def _resolution_rank(size: str) -> int:
    """画质排序键：480p < 720p < 1080p < 2K < 4K；未知取值按可解析数字估计。"""
    normalized = size.strip().lower()
    if normalized in _RESOLUTION_RANK:
        return _RESOLUTION_RANK[normalized]
    if normalized.endswith("k") and normalized[:-1].isdigit():
        return int(normalized[:-1]) * 1000
    digits = re.sub(r"\D", "", normalized)
    return int(digits) if digits else 0

def _apply_default_size(request: dict[str, Any], capabilities: Mapping[str, Any]) -> None:
    """用户未说明具体清晰度时，默认传递当前能力支持的最低画质。"""
    size = request.get("size")
    if isinstance(size, str) and size.strip():
        return
    supported = capabilities.get("supported_sizes")
    if isinstance(supported, list) and supported and all(isinstance(item, str) and item.strip() for item in supported):
        request["size"] = min(supported, key=_resolution_rank)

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


def _resolve_output_dir(raw: str | None, workspace: Path, default_path: Path) -> Path:
    path = Path(raw).expanduser() if raw else default_path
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
    elif isinstance(exc, MediaResolveError):
        payload["field"] = exc.field
        if exc.path:
            payload["path"] = exc.path
    return payload


def _dispatch_capabilities(args: argparse.Namespace, api: VideoAPIClient, __: Path) -> dict[str, Any]:
    return command_capabilities(api, args.mode)

def _dispatch_estimate(args: argparse.Namespace, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    return command_estimate(
        args.requests,
        input_video_seconds=args.input_video_seconds,
        api=api,
        workspace=workspace,
    )


def _dispatch_submit(args: argparse.Namespace, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    return command_submit(args.request, api, workspace)


def _dispatch_query(args: argparse.Namespace, api: VideoAPIClient, workspace: Path) -> dict[str, Any]:
    return command_query(
        args.task_id,
        output_dir=args.output_dir,
        basename=args.basename,
        api=api,
        workspace=workspace,
    )


# 所有对外命令在一个映射中集中注册。
COMMANDS = {
    "capabilities": _dispatch_capabilities,
    "estimate": _dispatch_estimate,
    "submit": _dispatch_submit,
    "query": _dispatch_query,
}


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        workspace = _workspace()
        api = VideoAPIClient.from_environment()
        output = COMMANDS[args.command](args, api, workspace)
        exit_code = 0
    except (CLIError, MediaResolveError, VideoAPIError) as exc:
        output = _error_payload(exc)
        exit_code = 1
    except Exception as exc:  # 防止异常栈污染模型输入，同时仍保持单 JSON 输出契约。
        output = {"error": f"视频命令执行失败：{exc}"}
        exit_code = 1
    print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
