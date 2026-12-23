"""Read-only request preflight shared by the builder and batch submission."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def local_path(raw: str | Path, workspace: Path, *, exists: bool = True) -> Path:
    path = Path(raw).expanduser()
    path = (path if path.is_absolute() else workspace / path).resolve(strict=exists)
    path.relative_to(workspace.resolve())
    return path


def validate_request(path: Path, workspace: Path, *, capabilities: dict | None = None) -> dict:
    from video_cli import _load_request, _validate_fixed_request, _validate_capabilities
    from media_resolver import validate_media_inputs

    request = _load_request(str(path), workspace.resolve())
    _validate_fixed_request(request)
    if len(request["brief"]) > 30:
        raise ValueError("brief 最多 30 字符")
    validate_media_inputs(request, workspace_dir=workspace)
    if capabilities is not None:
        _validate_capabilities(request, capabilities)
    return request


def validate_provenance(job: dict, workspace: Path, manifest: dict) -> None:
    """Legacy/manual requests remain supported; managed requests cannot silently drift."""
    metadata = workspace / "qa" / "request-build" / f"{job['id']}.json"
    if not metadata.exists():
        return
    record = json.loads(metadata.read_text(encoding="utf-8"))
    request = local_path(job["paths"]["request"], workspace)
    if str(request) != record["requestPath"] or digest(request) != record["requestSha256"]:
        raise ValueError(f"{job['id']} 请求已改变，请使用 build_requests.py 重新生成")
    if record.get("actionPlan") is not None and record["actionPlan"] != {key: job.get(key) for key in ("motion", "segments", "name")}:
        raise ValueError("扩展动作时间轴已改变，请重新生成请求")
    if manifest.get("video_plan") != record["videoPlan"]:
        raise ValueError("视频任务计划已改变，请重新生成请求")
    for source in record["inputs"]:
        path = local_path(source["path"], workspace)
        if digest(path) != source["sha256"]:
            raise ValueError(f"请求输入已改变：{path.name}；请重新生成请求")
