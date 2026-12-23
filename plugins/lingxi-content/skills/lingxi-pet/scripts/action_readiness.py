#!/usr/bin/env python3
"""
检查 pet.patch.json / runtime pet.json 的 actions 是否满足「默认六态 + 可选扩展态」门禁，再生成 sequences。

默认动作（无人描述时也须完成）：
  - idle / working：各自一条 4 秒 source video
  - running_left：4 秒源视频；running_right 由其水平镜像
  - happy / fail：各自一条 4 秒 source video，一次性播放后回 idle
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# 默认五条源视频对应的六个原子动作。默认流程不再生成 idle 往返 transition。
DEFAULT_BATCH_ATOMICS = (
    "idle",
    "working",
    "happy",
    "fail",
    "running_left",
    "running_right",
)

# Codex 素材别名：六态中 happy/fail 缺省时可回退对应 Codex 原子（jumping/failed）
DEFAULT_ATOMIC_ALIASES = {
    "happy": ("jumping",),
    "fail": ("failed",),
}
MEDIA_KEYS = ("spritesheet", "video", "videoHevc")
MIN_ACTION_FRAMES = 2


@dataclass
class ReadinessResult:
    ready: bool
    home: str
    missing_atomics: list[str] = field(default_factory=list)
    missing_transitions: list[str] = field(default_factory=list)
    extra_missing_atomics: list[str] = field(default_factory=list)
    extra_missing_transitions: list[str] = field(default_factory=list)
    missing_media: list[str] = field(default_factory=list)
    invalid_frame_counts: list[str] = field(default_factory=list)
    invalid_render_fields: list[str] = field(default_factory=list)
    missing_media_files: list[str] = field(default_factory=list)

    def message(self) -> str:
        lines = [f"defaultActivity={self.home!r}"]
        if self.missing_atomics:
            lines.append(f"缺 atomic: {', '.join(self.missing_atomics)}")
        if self.missing_transitions:
            lines.append(f"缺 transition: {', '.join(self.missing_transitions)}")
        if self.extra_missing_atomics:
            lines.append(f"缺扩展 atomic: {', '.join(self.extra_missing_atomics)}")
        if self.extra_missing_transitions:
            lines.append(f"缺扩展 transition: {', '.join(self.extra_missing_transitions)}")
        if self.missing_media:
            lines.append(f"缺动作媒体引用: {', '.join(self.missing_media)}")
        if self.invalid_frame_counts:
            lines.append(
                f"动作帧数不足（至少 {MIN_ACTION_FRAMES} 帧）: "
                f"{', '.join(self.invalid_frame_counts)}"
            )
        if self.invalid_render_fields:
            lines.append(f"动作渲染字段非法: {', '.join(self.invalid_render_fields)}")
        if self.missing_media_files:
            lines.append(f"动作媒体文件缺失或为空: {', '.join(self.missing_media_files)}")
        if self.ready:
            lines.append("actions 已齐，可生成 sequences。")
        else:
            lines.append("actions 未齐，请继续 merge 素材批次后再生成 sequences。")
        return "\n".join(lines)


def _actions(pet: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    actions = pet.get("actions", {})
    return actions.get("atomic", {}), actions.get("transition", {})


def transitions_for_roundtrip(home: str, atomic_id: str) -> tuple[str, str]:
    return f"{home}_to_{atomic_id}", f"{atomic_id}_to_{home}"


def _required_action_entries(
    pet: dict[str, Any],
    *,
    extra_roundtrip_atomics: list[str] | None,
    skip_default_batch: bool,
) -> list[tuple[str, str, dict[str, Any] | None]]:
    """列出创建自定义宠必须实际可播放的 action。"""
    home = str(pet.get("defaultActivity") or "idle")
    atomics, transitions = _actions(pet)
    required: list[tuple[str, str, dict[str, Any] | None]] = []

    if not skip_default_batch:
        required.extend(
            ("atomic", aid, atomics.get(aid) if isinstance(atomics.get(aid), dict) else None)
            for aid in DEFAULT_BATCH_ATOMICS
        )
    for aid in extra_roundtrip_atomics or []:
        if aid in DEFAULT_BATCH_ATOMICS:
            continue
        required.append(
            ("atomic", aid, atomics.get(aid) if isinstance(atomics.get(aid), dict) else None)
        )
        enter_id, leave_id = transitions_for_roundtrip(home, aid)
        required.extend(
            (
                ("transition", enter_id, transitions.get(enter_id)
                 if isinstance(transitions.get(enter_id), dict) else None),
                ("transition", leave_id, transitions.get(leave_id)
                 if isinstance(transitions.get(leave_id), dict) else None),
            )
        )
    return required


def _validate_action_media(
    result: ReadinessResult,
    action_id: str,
    entry: dict[str, Any] | None,
    *,
    media_root: Path | None,
) -> None:
    """动作不仅要有 id，还必须引用可用且多帧的媒体。"""
    if not isinstance(entry, dict):
        return

    refs = [
        entry.get(key)
        for key in MEDIA_KEYS
        if isinstance(entry.get(key), str) and entry[key].strip()
    ]
    if not refs:
        result.missing_media.append(action_id)
        return

    frames = entry.get("frames")
    if not isinstance(frames, int) or isinstance(frames, bool) or frames < MIN_ACTION_FRAMES:
        result.invalid_frame_counts.append(action_id)

    for field_name in ("columns", "cellWidth", "cellHeight"):
        value = entry.get(field_name)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
        ):
            result.invalid_render_fields.append(f"{action_id}:{field_name}")
    fps = entry.get("fps")
    if fps is not None and (
        isinstance(fps, bool) or not isinstance(fps, (int, float)) or fps <= 0
    ):
        result.invalid_render_fields.append(f"{action_id}:fps")
    row = entry.get("row")
    if row is not None and (isinstance(row, bool) or not isinstance(row, int) or row < 0):
        result.invalid_render_fields.append(f"{action_id}:row")
    if "loop" in entry and not isinstance(entry["loop"], bool):
        result.invalid_render_fields.append(f"{action_id}:loop")

    if media_root is None:
        return
    try:
        root = media_root.resolve(strict=True)
    except OSError:
        result.missing_media_files.extend(f"{action_id}:{ref}" for ref in refs)
        return

    for ref in refs:
        candidate = root / ref
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError):
            result.missing_media_files.append(f"{action_id}:{ref}")
            continue
        if not resolved.is_file() or resolved.stat().st_size <= 0:
            result.missing_media_files.append(f"{action_id}:{ref}")


def check_actions_ready(
    pet: dict[str, Any],
    *,
    extra_roundtrip_atomics: list[str] | None = None,
    skip_default_batch: bool = False,
    media_root: Path | None = None,
) -> ReadinessResult:
    """
    检查是否可进入 sequences 阶段。

    extra_roundtrip_atomics: 用户额外要求的状态（须有三段往返边，如 sleep）
    skip_default_batch: 仅检查扩展态（极少用）
    """
    home = pet.get("defaultActivity", "idle")
    atomics, transitions = _actions(pet)
    result = ReadinessResult(ready=True, home=home)

    if not skip_default_batch:
        for aid in DEFAULT_BATCH_ATOMICS:
            aliases = DEFAULT_ATOMIC_ALIASES.get(aid, ())
            if not any(c in atomics for c in (aid, *aliases)):
                result.missing_atomics.append(aid)
    for aid in extra_roundtrip_atomics or []:
        if aid in DEFAULT_BATCH_ATOMICS:
            continue
        if aid not in atomics:
            result.extra_missing_atomics.append(aid)
        enter_id, leave_id = transitions_for_roundtrip(home, aid)
        if enter_id not in transitions:
            result.extra_missing_transitions.append(enter_id)
        if leave_id not in transitions:
            result.extra_missing_transitions.append(leave_id)

    for _kind, action_id, entry in _required_action_entries(
        pet,
        extra_roundtrip_atomics=extra_roundtrip_atomics,
        skip_default_batch=skip_default_batch,
    ):
        _validate_action_media(result, action_id, entry, media_root=media_root)

    result.ready = not (
        result.missing_atomics
        or result.missing_transitions
        or result.extra_missing_atomics
        or result.extra_missing_transitions
        or result.missing_media
        or result.invalid_frame_counts
        or result.invalid_render_fields
        or result.missing_media_files
    )
    return result


def main() -> None:
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description="检查 pet.patch.json actions 是否可生成 sequences")
    parser.add_argument("--pet", type=Path, required=True)
    parser.add_argument(
        "--media-root",
        type=Path,
        default=None,
        help="动作媒体根目录；提供后校验 spritesheet/video/videoHevc 均存在、非空且不越界",
    )
    parser.add_argument(
        "--extra",
        nargs="*",
        default=[],
        metavar="ATOMIC",
        help="用户额外要求的状态 id（须含往返 transition）",
    )
    parser.add_argument("--quiet", action="store_true", help="仅 exit code，不打印")
    parser.add_argument(
        "--overlay",
        type=Path,
        default=None,
        metavar="OFFICIAL_PET_JSON",
        help=(
            "官方叠加宠模式：提供 official pet.json 作为底座，与 user patch 合并"
            "（patch 优先）后再检查六态齐备性；user 增量动作另行校验媒体与渲染字段，"
            "official 动作媒体不校验（引用根目录语义不同）"
        ),
    )
    args = parser.parse_args()

    pet = json.loads(args.pet.read_text(encoding="utf-8"))
    if args.overlay is not None:
        official = json.loads(args.overlay.read_text(encoding="utf-8"))
        o_actions = official.get("actions") or {}
        p_actions = pet.get("actions") or {}
        o_atomic = o_actions.get("atomic") or {}
        o_trans = o_actions.get("transition") or {}
        m_atomic = {**o_atomic, **(p_actions.get("atomic") or {})}
        m_trans = {**o_trans, **(p_actions.get("transition") or {})}
        home = (
            pet.get("defaultActivity")
            or official.get("defaultActivity")
            or "idle"
        )
        result = ReadinessResult(ready=True, home=home)
        if not args.quiet:
            print(f"overlay 底座: {args.overlay}")
        # 底座齐备性（合并视角验证）：official 自带动作合并后必须仍为合法条目，
        # 防 patch 以 null/非 dict 覆盖破坏底座；不按新建宠标准六态检查
        # （官方底座动作集各不相同，如金小萌以 walk 系代替 running 系）
        result.missing_atomics.extend(
            a for a, e in o_atomic.items() if not isinstance(m_atomic.get(a), dict)
        )
        result.missing_transitions.extend(
            t for t, e in o_trans.items() if not isinstance(m_trans.get(t), dict)
        )
        # 用户显式 --extra 的往返检查（基于合并集）
        for aid in args.extra or []:
            if aid in DEFAULT_BATCH_ATOMICS:
                continue
            if aid not in m_atomic:
                result.extra_missing_atomics.append(aid)
            enter_id, leave_id = transitions_for_roundtrip(home, aid)
            if enter_id not in m_trans:
                result.extra_missing_transitions.append(enter_id)
            if leave_id not in m_trans:
                result.extra_missing_transitions.append(leave_id)
        # user 增量动作（official 没有的）单独校验媒体与渲染字段
        for aid, entry in list((p_actions.get("atomic") or {}).items()) + list(
            (p_actions.get("transition") or {}).items()
        ):
            if aid in o_atomic or aid in o_trans:
                continue
            _validate_action_media(
                result,
                aid,
                entry if isinstance(entry, dict) else None,
                media_root=args.media_root,
            )
        result.ready = not (
            result.missing_atomics
            or result.missing_transitions
            or result.extra_missing_atomics
            or result.extra_missing_transitions
            or result.missing_media
            or result.invalid_frame_counts
            or result.invalid_render_fields
            or result.missing_media_files
        )
    else:
        result = check_actions_ready(
            pet,
            extra_roundtrip_atomics=args.extra,
            media_root=args.media_root,
        )
    if not args.quiet:
        print(result.message())
    raise SystemExit(0 if result.ready else 1)


if __name__ == "__main__":
    main()
