#!/usr/bin/env python3
"""动作稳定 ID 与中文界面显示名的映射、角色档案六态拟人回退与命名硬门禁。"""

from __future__ import annotations

from typing import Any

from character_profile import effective_forbidden_words


DEFAULT_ACTION_LABELS = {
    "idle": "待机",
    "working": "工作",
    "fail": "失败",
    "happy": "开心",
    "run_left": "向左跑",
    "run_right": "向右跑",
    "running_left": "向左跑",
    "running_right": "向右跑",
    "walk_left": "向左走",
    "walk_right": "向右走",
    "idle_to_working": "开始工作",
    "working_to_idle": "结束工作",
    "idle_to_fail": "变得难过",
    "fail_to_idle": "恢复待机",
    "idle_to_happy": "变得开心",
    "happy_to_idle": "恢复待机",
}

# 六态动作体系（idle 仅进入 actions.atomic 文案与门禁；交互面板组合保持 5 项，不生成 idle_play）
SIX_STATE_ACTION_KEYS = (
    "idle",
    "working",
    "happy",
    "fail",
    "running_left",
    "running_right",
)

SIX_STATE_ALIASES: dict[str, tuple[str, ...]] = {
    "idle": ("idle",),
    "working": ("working",),
    "happy": ("happy", "jumping"),
    "fail": ("fail", "failed"),
    "running_left": ("running_left", "run_left", "walk_left"),
    "running_right": ("running_right", "run_right", "walk_right"),
}

# 交互面板 5 个默认组合（不含 idle_play）
PANEL_SEQUENCE_STATES: dict[str, str] = {
    "working_play": "working",
    "happy_play": "happy",
    "fail_play": "fail",
    "run_left_play": "running_left",
    "run_right_play": "running_right",
}

BARE_ACTION_LABELS = frozenset({
    "待机",
    "工作",
    "开心",
    "失败",
    "向左跑",
    "向右跑",
    "向左走",
    "向右走",
    "向屏幕左边跑",
    "向屏幕右边跑",
    "idle",
    "working",
    "happy",
    "fail",
    "jumping",
    "failed",
    "running_left",
    "running_right",
    "run_left",
    "run_right",
    "walk_left",
    "walk_right",
})

_ARCHETYPE_FALLBACK_LABELS: dict[str, dict[str, str]] = {
    "floating": {
        "idle": "轻轻飘着",
        "working": "聚光思考",
        "happy": "飘起来乐",
        "fail": "泄气下沉",
        "running_left": "向左飘呀",
        "running_right": "向右飘呀",
    },
    "rolling": {
        "idle": "圆圆发呆",
        "working": "认真转圈",
        "happy": "Q弹蹦跶",
        "fail": "扁成一团",
        "running_left": "向左滚呀",
        "running_right": "向右滚呀",
    },
    "human": {
        "idle": "发会儿呆",
        "working": "埋头干活",
        "happy": "开心比耶",
        "fail": "扶额叹气",
        "running_left": "向左溜达",
        "running_right": "向右溜达",
    },
    "legged": {
        "idle": "乖乖发呆",
        "working": "认真干活",
        "happy": "开心蹦跶",
        "fail": "委屈耷拉",
        "running_left": "向左小窜",
        "running_right": "向右小窜",
    },
}

_SAFE_NEUTRAL_FALLBACK: dict[str, str] = {
    "idle": "悄悄摸鱼",
    "working": "专心忙活",
    "happy": "乐呵蹦跶",
    "fail": "小小沮丧",
    "running_left": "往左溜呀",
    "running_right": "往右溜呀",
}

_FLOATING_HINTS = ("floating", "飘", "浮", "幽灵", "灵魂", "云", "星", "光球", "ghost", "spirit", "cloud", "orb")
_ROLLING_HINTS = ("rolling", "滚", "球体", "几何", "团子", "食物", "果冻", "布丁", "丸子", "蛋糕", "ball", "sphere", "cube", "food", "pudding", "mochi")
_HUMAN_HINTS = ("human", "溜达", "踱步", "真人", "人类", "程序员", "打工人", "学者", "女孩", "男孩", "人物", "person", "engineer", "humanoid")


def canonical_six_state(action_id: str) -> str | None:
    """将动作 ID（含别名）归一化到六态之一。"""
    for state, aliases in SIX_STATE_ALIASES.items():
        if action_id in aliases:
            return state
    return None


def is_bare_action_label(action_id: str, label: Any) -> bool:
    """判断动作显示名是否为空、原始 ID 或裸状态词。"""
    if not isinstance(label, str) or not label.strip():
        return True
    cleaned = label.strip()
    return cleaned == action_id or cleaned in BARE_ACTION_LABELS


def infer_locomotion_style(profile: dict[str, Any] | None) -> str:
    """根据角色档案推断移动/动作词库档位：floating / rolling / human / legged。"""
    if not isinstance(profile, dict):
        return "legged"
    persona = profile.get("persona") if isinstance(profile.get("persona"), dict) else {}
    explicit = str(persona.get("locomotion_style") or "").strip().lower()
    if explicit in _ARCHETYPE_FALLBACK_LABELS:
        return explicit

    blob_parts = [
        explicit,
        str(persona.get("species_or_material") or ""),
        str(profile.get("behavior_mode") or ""),
        str(profile.get("description") or ""),
    ]
    blob_raw = " ".join(blob_parts)
    blob_lower = blob_raw.lower()

    if any(h in blob_raw or h in blob_lower for h in _FLOATING_HINTS):
        return "floating"
    if any(h in blob_raw or h in blob_lower for h in _ROLLING_HINTS):
        return "rolling"
    if profile.get("behavior_mode") == "humanoid" or any(
        h in blob_raw or h in blob_lower for h in _HUMAN_HINTS
    ):
        return "human"
    return "legged"


def validate_action_name(
    action_id: str,
    name: Any,
    *,
    profile: dict[str, Any] | None = None,
) -> list[str]:
    """校验单条动作/组合显示名是否通过角色拟人命名门禁。"""
    errors: list[str] = []
    if not isinstance(name, str) or not name.strip():
        return ["动作名称不能为空"]
    text = name.strip()

    if text == action_id or text in BARE_ACTION_LABELS:
        errors.append(f"{text!r} 命中裸状态词或原始 ID，请改为贴合角色设定的拟人动作名")

    if "一下" in text:
        errors.append(f"{text!r} 禁止包含「一下」")

    if text.endswith("中"):
        errors.append(f"{text!r} 禁止以「中」结尾")

    for word in effective_forbidden_words(profile):
        if word in ("一下", "中"):
            continue
        if word in text:
            errors.append(f"{text!r} 包含角色档案禁词/冲突器官词「{word}」")

    return errors


def persona_fallback_label(
    action_id: str,
    profile: dict[str, Any] | None = None,
) -> str:
    """从角色档案派生六态拟人显示名（优先采用档案显式 action_names，其次按物种/材质回退）。"""
    canonical = canonical_six_state(action_id)
    if canonical is None:
        return DEFAULT_ACTION_LABELS.get(action_id, action_id)

    if isinstance(profile, dict):
        persona = profile.get("persona")
        if isinstance(persona, dict):
            action_names = persona.get("action_names")
            if isinstance(action_names, dict):
                for key in (action_id, canonical, *SIX_STATE_ALIASES[canonical]):
                    raw = action_names.get(key)
                    if isinstance(raw, str) and raw.strip():
                        cleaned = raw.strip()
                        if not validate_action_name(action_id, cleaned, profile=profile):
                            return cleaned

    archetype = infer_locomotion_style(profile)
    candidate = _ARCHETYPE_FALLBACK_LABELS[archetype][canonical]
    if not validate_action_name(action_id, candidate, profile=profile):
        return candidate
    return _SAFE_NEUTRAL_FALLBACK[canonical]


def display_name_for_action(
    action_id: str,
    supplied: object = None,
    *,
    profile: dict[str, Any] | None = None,
) -> str:
    """返回中文显示名：无档案时保持兼容默认回退；有档案时替换裸状态词为角色拟人名。"""
    candidate = supplied.strip() if isinstance(supplied, str) else ""
    if profile is not None:
        if candidate and not is_bare_action_label(action_id, candidate):
            return candidate
        if canonical_six_state(action_id) is not None:
            return persona_fallback_label(action_id, profile)
        return DEFAULT_ACTION_LABELS.get(action_id, candidate or action_id)

    if candidate and candidate != action_id:
        return candidate
    return DEFAULT_ACTION_LABELS.get(action_id, candidate or action_id)


def validate_six_state_action_names(
    patch: dict[str, Any],
    *,
    profile: dict[str, Any] | None = None,
) -> list[str]:
    """
    校验 pet.patch 中已存在的六态 atomic 与 5 个默认面板组合名称。

    - 六态 atomic：idle / working / happy(jumping) / fail(failed) / running_left(run_left/walk_left) / running_right(run_right/walk_right)
    - 面板 5 项组合：working_play / happy_play / fail_play / run_left_play / run_right_play（不含 idle_play）
    """
    errors: list[str] = []
    actions = patch.get("actions") if isinstance(patch.get("actions"), dict) else {}
    atomics = actions.get("atomic") if isinstance(actions.get("atomic"), dict) else {}

    for state in SIX_STATE_ACTION_KEYS:
        for aid in SIX_STATE_ALIASES[state]:
            entry = atomics.get(aid)
            if not isinstance(entry, dict):
                continue
            for err in validate_action_name(aid, entry.get("name"), profile=profile):
                errors.append(f"actions.atomic.{aid}.name: {err}")
            break

    sequences = patch.get("sequences") if isinstance(patch.get("sequences"), dict) else {}
    for seq_id, state in PANEL_SEQUENCE_STATES.items():
        seq = sequences.get(seq_id)
        if not isinstance(seq, dict):
            continue
        for err in validate_action_name(state, seq.get("name"), profile=profile):
            errors.append(f"sequences.{seq_id}.name: {err}")

    return errors
