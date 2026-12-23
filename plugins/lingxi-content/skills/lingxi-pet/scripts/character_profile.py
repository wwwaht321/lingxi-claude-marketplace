#!/usr/bin/env python3
"""Create and validate the single source of truth for video prompt identity."""

from __future__ import annotations

import argparse
import json
import os
import uuid
from pathlib import Path
from typing import Any


BEHAVIOR_MODES = {"natural_animal", "anthropomorphic", "humanoid", "other"}
REQUIRED_TEXT = ("source", "description", "style_clause", "reference_pose")
PERSONA_ACTION_STATES = (
    "idle",
    "working",
    "happy",
    "fail",
    "running_left",
    "running_right",
)
DEFAULT_FORBIDDEN_WORDS = ("一下", "中")
ANATOMY_FORBIDDEN_MAP: dict[str, tuple[str, ...]] = {
    "has_tail": ("摇尾", "甩尾", "尾巴", "翘尾"),
    "has_paws": ("舔爪", "伸爪", "爪子", "踩奶"),
    "has_ears": ("垂耳", "竖耳", "飞机耳", "耳朵"),
}
TAILLESS_SPECIES_HINTS = (
    "真人",
    "人类",
    "程序员",
    "打工人",
    "学者",
    "女孩",
    "男孩",
    "人物",
    "几何",
    "球体",
    "方块",
    "食物",
    "布丁",
    "团子",
    "丸子",
    "蛋糕",
    "奶茶",
    "幽灵",
    "云朵",
    "星星",
    "human",
    "person",
    "geometric",
    "sphere",
    "cube",
    "food",
    "ghost",
)


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def effective_forbidden_words(profile: dict[str, Any] | None) -> list[str]:
    """合并基础禁词、角色档案自定义禁词与基于解剖结构推断的冲突器官词。"""
    words: list[str] = list(DEFAULT_FORBIDDEN_WORDS)
    if not isinstance(profile, dict):
        return words

    persona = profile.get("persona")
    persona_dict = persona if isinstance(persona, dict) else {}

    raw_forbidden = persona_dict.get("forbidden_words")
    if isinstance(raw_forbidden, list):
        for item in raw_forbidden:
            if _text(item) and item.strip() not in words:
                words.append(item.strip())

    anatomy = persona_dict.get("anatomy")
    anatomy_dict = anatomy if isinstance(anatomy, dict) else {}
    for flag, organ_words in ANATOMY_FORBIDDEN_MAP.items():
        if anatomy_dict.get(flag) is False:
            for w in organ_words:
                if w not in words:
                    words.append(w)

    # 未显式声明有尾巴时，对人形/几何/食物/幽灵等明显无尾设定自动禁尾词
    if anatomy_dict.get("has_tail") is not True:
        species_blob = " ".join(
            str(x)
            for x in (
                persona_dict.get("species_or_material") or "",
                profile.get("behavior_mode") or "",
            )
        ).lower()
        species_raw = str(persona_dict.get("species_or_material") or "")
        if profile.get("behavior_mode") == "humanoid" or any(
            hint in species_raw or hint in species_blob for hint in TAILLESS_SPECIES_HINTS
        ):
            for w in ANATOMY_FORBIDDEN_MAP["has_tail"]:
                if w not in words:
                    words.append(w)

    return words


def resolve_profile_path(
    *,
    workspace: Path | None = None,
    explicit: Path | None = None,
) -> Path | None:
    """解析角色档案路径：显式路径优先，否则自动查找 workspace/qa/character-profile.json。"""
    if explicit is not None:
        resolved = explicit.expanduser().resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"角色档案不存在: {resolved}")
        return resolved
    if workspace is not None:
        candidate = workspace.expanduser().resolve() / "qa" / "character-profile.json"
        if candidate.is_file():
            return candidate
    return None


def load_character_profile(path: Path | None) -> dict[str, Any] | None:
    """读取角色档案 JSON；未提供路径时返回 None。"""
    if path is None:
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"角色档案顶层须为 object: {path}")
    return data


def validate_profile(
    profile: Any,
    *,
    reference: Path | None = None,
    workspace: Path | None = None,
    require_persona: bool = False,
) -> list[str]:
    """Return all actionable schema errors without guessing character content."""
    if not isinstance(profile, dict):
        return ["角色档案顶层必须是对象"]
    errors = [f"角色档案缺少非空文本：{key}" for key in REQUIRED_TEXT if not _text(profile.get(key))]
    if profile.get("behavior_mode") not in BEHAVIOR_MODES:
        errors.append("behavior_mode 须为 natural_animal、anthropomorphic、humanoid 或 other")
    if "body_framing" in profile and profile["body_framing"] not in ("full_body", "half_body"):
        errors.append("body_framing 须为 full_body 或 half_body")
    actions = profile.get("actions", {})
    working = actions.get("working", {}) if isinstance(actions, dict) else {}
    has_motion = _text(profile.get("attention_motion")) or (isinstance(working, dict) and _text(working.get("detail")))
    if not has_motion:
        errors.append("须提供 attention_motion 或 actions.working.detail，禁止使用通用工作动作")
    if reference is not None and _text(profile.get("source")):
        source = Path(profile["source"]).expanduser()
        if not source.is_absolute():
            source = (workspace or reference.parent) / source
        if source.resolve(strict=False) != reference.resolve():
            errors.append("角色档案 source 与当前已 adopt 的基准图不一致")

    persona = profile.get("persona")
    if persona is None:
        if require_persona:
            errors.append("角色档案缺少 persona 文案设定对象（物种/性格/口吻/六态动作名/禁词）")
    elif not isinstance(persona, dict):
        errors.append("persona 须为对象")
    else:
        if "forbidden_words" in persona:
            fw = persona["forbidden_words"]
            if not isinstance(fw, list) or any(not _text(w) for w in fw):
                errors.append("persona.forbidden_words 须为非空字符串数组")
        if "anatomy" in persona:
            anatomy = persona["anatomy"]
            if not isinstance(anatomy, dict) or any(
                v is not None and not isinstance(v, bool) for v in anatomy.values()
            ):
                errors.append("persona.anatomy 须为布尔或 null 映射")
        if require_persona:
            for key in ("species_or_material", "personality", "tone"):
                if not _text(persona.get(key)):
                    errors.append(f"persona 缺少非空文本：{key}")
        action_names = persona.get("action_names")
        if action_names is not None:
            if not isinstance(action_names, dict):
                errors.append("persona.action_names 须为对象")
            else:
                from action_labels import validate_action_name

                for state, label in action_names.items():
                    if _text(label):
                        for err in validate_action_name(str(state), label, profile=profile):
                            errors.append(f"persona.action_names.{state}: {err}")
                if require_persona:
                    for state in PERSONA_ACTION_STATES:
                        if not _text(action_names.get(state)):
                            errors.append(f"persona.action_names 缺少六态动作名：{state}")
        elif require_persona:
            errors.append("persona 缺少 action_names（须覆盖六态动作名）")

    return errors


def template(reference: Path) -> dict[str, Any]:
    return {
        "source": str(reference),
        "description": "",
        "style_clause": "",
        "reference_pose": "",
        "body_framing": "",
        "behavior_mode": "natural_animal",
        "attention_motion": "",
        "identity_sources": {"primary": str(reference)},
        "persona": {
            "species_or_material": "",
            "personality": "",
            "tone": "",
            "locomotion_style": "",
            "forbidden_words": list(DEFAULT_FORBIDDEN_WORDS),
            "anatomy": {
                "has_tail": None,
                "has_ears": None,
                "has_paws": None,
            },
            "action_names": {state: "" for state in PERSONA_ACTION_STATES},
        },
        "actions": {"working": {"detail": ""}},
    }


def write_template(path: Path, reference: Path, *, force: bool = False) -> dict[str, Any]:
    if path.exists() and not force:
        raise ValueError("角色档案已存在；如确需覆盖请传 --force")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(template(reference), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return {
        "ok": True,
        "path": str(path),
        "reference": str(reference),
        "hint": "填写 description、style_clause、reference_pose、body_framing、persona（物种/性格/口吻/禁词/六态动作名）与专属 working 动作后运行 validate",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="生成待填写的角色档案模板")
    init.add_argument("--reference", type=Path, required=True)
    init.add_argument("--out", type=Path, required=True)
    init.add_argument("--force", action="store_true")
    validate = commands.add_parser("validate", help="校验角色档案能否构建视频请求")
    validate.add_argument("--path", type=Path, required=True)
    validate.add_argument("--reference", type=Path)
    validate.add_argument("--workspace", type=Path)
    validate.add_argument(
        "--require-persona",
        action="store_true",
        help="同时要求 persona（物种/性格/口吻/六态动作名/禁词）完备且通过动作命名门禁",
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            if not args.reference.is_file():
                raise ValueError("reference 不存在")
            result = write_template(args.out, args.reference.resolve(), force=args.force)
            code = 0
        else:
            data = json.loads(args.path.read_text(encoding="utf-8"))
            errors = validate_profile(
                data,
                reference=args.reference,
                workspace=args.workspace,
                require_persona=args.require_persona,
            )
            result, code = {"ok": not errors, "path": str(args.path), "errors": errors}, (0 if not errors else 1)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result, code = {"ok": False, "error": str(exc)}, 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
