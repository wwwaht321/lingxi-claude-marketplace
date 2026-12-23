#!/usr/bin/env python3
"""
开跑脚手架（草案）
================
在会话工作区创建一批素材任务目录 + jobs.json，避免 Agent 手建散乱路径。
jobs.json 同时是异步视频任务的可恢复状态表：由 video_jobs.py 回写 task_id、
远端状态和唯一可信的 local_path。
不写 user/；仅准备 workspace。落盘仍走 merge_patch / 白名单。

先用 ``video.sh capabilities`` 确定本次实际可提交的时长和尺寸，再把它们
传给本脚本。默认计划是五条独立的 4 秒 / 480p source video；若服务只能接受
其它时长，五条都使用同一个实际获准时长，不再把多个动作切进同一视频。

用法：
  python prepare_pet_run.py --workspace D:/tmp/pet-run --pet-id my-cat
  python prepare_pet_run.py --workspace D:/tmp/pet-run --pet-id my-cat --duration 6 --size 720p
  python prepare_pet_run.py --workspace D:/tmp/pet-run --pet-id my-cat --batches idle,working
  python prepare_pet_run.py --workspace D:/tmp/pet-run --pet-id san-hua --mode gap --batches dance
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CREATE_BATCHES = ("idle", "working", "running_left", "happy", "fail")
DEFAULT_SOURCE_DURATION_SECONDS = 4.0
DEFAULT_SOURCE_SIZE = "480p"

def default_source_specs(duration_seconds: float) -> dict[str, dict]:
    """Build the five independent default source jobs for the accepted duration."""
    # running_right is a horizontal mirror of the left run and never consumes an
    # additional source video.
    return {
        "idle": {
            "kind": "single_action",
            "segments": [{"id": "idle", "start": 0.0, "end": duration_seconds, "loop": True}],
            "action_ids": ["idle"],
            "check_loop": ["idle"],
        },
        "working": {
            "kind": "single_action",
            "segments": [{"id": "working", "start": 0.0, "end": duration_seconds, "loop": True}],
            "action_ids": ["working"],
            "check_loop": [],
        },
        "running_left": {
            "kind": "single_action",
            "segments": [
                {"id": "running_left", "start": 0.0, "end": duration_seconds, "loop": True},
            ],
            "action_ids": ["running_left", "running_right"],
            "derived_actions": {
                "running_right": {
                    "source": "running_left",
                    "transform": "mirror_horizontal",
                    "verify": ["direction", "frame_count", "alpha"],
                },
            },
            "check_loop": [],
        },
        "happy": {
            "kind": "single_action",
            "segments": [{"id": "happy", "start": 0.0, "end": duration_seconds, "loop": False}],
            "action_ids": ["happy"],
            "check_loop": [],
        },
        "fail": {
            "kind": "single_action",
            "segments": [{"id": "fail", "start": 0.0, "end": duration_seconds, "loop": False}],
            "action_ids": ["fail"],
            "check_loop": [],
        },
    }


def _batch_spec(batch_id: str, *, duration_seconds: float) -> dict:
    source_specs = default_source_specs(duration_seconds)
    if batch_id in source_specs:
        return {"id": batch_id, **source_specs[batch_id]}

    # 用户补拍的非默认动作仍按独立循环片段准备；是否需要往返 transition
    # 由其场景的编排决定，不能把旧的默认三段模型强加到所有动作上。
    return {
        "id": batch_id,
        "kind": "single_action",
        "segments": [{"id": batch_id, "start": 0.0, "end": duration_seconds, "loop": True}],
        "action_ids": [batch_id],
        "check_loop": [],
    }


def prepare_pet_run(
    workspace: Path,
    *,
    pet_id: str,
    batches: list[str],
    mode: str,
    duration_seconds: float = DEFAULT_SOURCE_DURATION_SECONDS,
    size: str = DEFAULT_SOURCE_SIZE,
    ratio: str = "1:1",
    action_plans: dict | None = None,
    reference: Path | None = None,
) -> dict:
    if duration_seconds <= 0:
        raise ValueError("duration_seconds 必须大于 0")
    if not size.strip():
        raise ValueError("size 不能为空")
    if not ratio.strip():
        raise ValueError("ratio 不能为空")
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", bid) for bid in batches):
        raise ValueError("source job id 无效")
    if len(batches) != len(set(batches)):
        raise ValueError("source job id 不能重复")
    if action_plans is not None:
        from action_plan import validate_plan
        if isinstance(action_plans, dict) and set(action_plans) & set(DEFAULT_CREATE_BATCHES):
            raise ValueError("扩展计划需使用独立 source id；默认五态通过角色档案定制")
        if not isinstance(action_plans, dict) or set(action_plans) - set(batches):
            raise ValueError("动作计划须以本次 source job id 为键")
        occupied = set()
        for bid in batches:
            spec = validate_plan(action_plans[bid], duration_seconds) if bid in action_plans else _batch_spec(bid, duration_seconds=duration_seconds)
            for action in spec["action_ids"]:
                if action in occupied or (action in batches and action != bid):
                    raise ValueError("动作 id 与其他任务冲突：" + action)
                occupied.add(action)
    workspace.mkdir(parents=True, exist_ok=True)
    qa = workspace / "qa"
    build = workspace / "_build"
    video = workspace / "video"
    gif = workspace / "gif"
    requests = workspace / "requests"
    for d in (qa, build, video, gif, requests):
        d.mkdir(parents=True, exist_ok=True)
    profile_path = qa / "character-profile.json"
    if reference is not None and not profile_path.exists():
        from character_profile import write_template
        reference = reference.expanduser().resolve(strict=True)
        if not reference.is_file():
            raise ValueError("reference 不是普通文件")
        write_template(profile_path, reference)

    jobs = []
    for bid in batches:
        spec = _batch_spec(bid, duration_seconds=duration_seconds)
        if action_plans and bid in action_plans:
            from action_plan import validate_plan
            spec = {**spec, **validate_plan(action_plans[bid], duration_seconds), "id": bid, "kind": "planned_action"}
        batch_dir = workspace / "batches" / bid
        batch_dir.mkdir(parents=True, exist_ok=True)
        (batch_dir / "decoded").mkdir(exist_ok=True)
        jobs.append(
            {
                **spec,
                "paths": {
                    "batch_dir": str(batch_dir),
                    "request": str(requests / f"{bid}.json"),
                    "video": str(video / f"{bid}.mp4"),
                    "gif_glob": str(gif / f"{bid}_*.gif"),
                    "build": str(build / bid),
                    "qa_review": str(qa / bid / "review.json"),
                    "contact_sheet": str(qa / bid / "contact-sheet.png"),
                    "source_preview": str(qa / bid / "source-contact-sheet.png"),
                    "cut_preview": str(qa / bid / "cut-preview.png"),
                    "chroma_profile": str(qa / bid / "chroma-profile.json"),
                },
                "status": "pending",
                "task_id": None,
                "remote_status": None,
                "local_path": None,
                "local_paths": [],
                "download_status": None,
                "submitted_at": None,
                "last_queried_at": None,
                "last_error": None,
                "retry_count": 0,
                "history": [],
            }
        )

    manifest = {
        "version": 3,
        "draft": True,
        "mode": mode,
        "pet_id": pet_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace.resolve()),
        "note": "中间产物仅在本 workspace；成品 webp + patch 再写入 accounts/.../user/",
        "video_plan": {
            "source_requests": len(batches),
            "duration_seconds": duration_seconds,
            "size": size,
            "ratio": ratio,
            "default_source_jobs": list(DEFAULT_CREATE_BATCHES),
        },
        "qa": {
            "rubric": "references/shared/qa-rubric.md",
            "inspect": "scripts/inspect_frames.py",
            "contact_sheet": "scripts/make_contact_sheet.py",
            "source_contact_sheet": str(qa / "source-contact-sheet.png"),
            "note": "先展示五条 source 合并预览；idle 可为首尾生成低清 seam_preview。自动色键 profile 必须保留在各批 qa 目录。",
        },
        "jobs": jobs,
    }
    out = workspace / "jobs.json"
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description="Prepare lingxi-pet workspace run scaffold")
    ap.add_argument("--workspace", required=True, help="会话工作区目录（非 user/）")
    ap.add_argument("--pet-id", required=True)
    ap.add_argument(
        "--mode",
        choices=("create-custom", "gap", "import"),
        default="create-custom",
    )
    ap.add_argument(
        "--duration",
        type=float,
        default=DEFAULT_SOURCE_DURATION_SECONDS,
        help="capabilities 确认后的每条 source video 时长，默认 4",
    )
    ap.add_argument(
        "--size",
        default=DEFAULT_SOURCE_SIZE,
        help="capabilities 确认后的 source video 尺寸，默认 480p",
    )
    ap.add_argument(
        "--batches",
        default=",".join(DEFAULT_CREATE_BATCHES),
        help="逗号分隔源视频 job id，默认 idle,working,running_left,happy,fail",
    )
    ap.add_argument("--ratio", default="1:1", help="capabilities 确认后的比例，默认 1:1")
    ap.add_argument("--plan-json", type=Path, help="以 source job id 为键的扩展动作时间轴计划")
    ap.add_argument("--reference", type=Path, help="已 adopt 的基准图；提供时同时生成角色档案模板")
    args = ap.parse_args()
    batches = [b.strip() for b in args.batches.split(",") if b.strip()]
    if not batches:
        raise SystemExit("batches 为空")

    manifest = prepare_pet_run(
        Path(args.workspace),
        pet_id=args.pet_id,
        batches=batches,
        mode=args.mode,
        duration_seconds=args.duration,
        size=args.size,
        ratio=args.ratio,
        action_plans=json.loads(args.plan_json.read_text(encoding="utf-8")) if args.plan_json else None,
        reference=args.reference,
    )
    print(json.dumps({"jobs_json": str(Path(args.workspace) / "jobs.json"), "batches": batches, "mode": args.mode, "duration": args.duration, "size": args.size}, ensure_ascii=False))
    print(f"jobs={len(manifest['jobs'])} workspace={manifest['workspace']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
