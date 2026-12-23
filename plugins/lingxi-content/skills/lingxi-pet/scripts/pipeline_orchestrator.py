#!/usr/bin/env python3
"""可恢复地编排 lingxi-pet 五条 source 管道；视觉判断仍由 Agent 显式放行。"""

from __future__ import annotations

import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

from typing import Any

from pipeline_lock import RunLock


SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TERMINAL_DOWNLOAD_STATES = {"remote_failed", "download_ambiguous", "submit_failed"}
STAGES = [
    "waiting_download", "downloaded", "hue_checked", "frames_extracted",
    "seam_approved", "decimated", "cutout", "pruned", "mirrored",
    "qa_ready", "visual_approved", "resized", "encoded", "complete",
]
STAGE_RANK = {name: index for index, name in enumerate(STAGES)}


class PipelineError(RuntimeError):
    pass


class NeedsDecision(PipelineError):
    pass


class PipelineStopped(PipelineError):
    pass


class RedoCutout(PipelineError):
    pass


class RedoVideo(PipelineError):
    pass


def workspace_for(jobs_json: Path) -> Path:
    jobs_json = jobs_json.expanduser().resolve(strict=True)
    manifest = Orchestrator._read_json(jobs_json)
    workspace = Path(manifest.get("workspace") or jobs_json.parent).resolve(strict=True)
    jobs_json.relative_to(workspace)
    return workspace


def summarize(state: dict[str, Any]) -> dict[str, Any]:
    """A read-only snapshot, including decisions not yet answered on disk."""
    state = dict(state)
    jobs = state.get("jobs") or {}
    pending = []
    for job_id, job in jobs.items():
        if job.get("status") not in {"needs_decision", "needs_rembg"}:
            continue
        decision_path = job.get("decisionWritePath") or job.get("decisionPath")
        if decision_path and Path(decision_path).is_file():
            continue
        pending.append({"job": job_id, "kind": job.get("decisionKind", "rembg"),
                        "sourceVersion": job.get("sourceVersion"), "reviewId": job.get("reviewId"),
                        "decisionWritePath": decision_path, "context": job.get("decisionContext", {})})
    state["pendingDecisions"] = pending
    visual = [item for item in pending if item["kind"] == "visual"]
    state["decisionSnapshot"] = hashlib.sha256(json.dumps(visual, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    kinds = {entry["kind"] for entry in pending}
    if "seam" in kinds:
        phase = "needs_decision:seam"
    elif "loop-seam" in kinds:
        phase = "needs_decision:loop-seam"
    elif "visual" in kinds:
        phase = "needs_decision:visual"
    elif any(job.get("status") == "needs_rembg" for job in jobs.values()):
        phase = "needs_rembg"
    elif any(job.get("status") == "needs_video" for job in jobs.values()):
        phase = "needs_video"
    elif any(job.get("status") == "failed" for job in jobs.values()) or state.get("runStatus") == "failed":
        phase = "failed"
    elif any(job.get("status") == "stopped" for job in jobs.values()):
        phase = "stopped"
    elif jobs and all(job.get("stage") == "complete" for job in jobs.values()):
        phase = "completed"
    elif any(STAGE_RANK.get(str(job.get("stage")), 0) > STAGE_RANK["downloaded"] for job in jobs.values()):
        phase = "processing"
    else:
        phase = "waiting_download"
    state["overallPhase"] = phase
    if pending:
        item = pending[0]
        state["nextAction"] = {
            "kind": item["kind"], "job": item["job"],
            "decisionWritePath": item["decisionWritePath"],
            "hint": "查看审核包并写入允许的 decision 后重新 run",
        }
    elif phase == "needs_video":
        state["nextAction"] = {"kind": "retry-as-new", "hint": "修正请求并经用户确认后重拍 source 视频"}
    elif phase == "needs_rembg":
        state["nextAction"] = {"kind": "rembg", "hint": "按 rembg-preflight.json 准备模型后恢复"}
    elif phase == "completed":
        state["nextAction"] = {"kind": "finalize", "hint": "运行 finalize_pet.py 完成配置、校验与热重载"}
    elif phase == "failed":
        state["nextAction"] = {"kind": "inspect-error", "hint": "查看 jobs 的 error 与 qa/pipeline/progress.jsonl"}
    return state


def compact_status(state: dict[str, Any]) -> dict[str, Any]:
    """A bounded status view for normal polling and snapshot refreshes."""
    def context(value: Any) -> dict[str, Any]:
        raw = value if isinstance(value, dict) else {}
        fields = ("allowedDecisions", "previewPath", "contactSheet", "reviewPath", "hueReport", "reason", "warnings")
        return {key: raw[key] for key in fields if key in raw}
    pending = [{
        "job": item.get("job"), "kind": item.get("kind"), "sourceVersion": item.get("sourceVersion"),
        "reviewId": item.get("reviewId"), "decisionWritePath": item.get("decisionWritePath"),
        "context": context(item.get("context")),
    } for item in state.get("pendingDecisions", [])]
    jobs = [{
        "job": job_id, "stage": job.get("stage"), "status": job.get("status"),
        "decisionKind": job.get("decisionKind"), "sourceVersion": job.get("sourceVersion"),
        "reviewId": job.get("reviewId"), "error": job.get("error"),
    } for job_id, job in (state.get("jobs") or {}).items()]
    return {"ok": state.get("ok", True), "overallPhase": state.get("overallPhase"),
            "nextAction": state.get("nextAction"), "decisionSnapshot": state.get("decisionSnapshot"),
            "pendingDecisions": pending, "jobs": jobs, **({"timedOut": True} if state.get("timedOut") else {})}


def pipeline_status(jobs_json: Path, *, wait: bool = False, timeout: float = 600) -> dict[str, Any]:
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("timeout 不得为负")
    path = workspace_for(jobs_json) / "pipeline-state.json"
    deadline = time.monotonic() + timeout
    while True:
        state = summarize(Orchestrator._read_json(path)) if path.is_file() else {
            "ok": False, "overallPhase": "not_started", "pendingDecisions": [],
            "error": "pipeline-state.json 不存在"}
        actionable = bool(state.get("pendingDecisions")) or state["overallPhase"] in {"completed", "failed", "needs_rembg", "needs_video", "stopped"}
        if not wait or actionable:
            return state
        if time.monotonic() >= deadline:
            return {**state, "timedOut": True}
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))


def build_review_bundle(jobs_json: Path) -> dict[str, Any]:
    """Materialize one portable review index without granting any decision."""
    workspace = workspace_for(jobs_json)
    state_path = workspace / "pipeline-state.json"
    if not state_path.is_file():
        raise ValueError("流水线尚未启动，无法生成审核包")
    state = summarize(Orchestrator._read_json(state_path))
    items = []
    for decision in state.get("pendingDecisions") or []:
        context = decision.get("context") or {}
        items.append({
            "job": decision["job"], "kind": decision["kind"],
            "allowedDecisions": context.get("allowedDecisions", []),
            "previewPath": context.get("previewPath"),
            "contactSheet": context.get("contactSheet"),
            "reviewPath": context.get("reviewPath"),
            "hueReport": context.get("hueReport"),
            "reason": context.get("reason"), "warnings": context.get("warnings", []),
            "sourceVersion": decision.get("sourceVersion"), "reviewId": decision.get("reviewId"),
        })
    bundle = {
        "ok": True, "generatedAt": datetime.now(timezone.utc).isoformat(),
        "overallPhase": state["overallPhase"], "decisionSnapshot": state["decisionSnapshot"],
        "sourceContactSheet": str(workspace / "qa" / "source-contact-sheet.png"),
        "items": items,
        "hint": "逐项查看 preview/contact sheet；只在实际审核后调用 decision。",
    }
    path = workspace / "qa" / "review-bundle.json"
    Orchestrator._write_json_atomic(path, bundle)
    return {"ok": True, "path": str(path), "items": len(items), "decisionSnapshot": state["decisionSnapshot"]}


class Orchestrator:
    def __init__(
        self,
        jobs_json: Path,
        screen_color_json: Path,
        *,
        python: str = sys.executable,
        poll_seconds: float = 3.0,
        stable_seconds: float = 2.0,
        decision_timeout: float = 1800.0,
        source_fps: int = 24,
        epsilon: float = 0.08,
        min_fps: int = 8,
        frame_size: int = 256,
        download_timeout: float = 1800,
        step_timeout: float = 900,
        watch_exit_code: Any = None,
    ) -> None:
        self.jobs_json = jobs_json.expanduser().resolve()
        manifest = self._read_json(self.jobs_json)
        self.workspace = Path(manifest.get("workspace") or self.jobs_json.parent).resolve()
        self.duration_seconds = float((manifest.get("video_plan") or {}).get("duration_seconds") or 4.0)
        try:
            self.jobs_json.relative_to(self.workspace)
        except ValueError as exc:
            raise PipelineError("jobs.json 必须位于其 workspace 内") from exc
        self.screen_color_json = screen_color_json.expanduser().resolve()
        if not self.screen_color_json.is_file():
            raise PipelineError(f"幕布色配置不存在：{self.screen_color_json}")
        color = self._read_json(self.screen_color_json)
        fallback = color.get("fallback") if isinstance(color.get("fallback"), dict) else {}
        distance = color.get("min_distance")
        self.is_rembg = fallback.get("mode") == "rembg" or (
            isinstance(distance, (int, float)) and distance < 25
        )
        self.rembg_model = fallback.get("model")
        self.rembg_no_alpha_matting = fallback.get("no_alpha_matting", True)
        self.hue_arg = str(color.get("chroma_hue_arg") or "").strip()
        if not self.is_rembg and not re.fullmatch(r"\d+(?:\.\d+)?-\d+(?:\.\d+)?", self.hue_arg):
            raise PipelineError("screen-color.json 缺少有效 chroma_hue_arg")
        self.python = python
        self.poll_seconds = max(0.1, poll_seconds)
        self.stable_seconds = max(0.1, stable_seconds)
        self.decision_timeout = max(0.1, decision_timeout)
        self.source_fps = source_fps
        self.epsilon = epsilon
        self.min_fps = min_fps
        self.frame_size = frame_size
        if any(not math.isfinite(value) or value <= 0 for value in (download_timeout, step_timeout)):
            raise ValueError("下载和处理超时须为正有限数")
        self.download_deadline = time.monotonic() + download_timeout
        self.step_timeout = step_timeout
        self._watch_exit_code = watch_exit_code
        self.scripts = Path(__file__).resolve().parent
        self.qa = self.workspace / "qa"
        self.state_path = self.workspace / "pipeline-state.json"
        self._state_lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._rembg_lock = threading.Lock()
        self._ready_models: set[str] = set()
        self.run_id = uuid.uuid4().hex
        source_ids = {job["id"] for job in manifest.get("jobs", [])}
        if len(source_ids) != len(manifest.get("jobs", [])):
            raise ValueError("source job id 不能重复")
        occupied = {action for job in manifest.get("jobs", []) if job.get("kind") != "planned_action" for action in (job.get("action_ids") or [job["id"]])}
        if "running_left" in source_ids:
            occupied.add("running_right")
        for job in manifest.get("jobs", []):
            if not SAFE_ID.fullmatch(job["id"]):
                raise ValueError("任务 id 无效")
            if job.get("kind") == "planned_action":
                if job["id"] in {"idle", "working", "running_left", "happy", "fail"}:
                    raise ValueError("扩展计划需使用独立 source id；默认五态通过角色档案定制")
                from action_plan import validate_plan
                plan = validate_plan(job, self.duration_seconds)
                for action in plan["action_ids"]:
                    if action in occupied or (action in source_ids and action != job["id"]):
                        raise ValueError("动作 id 与其他任务冲突：" + action)
                    occupied.add(action)
        self._ensure_state(manifest)

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        for attempt in range(4):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise PipelineError(f"JSON 根节点须为对象：{path}")
                return data
            except json.JSONDecodeError:
                if attempt == 3:
                    raise
                time.sleep(0.05)
        raise AssertionError("unreachable")

    @staticmethod
    def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
        temp.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        os.replace(temp, path)

    def _ensure_state(self, manifest: dict[str, Any]) -> None:
        existing = self._read_json(self.state_path) if self.state_path.is_file() else {}
        jobs_state = existing.setdefault("jobs", {})
        entries = list(manifest.get("jobs") or [])
        for source in manifest.get("jobs") or []:
            if source.get("kind") == "planned_action":
                entries.extend({**source, "id": segment["id"]} for segment in source["segments"] if segment["id"] != source["id"])
        for job in entries:
            job_id = str(job.get("id") or "")
            if SAFE_ID.fullmatch(job_id):
                entry = jobs_state.setdefault(job_id, {"stage": "waiting_download", "status": "running"})
                if "sourceTaskId" in entry and (entry["sourceTaskId"] != job.get("task_id") or entry.get("retryCount", 0) != job.get("retry_count", 0)):
                    entry.update(stage="waiting_download", status="running")
                    if job_id == "running_left":
                        jobs_state.setdefault("running_right", {}).update(stage="waiting_download", status="derived")
        if any(job.get("id") == "running_left" for job in manifest.get("jobs") or []):
            jobs_state.setdefault("running_right", {"stage": "waiting_download", "status": "derived"})
        existing.update({
            "version": 1,
            "jobsJson": str(self.jobs_json),
            "workspace": str(self.workspace),
            "updatedAt": self._now(),
        })
        self._write_json_atomic(self.state_path, summarize(existing))

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _invalidate(self, job_id: str, *, cutout_only: bool = False) -> None:
        """Archive outputs and approvals together, retaining useful upstream work."""
        archive = self.workspace / ".pipeline-history" / job_id / uuid.uuid4().hex
        folders = ["cutout", "cutout256"] if cutout_only else ["frames", "decimated", "cutout", "cutout256"]
        candidates = [self.workspace / folder / job_id for folder in folders]
        qa = self.qa / job_id
        if cutout_only:
            candidates += [qa / name for name in ("visual-decision.json", "contact-sheet.png", "review.json", "rembg-decision.json")]
        else:
            candidates += [qa, self.qa / f"screen-hue-{job_id}.json", self.qa / f"chroma-{job_id}-solved.json"]
        build = self.workspace / "_build"
        if build.is_dir():
            candidates += [path for path in build.iterdir() if path.name in {job_id + ".webp", job_id + ".png", job_id + "_manifest.json"} or re.fullmatch(re.escape(job_id) + r"_part\d+\.(?:webp|png)", path.name)]
        for source in candidates:
            if source.exists() or source.is_symlink():
                target = archive / source.relative_to(self.workspace)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(target))
        with self._state_lock:
            state = self._read_json(self.state_path)
            old = state["jobs"].get(job_id, {})
            keys = {"sourceVersion", "sourceTaskId", "retryCount"} | ({"cutoutMode"} if cutout_only else set())
            retained = {key: value for key, value in old.items() if key in keys}
            state["jobs"][job_id] = {**retained, "stage": "decimated" if cutout_only else "waiting_download", "status": "running", "archivePath": str(archive)}
            self._write_json_atomic(self.state_path, summarize(state))
        self._log_event({"job": job_id, "event": "invalidated", "cutoutOnly": cutout_only, "archivePath": str(archive)})

    def _bind_source(self, job_id: str, video: Path) -> None:
        video.resolve(strict=True).relative_to(self.workspace)
        job = self._job(job_id)
        identity = {"task": job.get("task_id"), "retry": job.get("retry_count", 0),
                    "video": hashlib.sha256(video.read_bytes()).hexdigest(),
                    "screen": hashlib.sha256(self.screen_color_json.read_bytes()).hexdigest(),
                    "parameters": [self.source_fps, self.epsilon, self.min_fps, self.frame_size],
                    "segment": job.get("segment")}
        version = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        old = self._job_state(job_id)
        if old.get("sourceVersion") != version:
            self._invalidate(job_id)
            if job_id == "running_left":
                self._invalidate("running_right")
            self._update(job_id, stage="downloaded", status="running", sourceVersion=version,
                         sourceTaskId=job.get("task_id"), retryCount=job.get("retry_count", 0))
        elif old.get("status") == "stopped":
            self._update(job_id, status="running", error=None)

    def _check_stop(self) -> None:
        marker = self.workspace / "pipeline-stop.json"
        if marker.is_file() and self._read_json(marker).get("runId") == self.run_id:
            raise PipelineStopped("已在步骤边界停止；重新 run 可续跑")

    def _job_state(self, job_id: str) -> dict[str, Any]:
        with self._state_lock:
            state = self._read_json(self.state_path)
            return dict((state.get("jobs") or {}).get(job_id) or {})

    def _at_least(self, job_id: str, stage: str) -> bool:
        current = self._job_state(job_id).get("stage")
        return STAGE_RANK.get(str(current), -1) >= STAGE_RANK[stage]

    def _update(self, job_id: str, *, stage: str | None = None, status: str | None = None, **extra: Any) -> None:
        with self._state_lock:
            state = self._read_json(self.state_path)
            entry = state.setdefault("jobs", {}).setdefault(job_id, {})
            if stage:
                entry["stage"] = stage
            if status:
                entry["status"] = status
            entry.update(extra)
            entry["updatedAt"] = self._now()
            state["updatedAt"] = entry["updatedAt"]
            event = {"at": entry["updatedAt"], "job": job_id,
                     "stage": entry.get("stage"), "status": entry.get("status")}
            state["timeline"] = [*(state.get("timeline") or []), event][-200:]
            self._write_json_atomic(self.state_path, summarize(state))
            self._log_event(event)

    def _log_event(self, event: dict[str, Any]) -> None:
        event = {"at": self._now(), **event}
        line = json.dumps(event, ensure_ascii=False)
        with self._log_lock:
            directory = self.qa / "pipeline"
            directory.mkdir(parents=True, exist_ok=True)
            with (directory / "progress.jsonl").open("a", encoding="utf-8", newline="\n") as log:
                log.write(line + "\n")
            print(line, file=sys.stderr, flush=True)

    def _runtime(self, status: str, **extra: Any) -> None:
        with self._state_lock:
            state = self._read_json(self.state_path)
            state.update(runStatus=status, updatedAt=self._now(), **extra)
            self._write_json_atomic(self.state_path, summarize(state))

    def _job(self, job_id: str) -> dict[str, Any]:
        manifest = self._read_json(self.jobs_json)
        for job in manifest.get("jobs") or []:
            if job.get("id") == job_id:
                if job.get("kind") == "planned_action":
                    for segment in job.get("segments") or []:
                        if segment.get("id") == job_id:
                            return {**job, "segment": segment}
                return job
        for job in manifest.get("jobs") or []:
            if job.get("kind") != "planned_action":
                continue
            for segment in job.get("segments") or []:
                if segment.get("id") == job_id:
                    return {**job, "id": job_id, "sourceJob": job["id"], "segment": segment}
        raise PipelineError(f"jobs.json 中不存在 job：{job_id}")

    def _wait_download(self, job_id: str) -> Path:
        if not self._at_least(job_id, "waiting_download"):
            self._update(job_id, stage="waiting_download", status="running")
        last: tuple[str, int] | None = None
        stable_since = 0.0
        while True:
            self._check_stop()
            job = self._job(job_id)
            status = str(job.get("status") or "")
            ready = status == "downloaded" and job.get("local_path") and Path(str(job["local_path"])).is_file()
            if not ready and time.monotonic() >= self.download_deadline:
                raise PipelineError(f"{job_id} 等待下载超时；可在任务下载完成后重新 run 续跑")
            if status in TERMINAL_DOWNLOAD_STATES:
                raise PipelineError(f"{job_id} 下载终态：{status}: {job.get('last_error') or ''}")
            if self._watch_exit_code is not None:
                exit_code = self._watch_exit_code()
                if exit_code is not None and not ready:
                    # 后台 watch 进程已退出，再复读一次 jobs.json 确认最终状态后立即退出，避免空等 1800s。
                    latest = self._job(job_id)
                    latest_status = str(latest.get("status") or "")
                    if latest_status in TERMINAL_DOWNLOAD_STATES:
                        raise PipelineError(f"{job_id} 下载终态：{latest_status}: {latest.get('last_error') or ''}")
                    if latest_status != "downloaded":
                        detail = latest.get("last_error") or f"watch 进程已退出（exit {exit_code}）"
                        raise PipelineError(f"{job_id} 后台轮询已结束但未完成下载（status={latest_status}）：{detail}")
            if status == "downloaded" and job.get("local_path"):
                path = Path(str(job["local_path"])).expanduser().resolve()
                if path.is_file():
                    sample = (str(path), path.stat().st_size)
                    if sample == last:
                        if not stable_since:
                            stable_since = time.monotonic()
                        if time.monotonic() - stable_since >= self.stable_seconds:
                            if not self._at_least(job_id, "downloaded"):
                                self._update(job_id, stage="downloaded", localPath=str(path), localBytes=sample[1])
                            return path
                    else:
                        last = sample
                        stable_since = time.monotonic()
            time.sleep(self.poll_seconds)

    def _run(self, job_id: str, stage: str, args: list[str], *, allow: set[int] | None = None) -> int:
        self._check_stop()
        log_dir = self.qa / job_id
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{stage}.log"
        command = [self.python, "-u", str(self.scripts / args[0]), *args[1:]]
        self._log_event({"job": job_id, "step": stage, "event": "started", "logPath": str(log_path)})
        with log_path.open("w", encoding="utf-8") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, text=True,
                                    timeout=self.step_timeout, env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
        self._log_event({"job": job_id, "step": stage, "event": "finished", "exitCode": result.returncode})
        self._check_stop()
        allowed = allow or {0}
        if result.returncode not in allowed:
            raise PipelineError(f"{job_id}/{stage} 失败（exit {result.returncode}），见 {log_path}")
        return result.returncode

    def _decision_path(self, job_id: str, kind: str) -> Path:
        return self.qa / job_id / f"{kind}-decision.json"

    def _wait_decision(self, job_id: str, kind: str, allowed: set[str], *,
                       context: dict[str, Any] | None = None) -> dict[str, Any]:
        path = self._decision_path(job_id, kind)
        previous = self._job_state(job_id)
        review_id = previous.get("reviewId") if previous.get("status") == "needs_decision" and previous.get("decisionKind") == kind else None
        self._update(job_id, status="needs_decision", decisionKind=kind, reviewId=review_id or uuid.uuid4().hex,
                     decisionPath=str(path), decisionWritePath=str(path),
                     decisionContext={"allowedDecisions": sorted(allowed), **(context or {})})
        deadline = time.monotonic() + self.decision_timeout
        while time.monotonic() < deadline:
            self._check_stop()
            if path.is_file():
                decision = self._read_json(path)
                value = str(decision.get("decision") or "")
                if value not in allowed:
                    raise PipelineError(f"{path} decision 须为：{', '.join(sorted(allowed))}")
                return decision
            time.sleep(self.poll_seconds)
        raise NeedsDecision(f"等待 {kind} 决策超时：{path}")

    def _extract(self, job_id: str, video: Path) -> Path:
        frames = self.workspace / "frames" / job_id
        frames.mkdir(parents=True, exist_ok=True)
        if not self._at_least(job_id, "frames_extracted"):
            segment = self._job(job_id).get("segment")
            window = ["-ss", str(segment["start"]), "-t", str(segment["end"] - segment["start"])] if segment else []
            self._run(job_id, "extract", [
                "ffmpeg_runtime.py", "--", "-y", "-i", str(video), *window, "-vf", f"fps={self.source_fps}",
                str(frames / "f_%04d.png"),
            ])
            self._update(job_id, stage="frames_extracted")
        return frames

    def _idle_seam(self, video: Path, frames: Path) -> str | None:
        job_id = "idle"
        preview = self.qa / job_id / "seam-preview.png"
        if not self._at_least(job_id, "seam_approved"):
            frame = 1.0 / max(1, self.source_fps)
            samples = [
                0.0,
                max(0.0, self.duration_seconds - 6 * frame),
                max(0.0, self.duration_seconds - 3 * frame),
                max(0.0, self.duration_seconds - frame),
            ]
            frame_files = sorted(frames.glob("f_*.png"), key=lambda p: int(p.stem[2:]))
            if not frame_files:
                raise PipelineError("idle 接缝预览没有可用原始帧")
            frame_mapping = [
                {"frameId": path.stem, "sequenceIndex": index,
                 "sourceTimeSeconds": (int(path.stem[2:]) - 1) / self.source_fps}
                for index, path in enumerate(frame_files)
            ]
            preview_args = ["make_contact_sheet.py"]
            sample_mapping = []
            for t in samples:
                # Preview the exact extracted frame that the decision will reference.
                target = round(t * self.source_fps) + 1
                selected = min(frame_files, key=lambda p: abs(int(p.stem[2:]) - target))
                mapped = {"requestedTimeSeconds": t, "frameId": selected.stem,
                          "sourceTimeSeconds": (int(selected.stem[2:]) - 1) / self.source_fps}
                sample_mapping.append(mapped)
                preview_args.extend(["--source", f"{selected.stem} / {mapped['sourceTimeSeconds']:.4f}s={selected}"])
            preview_args.extend(["--out", str(preview), "--sheet-columns", "5", "--max-per-source", "1"])
            self._run(job_id, "seam-preview", preview_args)
            context = {"previewPath": str(preview), "framesDir": str(frames),
                       "frameCount": len(frame_files), "sourceFps": self.source_fps,
                       "frameMapping": frame_mapping, "sampleFrameMapping": sample_mapping,
                       "keepRangeSemantics": "原始帧文件标识，闭区间；裁剪不重新编号",
                       "keepTimesOrigin": "source", "sourceFirstFrame": "f_0001"}
            self._update(job_id, seamPreview=str(preview))
            decision = self._wait_decision(job_id, "seam", {"adopt", "redo-video"}, context=context)
            if decision["decision"] == "redo-video":
                raise RedoVideo("idle 接缝审核要求重新生成视频；须确认重拍后执行 retry-as-new")
            keep_range = str(decision.get("keepRange") or "").strip()
            if keep_range:
                self._run(job_id, "seam-prune", [
                    "prune_frames.py", "--frames-dir", str(frames), "--keep-range", keep_range,
                    "--json", str(self.qa / job_id / "seam-prune.json"),
                ])
            self._update(job_id, stage="seam_approved", status="running", seamPreview=str(preview))
            return str(decision.get("keepTimes") or "").strip() or None
        existing = self._read_json(self._decision_path(job_id, "seam"))
        return str(existing.get("keepTimes") or "").strip() or None

    def _drop_generated_lead_frames(self, job_id: str, cutout: Path) -> None:
        candidates = []
        for path in sorted(cutout.glob("*.png")):
            match = re.search(r"(\d+)$", path.stem)
            if match and int(match.group(1)) <= 2:
                candidates.append(path.stem)
        if candidates:
            self._run(job_id, "prune", [
                "prune_frames.py", "--frames-dir", str(cutout), "--drop-frames", ",".join(candidates),
                "--json", str(self.qa / job_id / "prune.json"),
            ])

    def _effective_loop(self, job_id: str, planned_loop: bool) -> bool:
        """A reviewed loop can be deliberately published as a one-shot action."""
        return bool(planned_loop and self._job_state(job_id).get("loopOverride") is not False)

    def _qa_and_approve(
        self,
        job_id: str,
        cutout: Path,
        *,
        check_loop: bool,
        allow_adopt_as_once: bool = False,
    ) -> bool:
        effective_loop = self._effective_loop(job_id, check_loop)
        if not self._at_least(job_id, "qa_ready"):
            inspect_args = [
                "inspect_frames.py", "--input", str(cutout), "--out-dir", str(self.qa), "--batch-id", job_id,
            ]
            if effective_loop:
                inspect_args.append("--check-loop")
            # inspect writes review.json even when it returns 1.  Only an
            # otherwise-clean loop seam may become a deliberate one-shot;
            # transparent-edge and subject errors remain hard failures.
            inspect_code = self._run(job_id, "inspect", inspect_args, allow={0, 1})
            contact = self.qa / job_id / "contact-sheet.png"
            self._run(job_id, "contact-sheet", [
                "make_contact_sheet.py", "--input", str(cutout), "--out", str(contact),
            ])
            review_path = self.qa / job_id / "review.json"
            review = self._read_json(review_path) if review_path.is_file() else {}
            errors = review.get("errors") if isinstance(review.get("errors"), list) else []
            non_loop_errors = [item for item in errors if not str(item).startswith("loop_")]
            loop_failed = isinstance(review.get("loop"), dict) and review["loop"].get("status") == "fail"
            if inspect_code and allow_adopt_as_once and loop_failed and not non_loop_errors:
                context = {
                    "contactSheet": str(contact), "reviewPath": str(review_path), "framesDir": str(cutout),
                    "frameCount": len(list(cutout.glob("*.png"))), "checkLoop": True,
                    "loop": review.get("loop"),
                    "reason": "首尾接缝不合格；可作为一次性动作采用，或重新抠图/重拍",
                }
                decision = self._wait_decision(
                    job_id, "loop-seam", {"adopt-as-once", "redo-cutout", "redo-video"}, context=context,
                )
                if decision["decision"] == "redo-cutout":
                    raise RedoCutout(job_id)
                if decision["decision"] == "redo-video":
                    raise RedoVideo(f"{job_id} 接缝审核要求重新生成视频；须确认重拍后执行 retry-as-new")
                self._update(job_id, loopOverride=False, status="running", error=None, decisionKind=None)
                effective_loop = False
            elif inspect_code:
                raise PipelineError(f"{job_id}/inspect 失败（exit {inspect_code}），见 {self.qa / job_id / 'inspect.log'}")
            self._update(job_id, stage="qa_ready", contactSheet=str(contact))
        if not self._at_least(job_id, "visual_approved"):
            context = {"contactSheet": str(self.qa / job_id / "contact-sheet.png"),
                       "reviewPath": str(self.qa / job_id / "review.json"),
                       "framesDir": str(cutout), "frameCount": len(list(cutout.glob("*.png"))),
                       "checkLoop": effective_loop}
            decision = self._wait_decision(job_id, "visual", {"adopt", "redo-cutout", "redo-video"},
                                           context=context)
            if decision["decision"] == "redo-cutout":
                raise RedoCutout(job_id)
            if decision["decision"] == "redo-video":
                raise RedoVideo(f"{job_id} 视觉审核要求重新生成视频；须确认重拍后执行 retry-as-new")
            self._update(job_id, stage="visual_approved", status="running")
        return effective_loop

    def _resolve_effective_fps(self, job_id: str) -> int:
        target_id = "running_left" if job_id == "running_right" else job_id
        decimate_json = self.qa / target_id / "decimate.json"
        if decimate_json.is_file():
            try:
                data = self._read_json(decimate_json)
                eff = data.get("effective_fps")
                if isinstance(eff, (int, float)) and eff > 0:
                    return max(1, round(eff))
            except Exception:
                pass
        return self.source_fps

    def _encode(self, job_id: str, frames: Path, *, loop: bool) -> Path:
        output = self.workspace / "_build" / f"{job_id}.webp"
        output.parent.mkdir(parents=True, exist_ok=True)
        if not self._at_least(job_id, "encoded"):
            fps = self._resolve_effective_fps(job_id)
            self._run(job_id, "encode", [
                "spritesheet_from_frames.py", "--frames-dir", str(frames),
                "--max-frames-per-row", "8", "--fps", str(fps),
                "--loop", "true" if loop else "false", "-o", str(output),
            ])
            self._update(job_id, stage="encoded", output=str(output), encodedFps=fps)
        return output

    def _run_rembg(self, job_id: str, frames: Path, output: Path) -> None:
        decision_path = self._decision_path(job_id, "rembg")
        decision = self._read_json(decision_path) if decision_path.is_file() else {}
        model = decision.get("model") or self.rembg_model or "isnet-general-use"
        no_matting = decision.get("noAlphaMatting", self.rembg_no_alpha_matting)
        self._update(job_id, cutoutMode="rembg", status="running", error=None, decisionKind=None)
        try:
            with self._rembg_lock:
                if model not in self._ready_models:
                    probe = subprocess.run([
                        self.python, str(self.scripts / "check_deps.py"), "--profile", "rembg",
                        "--current-python", "--model", model, "--load-model", "--json",
                    ], capture_output=True, text=True, encoding="utf-8", timeout=180)
                    try:
                        report = json.loads(probe.stdout)
                    except ValueError:
                        report = {"ok": False, "error": "rembg 预检未返回有效 JSON"}
                    if not isinstance(report, dict):
                        report = {"ok": False, "error": "rembg 预检结果须为对象"}
                    self._write_json_atomic(self.qa / job_id / "rembg-preflight.json", report)
                    if probe.returncode or not report.get("ok"):
                        raise PipelineError("rembg 依赖或缓存模型未就绪；按 rembg-preflight.json 准备环境后恢复")
                    self._ready_models.add(model)
            args = ["rembg_cutout.py", "--frames-dir", str(frames), "--out-dir", str(output), "--model", model]
            if no_matting:
                args.append("--no-alpha-matting")
            self._run(job_id, "rembg", args)
        except PipelineStopped:
            raise
        except (OSError, subprocess.SubprocessError, PipelineError) as exc:
            self._update(job_id, status="needs_rembg", decisionKind="rembg",
                         decisionPath=str(decision_path), decisionWritePath=str(decision_path),
                         decisionContext={"allowedDecisions": ["proceed"], "model": model,
                                          "preflightPath": str(self.qa / job_id / "rembg-preflight.json"),
                                          "framesDir": str(frames), "reason": str(exc)})
            raise PipelineError(str(exc)) from exc
        self._update(job_id, stage="cutout", status="running", decisionKind=None, error=None)

    def _apply_source_quality_decision(self, job_id: str) -> None:
        """Resume a persisted hue-gate decision before retrying chroma."""
        current = self._job_state(job_id)
        if current.get("decisionKind") != "source-quality":
            return
        path = self._decision_path(job_id, "source-quality")
        if not path.is_file():
            raise NeedsDecision(f"等待 source-quality 决策：{path}")
        decision = self._read_json(path).get("decision")
        if decision == "proceed-rembg":
            self._update(job_id, status="running", decisionKind=None, cutoutMode="rembg", error=None)
            return
        if decision == "redo-video":
            raise RedoVideo(f"{job_id} 色偏审核要求重新生成视频；须确认重拍后执行 retry-as-new")
        if decision == "stop":
            raise PipelineStopped("色偏审核要求停止当前流水线")
        raise PipelineError(f"{path} decision 须为：proceed-rembg、redo-video 或 stop")

    def process_source(self, job_id: str) -> dict[str, Any]:
        source = self._job(job_id)
        if source.get("kind") != "planned_action":
            return self.process_job(job_id)
        from action_plan import validate_plan
        plan = validate_plan(source, self.duration_seconds)
        try:
            self._wait_download(job_id)
        except PipelineStopped as exc:
            self._update(job_id, status="stopped", error=str(exc))
            return {"job": job_id, "ok": False, "status": "stopped"}
        except (PipelineError, OSError, ValueError) as exc:
            self._update(job_id, status="failed", error=str(exc))
            return {"job": job_id, "ok": False, "status": "failed", "error": str(exc)}
        self._update(job_id, status="running", sourceTaskId=source.get("task_id"), retryCount=source.get("retry_count", 0))
        results = []
        for segment in plan["segments"]:
            results.append(self.process_job(segment["id"]))
        ok = all(item.get("ok") for item in results)
        if job_id not in plan["action_ids"]:
            status = "complete" if ok else ("stopped" if any(item.get("status") == "stopped" for item in results) else ("needs_video" if any(item.get("needsVideo") for item in results) else "failed"))
            self._update(job_id, stage="complete" if ok else "waiting_download", status=status)
        return {"job": job_id, "ok": ok, "segments": results,
                "needsVideo": any(item.get("needsVideo") for item in results),
                "needsDecision": any(item.get("needsDecision") for item in results),
                "status": "stopped" if any(item.get("status") == "stopped" for item in results) else ("needs_rembg" if any(item.get("status") == "needs_rembg" for item in results) else ("complete" if ok else "failed"))}

    def process_job(self, job_id: str) -> dict[str, Any]:
        for _ in range(16):
            result = self._process_job_once(job_id)
            if not result.pop("retryCutout", False):
                return result
        self._update(job_id, status="failed", error="重新抠图次数过多，请检查参数后恢复")
        return {"job": job_id, "ok": False, "status": "failed"}

    def _process_job_once(self, job_id: str) -> dict[str, Any]:
        try:
            video = self._wait_download(job_id)
            self._bind_source(job_id, video)
            hue_report = self.qa / f"screen-hue-{job_id}.json"
            if not self._at_least(job_id, "hue_checked"):
                if self.is_rembg:
                    self._update(job_id, stage="hue_checked")
                else:
                    code = self._run(job_id, "screen-hue", [
                        "check_screen_hue.py", "--video", str(video),
                        "--screen-color-json", str(self.screen_color_json), "--out", str(hue_report), "--json",
                    ], allow={0, 1})
                    self._update(job_id, stage="hue_checked", hueReport=str(hue_report))
                    if code == 1:
                        report = self._read_json(hue_report) if hue_report.is_file() else {}
                        context = {
                            "hueReport": str(hue_report), "previewPath": str(self.qa / "source-contact-sheet.png"),
                            "reason": report.get("reason") or report.get("error") or "背景色偏门禁未通过",
                            "warnings": report.get("warnings") or [],
                            "recommendedDecision": "redo-video",
                        }
                        decision = self._wait_decision(job_id, "source-quality", {"redo-video", "proceed-rembg", "stop"}, context=context)
                        if decision["decision"] == "redo-video":
                            raise RedoVideo(f"{job_id} 色偏审核要求重新生成视频；须确认重拍后执行 retry-as-new")
                        if decision["decision"] == "stop":
                            raise PipelineStopped("色偏审核要求停止当前流水线")
                        self._update(job_id, status="running", decisionKind=None, cutoutMode="rembg", error=None)
            else:
                self._apply_source_quality_decision(job_id)

            frames = self._extract(job_id, video)
            keep_times = self._idle_seam(video, frames) if job_id == "idle" else None
            decimated = self.workspace / "decimated" / job_id
            decimate_json = self.qa / job_id / "decimate.json"
            if not self._at_least(job_id, "decimated"):
                args = [
                    "adaptive_decimate.py", "--frames-dir", str(frames), "--method", "ssim",
                    "--epsilon", str(self.epsilon), "--min-fps", str(self.min_fps),
                    "--source-fps", str(self.source_fps), "--out-dir", str(decimated), "--json", str(decimate_json),
                ]
                if keep_times:
                    args.extend(["--keep-times", keep_times, "--keep-time-origin", "source"])
                self._run(job_id, "decimate", args)
                self._update(job_id, stage="decimated")

            cutout = self.workspace / "cutout" / job_id
            use_rembg = self.is_rembg or self._job_state(job_id).get("cutoutMode") == "rembg"
            if not self._at_least(job_id, "cutout"):
                if not use_rembg:
                    code = self._run(job_id, "chroma", [
                        "chroma_solve.py", "--frames-dir", str(decimated), "--hue-range", self.hue_arg,
                        "--frame-durations", str(decimate_json), "--grid-out", str(self.qa / job_id / "chroma-grid.png"),
                        "--profile-out", str(self.qa / f"chroma-{job_id}-solved.json"),
                        "--out-dir", str(cutout), "--json",
                    ], allow={0, 1})
                    use_rembg = code == 1
                    if not use_rembg:
                        self._update(job_id, stage="cutout", cutoutMode="chroma")
                if use_rembg:
                    self._run_rembg(job_id, decimated, cutout)
            if not self._at_least(job_id, "pruned"):
                if not use_rembg:
                    self._drop_generated_lead_frames(job_id, cutout)
                self._update(job_id, stage="pruned")
            segment = self._job(job_id).get("segment")
            planned_loop = bool(segment["loop"]) if segment else job_id == "idle"
            effective_loop = self._qa_and_approve(
                job_id, cutout, check_loop=planned_loop,
                allow_adopt_as_once=bool(segment and segment.get("loop")),
            )

            resized = self.workspace / "cutout256" / job_id
            if not self._at_least(job_id, "resized"):
                self._run(job_id, "resize", [
                    "resize_frames.py", "--frames-dir", str(cutout), "--out-dir", str(resized),
                    "--frame-size", str(self.frame_size), "--json", str(self.qa / job_id / "resize.json"),
                ])
                self._update(job_id, stage="resized")
            output = self._encode(job_id, resized, loop=effective_loop)
            if segment and segment.get("kind") == "transition":
                manifest_path = self.workspace / "_build" / f"{job_id}_manifest.json"
                if manifest_path.is_file():
                    encoded = self._read_json(manifest_path)
                    encoded["kind"] = "transition"
                    for row in encoded.get("rows") or []:
                        row["kind"] = "transition"
                    self._write_json_atomic(manifest_path, encoded)

            if job_id == "running_left":
                self._process_running_right(resized)
            self._update(job_id, stage="complete", status="complete", output=str(output))
            return {"job": job_id, "ok": True, "output": str(output)}
        except PipelineStopped as exc:
            self._update(job_id, status="stopped", error=str(exc))
            return {"job": job_id, "ok": False, "status": "stopped"}
        except RedoCutout as exc:
            target = str(exc)
            self._invalidate(target, cutout_only=target != "running_right")
            if target == "running_left":
                self._invalidate("running_right")
            return {"job": job_id, "ok": False, "retryCutout": True}
        except RedoVideo as exc:
            self._update(job_id, status="needs_video", error=str(exc))
            return {"job": job_id, "sourceJob": self._job(job_id).get("sourceJob", job_id), "ok": False, "needsVideo": True, "status": "needs_video", "error": str(exc)}
        except NeedsDecision as exc:
            self._update(job_id, status="needs_decision", error=str(exc))
            return {"job": job_id, "ok": False, "needsDecision": True, "error": str(exc)}
        except (OSError, ValueError, PipelineError, subprocess.SubprocessError) as exc:
            current = self._job_state(job_id)
            status = current.get("status") if current.get("status") in {"needs_rembg", "needs_decision"} else "failed"
            self._update(job_id, status=str(status), error=str(exc))
            return {"job": job_id, "ok": False, "error": str(exc), "status": status}

    def _process_running_right(self, running_left: Path) -> None:
        job_id = "running_right"
        right = self.workspace / "cutout256" / job_id
        if not self._at_least(job_id, "mirrored"):
            self._run(job_id, "mirror", [
                "mirror_frames.py", "--src", str(running_left), "--dst", str(right),
                "--json", str(self.qa / job_id / "mirror.json"),
            ])
            self._update(job_id, stage="mirrored", status="running")
        self._qa_and_approve(job_id, right, check_loop=False)
        output = self._encode(job_id, right, loop=True)
        self._update(job_id, stage="complete", status="complete", output=str(output))

    def source_contact_sheet(self, job_ids: list[str]) -> dict[str, Any]:
        sources: list[tuple[str, Path]] = []
        for job_id in job_ids:
            sources.append((job_id, self._wait_download(job_id)))
        output = self.qa / "source-contact-sheet.png"
        args = ["make_contact_sheet.py"]
        for job_id, path in sources:
            args.extend(["--source", f"{job_id}={path}"])
        args.extend(["--out", str(output), "--max-per-source", "12", "--thumbnail-size", "112"])
        self._run("pipeline", "source-contact-sheet", args)
        return {"ok": True, "sourceContactSheet": str(output)}


def write_decision(jobs_json: Path, job_id: str, kind: str, decision: str, **extra: Any) -> dict[str, Any]:
    if not SAFE_ID.fullmatch(job_id):
        raise ValueError("job id 不合法")
    manifest = Orchestrator._read_json(jobs_json.resolve())
    workspace = Path(manifest.get("workspace") or jobs_json.parent).resolve()
    manifest_ids = {job.get("id") for job in manifest.get("jobs", [])}
    manifest_ids.update(segment["id"] for job in manifest.get("jobs", []) if job.get("kind") == "planned_action" for segment in job.get("segments", []))
    if "running_left" in manifest_ids:
        manifest_ids.add("running_right")
    if job_id not in manifest_ids:
        raise ValueError("未知 job：" + job_id)
    allowed = {
        "seam": {"adopt", "redo-video"}, "loop-seam": {"adopt-as-once", "redo-cutout", "redo-video"},
        "visual": {"adopt", "redo-cutout", "redo-video"},
        "rembg": {"proceed"}, "source-quality": {"redo-video", "proceed-rembg", "stop"},
    }
    if kind not in allowed or decision not in allowed[kind]:
        raise ValueError(f"{kind} decision 须为：{', '.join(sorted(allowed.get(kind, set())))}")
    if kind == "rembg":
        state = Orchestrator._read_json(workspace / "pipeline-state.json")
        if (state.get("jobs", {}).get(job_id) or {}).get("status") != "needs_rembg":
            raise ValueError("该动作当前没有等待 rembg 恢复")
    path = workspace / "qa" / job_id / f"{kind}-decision.json"
    payload = {"decision": decision, "decidedAt": datetime.now(timezone.utc).isoformat(), **extra}
    Orchestrator._write_json_atomic(path, payload)
    return {"ok": True, "path": str(path), **payload}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--jobs", required=True, type=Path)
    run.add_argument("--screen-color-json", required=True, type=Path)
    run.add_argument("--python", default=sys.executable)
    run.add_argument("--poll-seconds", type=float, default=3.0)
    run.add_argument("--stable-seconds", type=float, default=2.0)
    run.add_argument("--decision-timeout", type=float, default=1800.0)
    run.add_argument("--watch-interval", type=float, default=15.0)
    run.add_argument("--watch-timeout", type=float, default=1800.0)
    run.add_argument("--max-parallel", type=int, default=5)
    run.add_argument("--download-timeout", type=float, default=1800)
    run.add_argument("--step-timeout", type=float, default=900)
    run.add_argument("--no-watch", action="store_true", help="jobs 已全部 downloaded 时使用")

    stop = sub.add_parser("stop", help="请求当前 run 在步骤边界停止，不影响下一次续跑")
    stop.add_argument("--jobs", required=True, type=Path)
    status = sub.add_parser("status")
    status.add_argument("--jobs", required=True, type=Path)
    status.add_argument("--wait", action="store_true", help="等待未回答的审核、阻塞状态或完成")
    status.add_argument("--timeout", type=float, default=600)
    status.add_argument("--verbose", action="store_true", help="输出完整状态（排障用；默认仅摘要）")

    pending = sub.add_parser("pending", help="轻量刷新待审核列表与 decisionSnapshot")
    pending.add_argument("--jobs", required=True, type=Path)

    review = sub.add_parser("review", help="生成单一审核包；不会自动放行任何决策")
    review.add_argument("--jobs", required=True, type=Path)

    decision_parser = sub.add_parser("decision")
    decision_parser.add_argument("--jobs", required=True, type=Path)
    decision_parser.add_argument("--job")
    decision_parser.add_argument("--kind", choices=("seam", "loop-seam", "visual", "rembg", "source-quality"))
    decision_parser.add_argument("--all-pending-visual", action="store_true")
    decision_parser.add_argument("--snapshot", help="status 的 decisionSnapshot，防止批量放行未检视的新动作")
    decision_parser.add_argument("--model", choices=("isnet-general-use", "u2net", "isnet-anime"))
    decision_parser.add_argument("--no-alpha-matting", action="store_true", default=None)
    decision_parser.add_argument("--decision", required=True)
    decision_parser.add_argument("--keep-range", default="")
    decision_parser.add_argument("--keep-times", default="")
    decision_parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    try:
        if args.command == "stop":
            workspace = workspace_for(args.jobs)
            state = Orchestrator._read_json(workspace / "pipeline-state.json")
            if state.get("runStatus") != "running" or not state.get("runId"):
                raise ValueError("当前没有可停止的运行记录")
            Orchestrator._write_json_atomic(workspace / "pipeline-stop.json", {"runId": state["runId"]})
            print(json.dumps({"ok": True, "stopRequested": True, "hint": "当前步骤结束或超时后停止；用 status 检查"}, ensure_ascii=False))
            return 0
        if args.command == "status":
            report = pipeline_status(args.jobs, wait=args.wait, timeout=args.timeout)
            print(json.dumps(report if args.verbose else compact_status(report), ensure_ascii=False))
            return 1 if report.get("ok") is False else 0
        if args.command == "pending":
            report = compact_status(pipeline_status(args.jobs))
            print(json.dumps(report, ensure_ascii=False))
            return 1 if report.get("ok") is False else 0
        if args.command == "review":
            print(json.dumps(build_review_bundle(args.jobs), ensure_ascii=False))
            return 0
        if args.command == "decision":
            if args.all_pending_visual:
                if args.job or args.kind or args.model or args.no_alpha_matting:
                    raise ValueError("批量视觉决策不能同时指定 job/kind/model")
                if args.decision != "adopt":
                    raise ValueError("批量视觉决策仅支持 adopt；必须先目视所有待审核预览")
                state = pipeline_status(args.jobs)
                if not args.snapshot or args.snapshot != state["decisionSnapshot"]:
                    raise ValueError("须传入已目视审核快照的 --snapshot；待审核列表已变时请重新查看 status 和预览")
                pending = [item for item in state["pendingDecisions"] if item["kind"] == "visual"]
                if not pending:
                    raise ValueError("没有待放行的视觉决策")
                report = {"ok": True, "decisions": [write_decision(args.jobs, item["job"], "visual", "adopt", notes=args.notes) for item in pending]}
            else:
                if args.snapshot:
                    raise ValueError("--snapshot 仅用于批量视觉决策")
                if not args.job or not args.kind:
                    raise ValueError("逐条决策必须指定 --job 和 --kind")
                options = {"keepRange": args.keep_range, "keepTimes": args.keep_times, "notes": args.notes}
                if args.model:
                    if args.kind != "rembg":
                        raise ValueError("--model 仅用于 rembg 恢复")
                    options["model"] = args.model
                if args.no_alpha_matting is not None:
                    if args.kind != "rembg":
                        raise ValueError("--no-alpha-matting 仅用于 rembg 恢复")
                    options["noAlphaMatting"] = args.no_alpha_matting
                report = write_decision(args.jobs, args.job, args.kind, args.decision, **options)
            print(json.dumps(report, ensure_ascii=False))
            return 0
        if not Path(args.python).is_absolute():
            raise ValueError("--python 须为预检返回的解释器绝对路径")
        with RunLock(workspace_for(args.jobs)):
            return run_pipeline(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2


def run_pipeline(args: argparse.Namespace) -> int:
    orchestrator = Orchestrator(
        args.jobs, args.screen_color_json, python=args.python,
        poll_seconds=args.poll_seconds, stable_seconds=args.stable_seconds,
        decision_timeout=args.decision_timeout,
        download_timeout=args.download_timeout, step_timeout=args.step_timeout,
    )
    orchestrator._runtime("running", ownerPid=os.getpid(), python=args.python, runId=orchestrator.run_id)
    manifest = orchestrator._read_json(orchestrator.jobs_json)
    job_ids = [str(job["id"]) for job in manifest.get("jobs") or []]
    watch_process = None
    watch_log = None
    results: list[dict[str, Any]] = []
    preview_result: dict[str, Any] = {"ok": False}
    try:
        if not args.no_watch and any((job.get("status") != "downloaded") for job in manifest.get("jobs") or []):
            watch_path = orchestrator.qa / "pipeline" / "watch.log"
            watch_path.parent.mkdir(parents=True, exist_ok=True)
            watch_log = watch_path.open("a", encoding="utf-8")
            watch_process = subprocess.Popen([
                args.python, "-u", str(orchestrator.scripts / "video_jobs.py"), "watch", "--jobs", str(orchestrator.jobs_json),
                "--interval", str(args.watch_interval), "--timeout", str(args.watch_timeout),
            ], stdout=watch_log, stderr=subprocess.STDOUT, text=True,
               env=dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8"))
            orchestrator._watch_exit_code = watch_process.poll

        with ThreadPoolExecutor(max_workers=max(1, args.max_parallel) + 1) as pool:
            futures = [pool.submit(orchestrator.process_source, job_id) for job_id in job_ids]
            preview = pool.submit(orchestrator.source_contact_sheet, job_ids)
            for future in as_completed(futures):
                results.append(future.result())
            try:
                preview_result = preview.result()
            except Exception as exc:
                preview_result = {"ok": False, "error": str(exc)}
    except BaseException:
        orchestrator._runtime("failed", ownerPid=None)
        raise
    finally:
        if watch_process and watch_process.poll() is None:
            watch_process.terminate()
            try:
                watch_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                watch_process.kill()
                watch_process.wait()
        if watch_log:
            watch_log.close()
        if orchestrator._read_json(orchestrator.state_path).get("runStatus") != "failed":
            orchestrator._runtime("stopped", ownerPid=None)

    report = {
        "ok": all(item.get("ok") for item in results) and preview_result.get("ok", False),
        "state": str(orchestrator.state_path),
        "results": sorted(results, key=lambda item: item["job"]),
        "preview": preview_result,
    }
    if not report["ok"] and not any(item.get("status") in {"needs_rembg", "stopped"} or item.get("needsDecision") or item.get("needsVideo") for item in results):
        orchestrator._runtime("failed", ownerPid=None)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
