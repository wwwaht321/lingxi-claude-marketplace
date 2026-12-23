#!/usr/bin/env python3
"""将 jobs.json 与现有异步 video_cli.py 串联为可恢复的任务状态表。

本脚本不直连视频服务；所有 submit/query 仍调用 video_cli.py。它只负责：

* 按 jobs.json 中的 request 路径依次提交所有待提交 job；
* 每次 submit 立即原子回写 task_id；
* 每次 query 立即回写远端状态、下载状态和唯一可信的 local_path；
* 以一次 poll 处理所有到期 job，避免高频轮询和重复提交；
* 以 watch 循环 poll 直到全部离开可轮询状态或超时，供后台守候使用。

用法：
  python video_jobs.py submit --jobs <workspace>/jobs.json
  python video_jobs.py poll --jobs <workspace>/jobs.json
  python video_jobs.py watch --jobs <workspace>/jobs.json
  python video_jobs.py status --jobs <workspace>/jobs.json
  python video_jobs.py retry-as-new --jobs <workspace>/jobs.json --job <id> --confirmed
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence


POLLABLE_STATES = {"submitted", "running", "download_failed"}
RETRY_AS_NEW_STATES = {"remote_failed", "downloaded"}
# 确定性终态错误：服务端已明确表示该 task 不可恢复（例如跨轮任务所属轮次已结束，
# 计费已 finalize 导致任务作废 40921；或任务不存在 404 / 已过期 410）。
TERMINAL_QUERY_ERROR_CODES = {
    "40921",
    "SkillChargeRejectAlreadyFinalized",
    "TaskRunEnded",
}
TERMINAL_QUERY_HTTP_STATUSES = {404, 410}
TERMINAL_QUERY_ERROR_PATTERNS = (
    re.compile(r"\b40921\b"),
    re.compile(r"SkillChargeRejectAlreadyFinalized", re.IGNORECASE),
    re.compile(r"TaskRunEnded", re.IGNORECASE),
    re.compile(r"任务所属轮次已结束"),
    re.compile(r"无法获取生成结果"),
    re.compile(r"任务不存在|task\s+not\s+found", re.IGNORECASE),
)
# 其他未列举的 4xx（排除 408/429 瞬态）连续失败达到阈值后同样转终态，避免白转满 1800s。
MAX_CONSECUTIVE_CLIENT_ERROR_FAILURES = 3
# 下载失败后的快速重试：5 秒节流，最多连续快速重试 2 次（之后回正常节流）。
FAST_RETRY_INTERVAL_SECONDS = 5.0
FAST_RETRY_LIMIT = 2
# 下载新鲜度宽限：文件 mtime 早于本次轮询开始超过该值即视为陈旧（download 可能被同名文件幂等跳过）。
STALE_DOWNLOAD_GRACE_SECONDS = 60.0
Executor = Callable[[Sequence[str], Path], tuple[int, dict[str, Any]]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _load_jobs(path: Path) -> tuple[Path, dict[str, Any], Path]:
    jobs_path = path.expanduser().resolve(strict=True)
    try:
        manifest = json.loads(jobs_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"jobs.json 不是有效 JSON：第 {exc.lineno} 行第 {exc.colno} 列") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("jobs"), list):
        raise ValueError("jobs.json 缺少 jobs 数组")
    raw_workspace = manifest.get("workspace")
    if not isinstance(raw_workspace, str) or not raw_workspace.strip():
        raise ValueError("jobs.json 缺少 workspace")
    workspace = Path(raw_workspace).expanduser().resolve()
    if not workspace.is_dir():
        raise ValueError(f"jobs.json workspace 不存在：{workspace}")
    _normalize_legacy_jobs(manifest, workspace)
    return jobs_path, manifest, workspace


def _normalize_legacy_jobs(manifest: dict[str, Any], workspace: Path) -> None:
    """为旧脚手架补齐纯本地字段；不改已有 task_id 或远端状态。"""
    for raw_job in manifest["jobs"]:
        if not isinstance(raw_job, dict):
            continue
        job_id = raw_job.get("id")
        if not isinstance(job_id, str) or not job_id.strip():
            continue
        paths = raw_job.get("paths")
        if not isinstance(paths, dict):
            paths = {}
            raw_job["paths"] = paths
        paths.setdefault("request", str(workspace / "requests" / f"{job_id}.json"))
        raw_job.setdefault("status", "pending")
        raw_job.setdefault("task_id", None)
        raw_job.setdefault("remote_status", None)
        raw_job.setdefault("local_path", None)
        raw_job.setdefault("local_paths", [])
        raw_job.setdefault("download_status", None)
        raw_job.setdefault("submitted_at", None)
        raw_job.setdefault("last_queried_at", None)
        raw_job.setdefault("last_error", None)
        raw_job.setdefault("retry_count", 0)
        raw_job.setdefault("history", [])


def _write_jobs(path: Path, manifest: dict[str, Any]) -> None:
    manifest["updated_at"] = _now()
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _job_id(job: dict[str, Any]) -> str:
    value = job.get("id")
    if not isinstance(value, str) or not value.strip():
        raise ValueError("jobs.json 中 job.id 必须是非空字符串")
    return value


def _selected_jobs(manifest: dict[str, Any], requested: Iterable[str] | None) -> list[dict[str, Any]]:
    all_jobs = manifest["jobs"]
    if not all(isinstance(job, dict) for job in all_jobs):
        raise ValueError("jobs.json jobs 只能包含对象")
    by_id = {_job_id(job): job for job in all_jobs}
    if len(by_id) != len(all_jobs):
        raise ValueError("jobs.json 中 job.id 不能重复")
    wanted = [item for item in (requested or []) if item]
    if not wanted:
        return list(all_jobs)
    missing = [item for item in wanted if item not in by_id]
    if missing:
        raise ValueError(f"jobs.json 不含 job：{', '.join(missing)}")
    return [by_id[item] for item in wanted]


def _event(job: dict[str, Any], name: str, **detail: Any) -> None:
    history = job.setdefault("history", [])
    if not isinstance(history, list):
        history = []
        job["history"] = history
    entry = {"at": _now(), "event": name, "status": job.get("status")}
    entry.update({key: value for key, value in detail.items() if value is not None})
    history.append(entry)


def _cli_path() -> Path:
    return Path(__file__).resolve().with_name("video_cli.py")


def _python_executable() -> str:
    try:
        from bootstrap import select_python
        return select_python()
    except Exception:
        return sys.executable


def invoke_video_cli(args: Sequence[str], workspace: Path) -> tuple[int, dict[str, Any]]:
    """执行原有 CLI，并保留它单 JSON 输出的契约。"""
    env = dict(os.environ)
    env["WORKSPACE_DIR"] = str(workspace)
    result = subprocess.run(
        [_python_executable(), str(_cli_path()), *args],
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    raw = result.stdout.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {"error": "video_cli.py 未返回有效 JSON", "stdout": raw}
    if not isinstance(payload, dict):
        payload = {"error": "video_cli.py 返回值必须是 JSON 对象"}
    if result.returncode != 0 and result.stderr.strip() and "error" not in payload:
        payload["error"] = result.stderr.strip()
    return result.returncode, payload


def _resolve_request(job: dict[str, Any], workspace: Path) -> Path:
    paths = job.get("paths")
    raw = paths.get("request") if isinstance(paths, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"job {_job_id(job)} 缺少 paths.request")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = workspace / path
    path = path.resolve()
    try:
        path.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"job {_job_id(job)} 的 request 必须位于 workspace") from exc
    if not path.is_file():
        raise ValueError(f"job {_job_id(job)} 的请求文件不存在：{path}")
    return path


def _query_output_dir(job: dict[str, Any], workspace: Path) -> Path:
    paths = job.get("paths")
    raw = paths.get("video") if isinstance(paths, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        return workspace / "video"
    video_path = Path(raw).expanduser()
    if not video_path.is_absolute():
        video_path = workspace / video_path
    output = video_path.resolve().parent
    try:
        output.relative_to(workspace)
    except ValueError as exc:
        raise ValueError(f"job {_job_id(job)} 的 video 路径必须位于 workspace") from exc
    return output


def _error_from(payload: dict[str, Any], fallback: str) -> str:
    error = payload.get("error") or payload.get("message") or payload.get("detail")
    return str(error) if error else fallback


def validate_jobs(jobs_path: Path, *, job_ids: Iterable[str] | None = None) -> dict[str, Any]:
    """Read-only local batch validation; never upload, submit, or alter job status."""
    from request_validation import validate_request, validate_provenance
    _, manifest, workspace = _load_jobs(jobs_path)
    reports = []
    for job in _selected_jobs(manifest, job_ids):
        try:
            request = _resolve_request(job, workspace)
            validate_request(request, workspace)
            validate_provenance(job, workspace, manifest)
            reports.append({"id": _job_id(job), "ok": True})
        except (OSError, ValueError, KeyError, ImportError) as exc:
            reports.append({"id": _job_id(job), "ok": False, "error": str(exc)})
    return {"ok": all(r["ok"] for r in reports), "jobs": reports}


def submit_jobs(
    jobs_path: Path,
    *,
    job_ids: Iterable[str] | None = None,
    retry_submit_failed: bool = False,
    executor: Executor = invoke_video_cli,
) -> dict[str, Any]:
    """提交所有 pending job；每一次结果立即写入 jobs.json，防止中断丢 task_id。"""
    path, manifest, workspace = _load_jobs(jobs_path)
    reports: list[dict[str, Any]] = []
    selected = _selected_jobs(manifest, job_ids)
    eligible = [job for job in selected if not job.get("task_id") and
                (job.get("status") == "pending" or
                 (retry_submit_failed and job.get("status") == "submit_failed"))]
    preflight = validate_jobs(path, job_ids=[_job_id(job) for job in eligible]) if eligible else {"ok": True}
    if not preflight["ok"]:
        return {"ok": False, "code": "local_preflight_failed", "jobs_json": str(path),
                "jobs": preflight["jobs"]}
    for job in selected:
        job_id = _job_id(job)
        state = job.get("status")
        if job.get("task_id") or (state != "pending" and not (retry_submit_failed and state == "submit_failed")):
            reports.append({"id": job_id, "status": state, "skipped": "not_pending"})
            continue
        try:
            request_path = _resolve_request(job, workspace)
            code, payload = executor(["submit", "--request", str(request_path)], workspace)
        except Exception as exc:  # noqa: BLE001
            code, payload = 1, {"error": str(exc)}
        task_id = payload.get("task_id")
        if code == 0 and isinstance(task_id, (str, int)) and str(task_id).strip():
            job["task_id"] = str(task_id)
            job["remote_status"] = payload.get("status") if isinstance(payload.get("status"), str) else "submitted"
            job["status"] = "submitted"
            job["submitted_at"] = _now()
            job["last_error"] = None
            _event(job, "submitted", task_id=job["task_id"])
            reports.append({"id": job_id, "status": "submitted", "task_id": job["task_id"]})
        else:
            job["status"] = "submit_failed"
            job["last_error"] = _error_from(payload, "submit 未返回 task_id")
            _event(job, "submit_failed", error=job["last_error"])
            reports.append({"id": job_id, "status": "submit_failed", "error": job["last_error"]})
        _write_jobs(path, manifest)
    return {"ok": all(item["status"] != "submit_failed" for item in reports), "jobs_json": str(path), "jobs": reports}


def _archive_target_path(source: Path, retry_count: int) -> Path:
    """为归档文件生成不冲突的目标路径：{stem}_attempt{N}_old{suffix}。"""
    stem, suffix = source.stem, source.suffix
    base = source.with_name(f"{stem}_attempt{retry_count}_old{suffix}")
    if not base.exists():
        return base
    index = 2
    while True:
        candidate = source.with_name(f"{stem}_attempt{retry_count}_old_{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def _archive_local_videos(job: dict[str, Any], workspace: Path, retry_count: int) -> list[str]:
    """重拍前把该 job 已下载的本地视频文件改名归档。

    下载器对已存在的目标文件会静默跳过（幂等保护）；若新 task 复用同名路径，
    新视频将不会被下载。归档让旧文件让位，从物理上杜绝该碰撞；归档失败时
    抛错中止重拍，避免带着碰撞风险继续。
    """
    candidates: list[Path] = []
    seen: set[str] = set()
    raw_paths = list(job.get("local_paths") or [])
    if isinstance(job.get("local_path"), str) and job["local_path"]:
        raw_paths.append(job["local_path"])
    for raw in raw_paths:
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = Path(raw).expanduser()
        if str(path) in seen:
            continue
        seen.add(str(path))
        candidates.append(path)
    try:
        output_dir = _query_output_dir(job, workspace)
    except ValueError:
        output_dir = None
    if output_dir is not None:
        extra = output_dir / f"{_job_id(job)}_last_frame.png"
        if str(extra) not in seen:
            candidates.append(extra)
    archived: list[str] = []
    for source in candidates:
        if not source.is_file():
            continue
        target = _archive_target_path(source, retry_count)
        try:
            source.rename(target)
        except OSError as exc:
            raise ValueError(f"重拍归档失败（{source} → {target.name}）：{exc}") from exc
        archived.append(str(target))
    return archived


def retry_as_new_jobs(
    jobs_path: Path,
    *,
    job_ids: Iterable[str] | None,
    confirmed: bool,
) -> dict[str, Any]:
    """把用户确认需重拍的失败或已下载 job 重置为新的 pending 任务。

    此操作不提交远端任务。调用者必须先按用户确认更新 request JSON，再运行
    submit；历史 task_id 保留在 history，避免把旧失败任务误当成新任务。
    重置前会把已下载的本地视频文件改名归档（{id}_attempt{N}_old.*），
    避免新 task 的视频因同名文件被下载器幂等跳过。
    """
    if not confirmed:
        raise ValueError("重拍须在用户确认并修正 request 后传 --confirmed")
    path, manifest, workspace = _load_jobs(jobs_path)
    reports: list[dict[str, Any]] = []
    selected = _selected_jobs(manifest, job_ids)
    if not selected:
        raise ValueError("retry-as-new 至少指定一个 --job")
    for job in selected:
        job_id = _job_id(job)
        if job.get("status") not in RETRY_AS_NEW_STATES:
            reports.append({"id": job_id, "status": job.get("status"), "skipped": "not_recreateable"})
            continue
        _resolve_request(job, workspace)
        old_status = job.get("status")
        old_task_id = job.get("task_id")
        old_remote_status = job.get("remote_status")
        old_error = job.get("last_error")
        new_retry_count = int(job.get("retry_count") or 0) + 1
        archived = _archive_local_videos(job, workspace, new_retry_count)
        if archived:
            existing = job.get("archived_videos")
            if not isinstance(existing, list):
                existing = []
            existing.extend(archived)
            job["archived_videos"] = existing
        job["task_id"] = None
        job["remote_status"] = None
        job["local_path"] = None
        job["local_paths"] = []
        job["download_status"] = None
        job["submitted_at"] = None
        job["last_queried_at"] = None
        job["last_error"] = None
        job.pop("last_error_code", None)
        job.pop("last_http_status", None)
        job["consecutive_query_failures"] = 0
        job["status"] = "pending"
        job["retry_count"] = new_retry_count
        _event(
            job,
            "retry_as_new_prepared",
            previous_status=old_status,
            previous_task_id=old_task_id,
            previous_remote_status=old_remote_status,
            previous_error=old_error,
            retry_count=new_retry_count,
            archived_videos=archived or None,
        )
        _write_jobs(path, manifest)
        reports.append({"id": job_id, "status": "pending", "retry_count": job["retry_count"]})
    return {"ok": all(item.get("status") == "pending" for item in reports), "jobs_json": str(path), "jobs": reports}


def _is_due(job: dict[str, Any], min_interval_seconds: float) -> bool:
    if min_interval_seconds <= 0:
        return True
    interval = min_interval_seconds
    if str(job.get("status")) == "download_failed":
        count = int(job.get("download_retry_count") or 0)
        if count <= FAST_RETRY_LIMIT:
            interval = min(interval, FAST_RETRY_INTERVAL_SECONDS)
    base = _parse_time(job.get("last_queried_at")) or _parse_time(job.get("submitted_at"))
    if base is None:
        return True
    elapsed = (datetime.now(timezone.utc) - base).total_seconds()
    return elapsed >= interval


def _record_download(
    job: dict[str, Any],
    payload: dict[str, Any],
    workspace: Path,
    *,
    cycle_started_at: float | None = None,
) -> tuple[str, str | None]:
    videos = payload.get("videos")
    if not isinstance(videos, list):
        videos = []
    local_paths: list[str] = []
    for item in videos:
        candidate = item.get("local_path") if isinstance(item, dict) else None
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        path = Path(candidate).expanduser().resolve()
        try:
            path.relative_to(workspace)
        except ValueError:
            return "download_failed", "query 返回的 local_path 位于 workspace 外"
        if not path.is_file():
            return "download_failed", f"query 返回的 local_path 不存在：{path}"
        local_paths.append(str(path))
    job["local_paths"] = local_paths
    job["download_status"] = payload.get("download_status")
    if payload.get("download_status") != "succeeded":
        return "download_failed", _error_from(payload, "视频下载未成功")
    stale: list[str] = []
    for index, raw in enumerate(local_paths):
        path = Path(raw)
        try:
            stat = path.stat()
        except OSError:
            continue
        if index == 0:
            job["local_bytes"] = stat.st_size
            job["local_mtime"] = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        if cycle_started_at is not None and stat.st_mtime < cycle_started_at - STALE_DOWNLOAD_GRACE_SECONDS:
            stale.append(str(path))
    if stale:
        job["download_warnings"] = [
            f"文件 mtime 早于本次轮询，疑似被同名文件幂等跳过（可 query --redownload 强制重下）：{p}"
            for p in stale
        ]
    else:
        job.pop("download_warnings", None)
    if len(local_paths) == 1:
        job["local_path"] = local_paths[0]
        return "downloaded", None
    if len(local_paths) > 1:
        job["local_path"] = None
        return "download_ambiguous", "一个 source job 下载到多个视频，须由用户选择，禁止自动挑选"
    return "download_failed", "视频任务成功但未返回 local_path"


def _extract_query_error_meta(payload: dict[str, Any]) -> tuple[str | None, int | None]:
    error_code: str | None = None
    for key in ("error_code", "v7code", "code", "result"):
        value = payload.get(key)
        if isinstance(value, bool) or value is None:
            continue
        text = str(value).strip()
        if text and text not in ("0", "ok"):
            error_code = text
            break
    raw_http = payload.get("http_status")
    http_status = raw_http if isinstance(raw_http, int) and not isinstance(raw_http, bool) else None
    return error_code, http_status


def _classify_query_failure(
    payload: dict[str, Any],
    error_text: str,
) -> tuple[bool, bool, str | None, int | None]:
    """区分确定性终态错误与瞬态查询错误。

    返回 (is_immediate_terminal, is_non_retryable_client_error, error_code, http_status)。
    """
    error_code, http_status = _extract_query_error_meta(payload)
    candidates = [
        str(payload.get(key)).strip()
        for key in ("error_code", "v7code", "code", "result")
        if payload.get(key) is not None and not isinstance(payload.get(key), bool)
    ]
    for candidate in candidates:
        if candidate in TERMINAL_QUERY_ERROR_CODES:
            return True, True, candidate, http_status
    if http_status in TERMINAL_QUERY_HTTP_STATUSES:
        return True, True, error_code or f"HTTP_{http_status}", http_status
    for pattern in TERMINAL_QUERY_ERROR_PATTERNS:
        match = pattern.search(error_text)
        if match:
            matched_code = error_code or ("40921" if "40921" in match.group(0) else None)
            return True, True, matched_code, http_status
    is_client_error = http_status is not None and 400 <= http_status < 500 and http_status not in {408, 429}
    return False, is_client_error, error_code, http_status


def poll_jobs(
    jobs_path: Path,
    *,
    job_ids: Iterable[str] | None = None,
    min_interval_seconds: float = 15.0,
    force: bool = False,
    parallel: int = 4,
    executor: Executor = invoke_video_cli,
) -> dict[str, Any]:
    """对所有到期任务查询一次；不循环等待，不会重提已存在的 task_id。

    到期 job 的 query（含视频下载）默认并行执行（--parallel，默认 4）：
    网络等待互不阻塞，多条同时完成时总耗时≈最慢一条。jobs.json 的
    状态回写仍按原顺序串行进行，保证原子性。--parallel 1 为纯串行。
    download_failed 的 job 在快速重试窗口内（连续失败 ≤ FAST_RETRY_LIMIT
    次）按 FAST_RETRY_INTERVAL_SECONDS 节流，实现失败后数秒内自动重试。
    """
    if min_interval_seconds < 0:
        raise ValueError("min_interval 不能小于 0")
    if parallel < 1:
        raise ValueError("parallel 不能小于 1")
    path, manifest, workspace = _load_jobs(jobs_path)
    reports: list[dict[str, Any]] = []

    # Phase 1: 收集到期可查询的 job（跳过项即时报告）
    targets: list[dict[str, Any]] = []
    for job in _selected_jobs(manifest, job_ids):
        job_id = _job_id(job)
        state = job.get("status")
        if state not in POLLABLE_STATES:
            reports.append({"id": job_id, "status": state, "skipped": "not_pollable"})
            continue
        if not force and not _is_due(job, min_interval_seconds):
            reports.append({"id": job_id, "status": state, "skipped": "not_due"})
            continue
        task_id = job.get("task_id")
        if not isinstance(task_id, str) or not task_id.strip():
            job["status"] = "submit_failed"
            job["last_error"] = "pollable job 缺少 task_id"
            _event(job, "poll_failed", error=job["last_error"])
            _write_jobs(path, manifest)
            reports.append({"id": job_id, "status": "submit_failed", "error": job["last_error"]})
            continue
        try:
            output_dir = _query_output_dir(job, workspace)
        except ValueError as exc:
            job["status"] = "submit_failed"
            job["last_error"] = str(exc)
            _event(job, "poll_failed", error=job["last_error"])
            _write_jobs(path, manifest)
            reports.append({"id": job_id, "status": "submit_failed", "error": job["last_error"]})
            continue
        targets.append({"job": job, "job_id": job_id, "task_id": task_id,
                        "output_dir": output_dir})

    # Phase 2: 并行执行 query（含下载）；jobs.json 不在并发段内修改
    cycle_started_at = time.time()

    def _query(target: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            return executor(
                ["query", "--task-id", target["task_id"],
                 "--output-dir", str(target["output_dir"]),
                 "--basename", target["job_id"]],
                workspace,
            )
        except Exception as exc:  # noqa: BLE001
            return 1, {"error": str(exc)}

    if len(targets) > 1 and parallel > 1:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(parallel, len(targets))) as pool:
            query_results = list(pool.map(_query, targets))
    else:
        query_results = [_query(t) for t in targets]

    # Phase 3: 按原顺序串行回写状态（保持 jobs.json 原子性）
    for target, (code, payload) in zip(targets, query_results):
        job = target["job"]
        job_id = target["job_id"]
        task_id = target["task_id"]
        job["last_queried_at"] = _now()
        if code != 0:
            err = _error_from(payload, "query 调用失败")
            is_terminal, is_client_error, error_code, http_status = _classify_query_failure(payload, err)
            failures = int(job.get("consecutive_query_failures") or 0) + 1
            job["consecutive_query_failures"] = failures
            job["last_error"] = err
            if error_code is not None:
                job["last_error_code"] = error_code
            if http_status is not None:
                job["last_http_status"] = http_status
            if is_terminal or (is_client_error and failures >= MAX_CONSECUTIVE_CLIENT_ERROR_FAILURES):
                job["status"] = "remote_failed"
                job["remote_status"] = "failed"
                _event(
                    job,
                    "remote_failed",
                    error=err,
                    error_code=error_code,
                    http_status=http_status,
                    reason="terminal_query_error" if is_terminal else "repeated_client_query_error",
                )
            else:
                _event(
                    job,
                    "query_failed",
                    error=err,
                    error_code=error_code,
                    http_status=http_status,
                    consecutive_failures=failures,
                )
            _write_jobs(path, manifest)
            report = {"id": job_id, "status": job["status"], "error": job["last_error"]}
            if error_code is not None:
                report["error_code"] = error_code
            if http_status is not None:
                report["http_status"] = http_status
            reports.append(report)
            continue

        remote = payload.get("status")
        job["remote_status"] = remote if isinstance(remote, str) else None
        job["last_error"] = None
        job.pop("last_error_code", None)
        job.pop("last_http_status", None)
        job["consecutive_query_failures"] = 0
        if remote == "succeeded":
            next_state, error = _record_download(job, payload, workspace, cycle_started_at=cycle_started_at)
            job["status"] = next_state
            job["last_error"] = error
            if next_state == "downloaded":
                job["download_retry_count"] = 0
            elif next_state == "download_failed":
                job["download_retry_count"] = int(job.get("download_retry_count") or 0) + 1
            _event(job, next_state, local_path=job.get("local_path"), error=error)
            if next_state == "downloaded" and job.get("download_warnings"):
                _event(job, "download_stale", warnings=job["download_warnings"])
        elif remote == "failed":
            job["status"] = "remote_failed"
            job["last_error"] = _error_from(payload, "视频任务失败")
            _event(job, "remote_failed", error=job["last_error"])
        elif remote in {"submitted", "running"}:
            job["status"] = remote
            _event(job, "queried", remote_status=remote)
        else:
            job["last_error"] = _error_from(payload, "query 返回未知任务状态")
            _event(job, "query_unknown", remote_status=remote, error=job["last_error"])
        _write_jobs(path, manifest)
        report = {"id": job_id, "status": job["status"], "remote_status": job.get("remote_status")}
        if job.get("local_path"):
            report["local_path"] = job["local_path"]
        if job.get("last_error"):
            report["error"] = job["last_error"]
        if job["status"] == "downloaded" and job.get("download_warnings"):
            report["warning"] = job["download_warnings"]
        reports.append(report)
    return {"ok": all(item.get("status") not in {"remote_failed", "download_failed", "submit_failed"} for item in reports), "jobs_json": str(path), "jobs": reports}

def watch_jobs(
    jobs_path: Path,
    *,
    job_ids: Iterable[str] | None = None,
    interval_seconds: float = 15.0,
    timeout_seconds: float = 1800.0,
    parallel: int = 4,
    executor: Executor = invoke_video_cli,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """循环 poll 直到选中 job 全部离开可轮询状态，或到达 timeout。

    每轮 poll 后等待 interval_seconds；存在处于快速重试窗口
    （连续失败 ≤ FAST_RETRY_LIMIT 次）的 download_failed job 时，
    休眠缩短至 FAST_RETRY_INTERVAL_SECONDS，实现失败后数秒内自动重试。
    poll 内置节流保证同一 job 的两次真实查询间隔不小于该值。进度逐行
    交给 log（CLI 下写 stderr），最终报告作为返回值（CLI 下写 stdout JSON）。
    """
    if interval_seconds <= 0:
        raise ValueError("interval 必须大于 0")
    if timeout_seconds <= 0:
        raise ValueError("timeout 必须大于 0")
    start = time.monotonic()
    deadline = start + timeout_seconds
    rounds = 0
    timed_out = False
    seen: dict[str, str] = {}
    jobs: list[dict[str, Any]] = []
    while True:
        rounds += 1
        poll_jobs(
            jobs_path,
            job_ids=job_ids,
            min_interval_seconds=interval_seconds,
            parallel=parallel,
            executor=executor,
        )
        _path, manifest, _workspace = _load_jobs(jobs_path)
        jobs = _selected_jobs(manifest, job_ids)
        counts = Counter(str(job.get("status")) for job in jobs)
        changes = [
            (_job_id(job), str(job.get("status")))
            for job in jobs
            if seen.get(_job_id(job)) != str(job.get("status"))
        ]
        seen = {_job_id(job): str(job.get("status")) for job in jobs}
        if log is not None:
            summary = ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
            line = f"[watch] #{rounds} {summary}"
            if changes:
                line += " | new: " + ", ".join(f"{jid}={status}" for jid, status in changes)
            active_errors = [
                f"{_job_id(job)}={job.get('last_error')}"
                for job in jobs
                if job.get("status") in POLLABLE_STATES and job.get("last_error")
            ]
            if active_errors:
                line += " | query_errors: " + "; ".join(active_errors)
            log(line)
        if not any(job.get("status") in POLLABLE_STATES for job in jobs):
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timed_out = True
            break
        fast_retry_pending = any(
            str(job.get("status")) == "download_failed"
            and int(job.get("download_retry_count") or 0) <= FAST_RETRY_LIMIT
            for job in jobs
        )
        if fast_retry_pending:
            wait = min(FAST_RETRY_INTERVAL_SECONDS, interval_seconds, remaining)
        else:
            wait = min(interval_seconds, remaining)
        time.sleep(wait)
    elapsed = time.monotonic() - start
    report_jobs = [
        {
            "id": _job_id(job),
            "status": job.get("status"),
            "local_path": job.get("local_path"),
            "last_error": job.get("last_error"),
        }
        for job in jobs
    ]
    unfinished = [
        {"id": item["id"], "status": item["status"]}
        for item in report_jobs
        if item["status"] in POLLABLE_STATES
    ]
    ok = all(item["status"] == "downloaded" for item in report_jobs)
    if log is not None:
        log(
            f"[watch] finished: ok={ok} rounds={rounds} "
            f"elapsed={elapsed:.1f}s timed_out={timed_out}"
        )
    return {
        "ok": ok,
        "jobs_json": str(Path(jobs_path).expanduser().resolve()),
        "rounds": rounds,
        "elapsed_seconds": round(elapsed, 1),
        "timed_out": timed_out,
        "counts": dict(sorted(counts.items())),
        "unfinished": unfinished,
        "jobs": report_jobs,
    }


def status_jobs(jobs_path: Path) -> dict[str, Any]:
    path, manifest, _workspace = _load_jobs(jobs_path)
    jobs = _selected_jobs(manifest, None)
    return {
        "ok": True,
        "jobs_json": str(path),
        "counts": dict(sorted(Counter(str(job.get("status")) for job in jobs).items())),
        "jobs": [
            {
                "id": _job_id(job),
                "status": job.get("status"),
                "task_id": job.get("task_id"),
                "remote_status": job.get("remote_status"),
                "local_path": job.get("local_path"),
                "local_bytes": job.get("local_bytes"),
                "local_mtime": job.get("local_mtime"),
                "retry_count": job.get("retry_count"),
                "last_error": job.get("last_error"),
                **({"last_error_code": job.get("last_error_code")} if job.get("last_error_code") is not None else {}),
            }
            for job in jobs
        ],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="管理 lingxi-pet jobs.json 的异步视频任务")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("submit", "poll", "watch", "status", "retry-as-new", "validate"):
        sub = commands.add_parser(command)
        sub.add_argument("--jobs", required=True, help="prepare_pet_run.py 生成的 jobs.json")
        if command != "status":
            sub.add_argument("--job", action="append", default=[], help="只处理指定 job id；可重复传入")
        if command == "submit":
            sub.add_argument(
                "--retry-submit-failed",
                action="store_true",
                help="用户确认任务未创建且已修正请求后，才重试 submit_failed job",
            )
        if command == "retry-as-new":
            sub.add_argument(
                "--confirmed",
                action="store_true",
                help="确认用户已同意重拍且 request JSON 已修正；只重置 remote_failed/downloaded job，不提交",
            )
    poll = commands.choices["poll"]
    poll.add_argument("--min-interval", type=float, default=15.0, help="距上次 query 的最短秒数，默认 15")
    poll.add_argument("--force", action="store_true", help="忽略最短轮询间隔；仅用于人工确认后的立即查询")
    poll.add_argument("--parallel", type=int, default=4,
                      help="到期 job 的并行 query/下载数，默认 4；1=串行。内存开销仅数 MB/路")
    watch = commands.choices["watch"]
    watch.add_argument("--interval", type=float, default=15.0,
                       help="轮询间隔秒数（两次真实查询之间的最小间隔），默认 15")
    watch.add_argument("--timeout", type=float, default=1800.0, help="最长守候秒数，默认 1800")
    watch.add_argument("--parallel", type=int, default=4,
                       help="到期 job 的并行 query/下载数，默认 4；1=串行")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        jobs_path = Path(args.jobs)
        if args.command == "submit":
            output = submit_jobs(
                jobs_path,
                job_ids=args.job,
                retry_submit_failed=args.retry_submit_failed,
            )
        elif args.command == "poll":
            output = poll_jobs(
                jobs_path,
                job_ids=args.job,
                min_interval_seconds=args.min_interval,
                force=args.force,
                parallel=args.parallel,
            )
        elif args.command == "watch":
            output = watch_jobs(
                jobs_path,
                job_ids=args.job,
                interval_seconds=args.interval,
                timeout_seconds=args.timeout,
                parallel=args.parallel,
                log=lambda line: print(line, file=sys.stderr, flush=True),
            )
        elif args.command == "retry-as-new":
            output = retry_as_new_jobs(
                jobs_path,
                job_ids=args.job,
                confirmed=args.confirmed,
            )
        elif args.command == "validate":
            output = validate_jobs(jobs_path, job_ids=args.job)
        else:
            output = status_jobs(jobs_path)
        code = 0 if output.get("ok") else 1
    except (OSError, ValueError) as exc:
        output = {"ok": False, "error": str(exc)}
        code = 1
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
