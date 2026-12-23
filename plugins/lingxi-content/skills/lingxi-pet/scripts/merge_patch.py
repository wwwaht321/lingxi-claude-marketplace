#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安全合并写入 user/pet.patch.json（追加 sequences / 深合并 actions）。"""

from __future__ import annotations

from pet_transaction import transactional_pet, transaction_info

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from pathlib import Path as _PathForSys
import sys as _sys

_SCRIPT_DIR = _PathForSys(__file__).resolve().parent
if str(_SCRIPT_DIR) not in _sys.path:
    _sys.path.insert(0, str(_SCRIPT_DIR))

from paths import ensure_user_dir  # noqa: E402
from base_mode_bubble import (  # noqa: E402
    build_bubble_for_sequence,
    ensure_bubbles_on_base_modes,
)
from behaviors_format import sanitize_behaviors_map  # noqa: E402
from default_activity import choose_merged_default_activity  # noqa: E402


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"JSON 根须为 object: {path}")
    return data


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """对象深合并；dict 递归，其它类型 patch 覆盖。"""
    out = dict(base)
    for key, value in patch.items():
        if value is None:
            continue
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def merge_base_modes(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """合并 baseModes：标量深合并；actions 按条目 id 合并（保留已有、追加/覆盖同 id）。"""
    base_only = {k: v for k, v in base.items() if k != "actions"}
    patch_only = {k: v for k, v in patch.items() if k != "actions"}
    out = deep_merge(base_only, patch_only)

    base_actions = (
        list(base.get("actions") or []) if isinstance(base.get("actions"), list) else []
    )
    patch_actions = (
        list(patch.get("actions") or []) if isinstance(patch.get("actions"), list) else []
    )
    if not patch_actions:
        if base_actions:
            out["actions"] = base_actions
        return out

    actions: list[Any] = []
    index: dict[str, int] = {}
    for item in base_actions:
        if isinstance(item, dict):
            entry = dict(item)
            actions.append(entry)
            aid = entry.get("id")
            if isinstance(aid, str):
                index[aid] = len(actions) - 1
        else:
            actions.append(item)

    for item in patch_actions:
        if not isinstance(item, dict):
            actions.append(item)
            continue
        entry = dict(item)
        aid = entry.get("id")
        if isinstance(aid, str) and aid in index:
            existing_entry = actions[index[aid]]
            if isinstance(existing_entry, dict):
                actions[index[aid]] = deep_merge(existing_entry, entry)
            else:
                actions[index[aid]] = entry
        else:
            actions.append(entry)
            if isinstance(aid, str):
                index[aid] = len(actions) - 1

    out["actions"] = actions
    return out


def strip_particle_fields(merged: dict[str, Any]) -> int:
    """剥离粒子相关字段：emoji 粒子功能已整体移除，任何来源的
    actions.*.effect / effectOverrides 不得进入最终 patch。
    返回剥离的字段数，供 report 记录。"""
    removed = 0
    if "effectOverrides" in merged:
        merged.pop("effectOverrides", None)
        removed += 1
    actions = merged.get("actions")
    if isinstance(actions, dict):
        for kind in ("atomic", "transition"):
            block = actions.get(kind)
            if not isinstance(block, dict):
                continue
            for aid in list(block):
                entry = block[aid]
                if isinstance(entry, dict) and "effect" in entry:
                    entry.pop("effect", None)
                    removed += 1
    return removed

def merge_string_list_unique(base: list[Any], extra: list[Any]) -> list[Any]:
    seen: set[str] = set()
    result: list[Any] = []
    for item in list(base) + list(extra):
        if not isinstance(item, str):
            continue
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def merge_sequences_append_only(
    existing_patch: dict[str, Any],
    runtime: dict[str, Any],
    new_sequences: dict[str, Any],
) -> tuple[dict[str, Any], list[str], list[str]]:
    """返回 (更新后的 sequences 片段, 已追加, 冲突跳过)。"""
    runtime_seqs = (runtime.get("sequences") or {}) if isinstance(runtime, dict) else {}
    patch_seqs = existing_patch.get("sequences") or {}
    if not isinstance(patch_seqs, dict):
        patch_seqs = {}
    added: list[str] = []
    skipped: list[str] = []
    result = dict(patch_seqs)
    for seq_id, definition in new_sequences.items():
        if seq_id in runtime_seqs or seq_id in patch_seqs:
            skipped.append(seq_id)
            continue
        result[seq_id] = definition
        added.append(seq_id)
    return result, added, skipped


_BASE_MODE_WEIGHTS = {
    "happy_play": 40,
    "working_play": 25,
    "fail_play": 10,
}

# 默认三态：只进 sequences / behaviors（事件触发），不自动进 baseModes 闲时随机
_BASE_MODE_SKIP_SEQ_IDS = frozenset({"working_play", "fail_play", "happy_play"})


def _should_skip_base_mode_sequence(seq_id: str) -> bool:
    """不自动挂进 baseModes：默认三态 + walk / wander / 双向跑动类。"""
    if seq_id in _BASE_MODE_SKIP_SEQ_IDS:
        return True
    return (
        seq_id.startswith(("sit_walk", "run_left", "run_right", "running_left", "running_right"))
        or "wander" in seq_id
        or "walk_" in seq_id
    )


def _base_mode_entry_id(seq_id: str) -> str:
    if seq_id.endswith("_play"):
        return seq_id[: -len("_play")] + "_micro"
    return seq_id


def append_sequences_to_base_modes(
    existing_patch: dict[str, Any],
    runtime: dict[str, Any],
    added_seq_ids: list[str],
    *,
    soul: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """
    将新追加的 sequence 挂进 baseModes.actions（按 sequence id 去重），
    并按人设/动作语义生成 bubble.texts。
    返回 (完整 baseModes 对象或 None, 本次新挂上的 sequence id 列表)。
    """
    if not added_seq_ids:
        return None, []

    existing_bm = existing_patch.get("baseModes")
    if not isinstance(existing_bm, dict):
        runtime_bm = runtime.get("baseModes") if isinstance(runtime, dict) else None
        existing_bm = runtime_bm if isinstance(runtime_bm, dict) else {}

    actions = list(existing_bm.get("actions") or []) if isinstance(existing_bm.get("actions"), list) else []
    known_seqs: set[str] = set()
    known_ids: set[str] = set()
    for item in actions:
        if not isinstance(item, dict):
            continue
        seq = item.get("sequence")
        if isinstance(seq, str):
            known_seqs.add(seq)
        aid = item.get("id")
        if isinstance(aid, str):
            known_ids.add(aid)

    pet_meta = existing_patch if existing_patch else runtime
    soul = soul or {}

    attached: list[str] = []
    for seq_id in added_seq_ids:
        if _should_skip_base_mode_sequence(seq_id):
            continue
        if seq_id in known_seqs:
            continue
        entry_id = _base_mode_entry_id(seq_id)
        # id 冲突时加后缀，避免覆盖已有 micro
        if entry_id in known_ids:
            entry_id = f"{entry_id}_{seq_id}"
        entry = {
            "id": entry_id,
            "weight": _BASE_MODE_WEIGHTS.get(seq_id, 15),
            "mode": "once",
            "sequence": seq_id,
            "bubble": build_bubble_for_sequence(seq_id, pet=pet_meta, soul=soul),
        }
        actions.append(entry)
        known_seqs.add(seq_id)
        known_ids.add(entry_id)
        attached.append(seq_id)

    if not attached and existing_bm.get("actions"):
        return None, []

    # 无 baseModes 且本次有可挂条目 → 新建；已有但本次无新挂 → 上面已 return
    if not attached:
        return None, []

    home = existing_bm.get("homeActivity")
    if not isinstance(home, str) or not home:
        home = "idle"
        actions_block = existing_patch.get("actions") or runtime.get("actions") or {}
        atomic = actions_block.get("atomic") if isinstance(actions_block, dict) else {}
        if isinstance(atomic, dict) and atomic and "idle" not in atomic:
            home = next(iter(atomic))

    interval = existing_bm.get("scheduleIntervalSec")
    if not (isinstance(interval, list) and len(interval) == 2):
        interval = [30, 60]

    base_modes = {
        "enabled": bool(existing_bm.get("enabled", True)),
        "homeActivity": home,
        "scheduleIntervalSec": interval,
        "actions": actions,
    }
    return base_modes, attached


def validate_sequence_references(sequences, effective):
    if not isinstance(sequences, dict) or any(not isinstance(value, dict) for value in sequences.values()):
        raise ValueError("sequences 和每个组合定义须为对象")
    actions = effective.get("actions") or {}
    action_ids = set(actions.get("atomic") or {}) | set(actions.get("transition") or {}) | {"__hold_none__"}
    sequence_ids = set(effective.get("sequences") or {})
    def visit(value, path):
        if isinstance(value, list):
            for index, item in enumerate(value): visit(item, path + f"[{index}]")
        elif isinstance(value, dict):
            for key, item in value.items():
                location = path + "." + key
                if key == "action" and isinstance(item, str):
                    allowed = action_ids | sequence_ids if path.endswith(("onComplete", "onInterrupt")) else action_ids
                    if item and item not in allowed:
                        raise ValueError("组合引用不存在：" + location + " → " + item)
                if key in {"enter", "leave", "hold"} and isinstance(item, str) and item and item not in action_ids:
                    raise ValueError("动作引用不存在：" + location + " → " + item)
                if value.get("op") == "playSequence" and key == "id" and item not in sequence_ids:
                    raise ValueError("组合引用不存在：" + location)
                visit(item, location)
    for sequence_id, sequence in sequences.items():
        groups = sequence.get("groups")
        if not isinstance(groups, list) or not groups:
            raise ValueError(f"sequences.{sequence_id}.groups 必须为非空数组")
        for index, group in enumerate(groups):
            location = f"sequences.{sequence_id}.groups[{index}]"
            if not isinstance(group, dict):
                raise ValueError(location + " 必须为对象")
            for phase in ("enter", "leave"):
                if phase in group and not isinstance(group[phase], list):
                    raise ValueError(location + "." + phase + " 必须为数组")
            if "hold" not in group:
                if not (group.get("enter") or group.get("leave")):
                    raise ValueError(location + " 不能为空：至少配置 enter、hold 或 leave")
                group["hold"] = {"action": "__hold_none__", "duration": {"mode": "once"}}
            hold = group["hold"]
            if not isinstance(hold, dict) or not isinstance(hold.get("action"), str) or not hold["action"].strip():
                raise ValueError(location + ".hold.action 必须为非空动作 id")
            for phase in ("enter", "leave"):
                for step in group.get(phase, []):
                    action = step if isinstance(step, str) else step.get("action") if isinstance(step, dict) else None
                    if not isinstance(action, str) or not action.strip() or action == "__hold_none__":
                        raise ValueError(location + "." + phase + " 须引用有效动作 id")
                    if action not in action_ids:
                        raise ValueError("动作引用不存在：" + location + "." + phase + " → " + action)
    visit(sequences, "sequences")


@transactional_pet
def apply_patch_file(
    pet_id: str,
    incoming: dict[str, Any],
    *,
    append_sequences_only: bool = False,
    replace_default_activity: bool = False,
    replace_sequences: tuple[str, ...] = (),
    expected_patch_sha256: str | None = None,
) -> dict[str, Any]:
    info = transaction_info(ensure_user_dir(pet_id))
    patch_path = Path(info["patch"])
    runtime_path = Path(info["runtimePetJson"])
    existing = load_json(patch_path)
    runtime = load_json(runtime_path)
    soul = load_json(Path(info["soulJson"]))

    report: dict[str, Any] = {
        "ok": True,
        "petId": pet_id,
        "accountId": info.get("accountId"),
        "patch": str(patch_path),
        "mode": info["mode"],
        "addedSequences": [],
        "skippedSequences": [],
        "baseModesAttached": [],
        "bubblesFilled": [],
        "behaviorsCoerced": [],
        "behaviorsDropped": [],
    }

    incoming = dict(incoming)
    proposed = deep_merge(deep_merge(runtime, existing), incoming)
    validate_sequence_references(incoming.get("sequences") or {}, proposed)
    if replace_sequences:
        if not patch_path.is_file() or not expected_patch_sha256 or hashlib.sha256(patch_path.read_bytes()).hexdigest() != expected_patch_sha256:
            raise ValueError("修改已有组合须提供当前 patch 的 --expected-patch-sha256；文件变化后需重新读取")
        for seq_id in replace_sequences:
            if seq_id not in set(existing.get("sequences") or {}) | set(runtime.get("sequences") or {}) or seq_id not in (incoming.get("sequences") or {}):
                raise ValueError("替换组合须包含明确的新定义：" + seq_id)
            existing = {**existing, "sequences": {key: value for key, value in (existing.get("sequences") or {}).items() if key != seq_id}}
            runtime = {**runtime, "sequences": {key: value for key, value in (runtime.get("sequences") or {}).items() if key != seq_id}}
        report["replacedSequences"] = list(replace_sequences)
    if "behaviors" in incoming:
        # 入参严格：无法规范则直接失败，避免畸形 behaviors 流入 runtime
        incoming["behaviors"], coerced = sanitize_behaviors_map(
            incoming["behaviors"],
            strict=True,
        )
        report["behaviorsCoerced"] = list(coerced)

    if "sequences" in incoming and isinstance(incoming["sequences"], dict):
        seqs, added, skipped = merge_sequences_append_only(
            existing, runtime, incoming["sequences"]
        )
        report["addedSequences"] = added
        report["skippedSequences"] = skipped
        incoming["sequences"] = seqs

        # categories.sequence.states 并集
        cat = incoming.setdefault("categories", {})
        if not isinstance(cat, dict):
            cat = {}
            incoming["categories"] = cat
        seq_cat = cat.setdefault("sequence", {})
        if not isinstance(seq_cat, dict):
            seq_cat = {"name": "组合", "states": []}
            cat["sequence"] = seq_cat
        base_states = []
        existing_cat = (existing.get("categories") or {}).get("sequence") or {}
        if isinstance(existing_cat, dict):
            base_states = list(existing_cat.get("states") or [])
        seq_cat["states"] = merge_string_list_unique(
            base_states, list(seq_cat.get("states") or []) + added
        )
        if "name" not in seq_cat:
            seq_cat["name"] = existing_cat.get("name") if isinstance(existing_cat, dict) else "组合"
            seq_cat["name"] = seq_cat["name"] or "组合"

        # customize-action / 追加 sequence：自动挂进 baseModes（含 bubble）
        # 若调用方（如 enrich）已显式传入 baseModes，则不覆盖挂载结果，但仍补 bubble
        if "baseModes" not in incoming:
            base_modes, attached = append_sequences_to_base_modes(
                existing, runtime, added, soul=soul
            )
            if base_modes is not None:
                incoming["baseModes"] = base_modes
                report["baseModesAttached"] = attached
        else:
            report["baseModesAttached"] = added

    # 对即将写入的 baseModes 补齐缺失 bubble（enrich / 显式传入场景）
    if "baseModes" in incoming and isinstance(incoming["baseModes"], dict):
        filled_bm, filled_ids = ensure_bubbles_on_base_modes(
            incoming["baseModes"],
            pet=existing or incoming,
            soul=soul,
            only_missing=True,
        )
        incoming["baseModes"] = filled_bm
        report["bubblesFilled"] = filled_ids
        # 按 id 合并 actions，避免 deep_merge 整表覆盖丢掉已有条目
        existing_bm = (
            existing.get("baseModes") if isinstance(existing.get("baseModes"), dict) else {}
        )
        incoming["baseModes"] = merge_base_modes(existing_bm, incoming["baseModes"])

    if append_sequences_only:
        slim: dict[str, Any] = {
            "sequences": incoming.get("sequences", {}),
            "categories": incoming.get("categories", {}),
        }
        if "baseModes" in incoming:
            slim["baseModes"] = incoming["baseModes"]
        if "behaviors" in incoming:
            slim["behaviors"] = incoming["behaviors"]
        merged = deep_merge(existing, slim)
    else:
        merged = deep_merge(existing, incoming)

    # patch 可只写增量 actions；已有 defaultActivity 需按 runtime+patch 的
    # 有效状态校验，不能因本批未重写 idle 而误改为新动作。
    effective_existing = deep_merge(runtime, existing)
    effective_merged = deep_merge(runtime, merged)
    default_activity = choose_merged_default_activity(
        existing,
        incoming,
        effective_merged,
        replace=replace_default_activity,
        existing_valid_in=effective_existing,
    )
    if default_activity is not None:
        merged["defaultActivity"] = default_activity
    else:
        merged.pop("defaultActivity", None)

    # 粒子字段剥离（emoji 粒子功能已移除，字段一律不落盘）
    stripped = strip_particle_fields(merged)
    if stripped:
        report["particleFieldsStripped"] = stripped

    # 落盘前再洗一遍：清掉历史事故残留的 object 形态 behaviors
    if isinstance(merged.get("behaviors"), dict) or "behaviors" in merged:
        clean, warns = sanitize_behaviors_map(merged.get("behaviors"), strict=False)
        merged["behaviors"] = clean
        for w in warns:
            if "已丢弃" in w:
                report["behaviorsDropped"].append(w)
            elif "自动规范" in w and w not in report["behaviorsCoerced"]:
                report["behaviorsCoerced"].append(w)

    # user-only 首写补齐 id
    if info["mode"] == "user-only":
        merged.setdefault("id", pet_id)
        merged.setdefault("schemaVersion", 3)

    patch_path.parent.mkdir(parents=True, exist_ok=True)
    with patch_path.open("w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
        f.write("\n")

    report["hint"] = "请调用热生效（apply_user_changes）；失败时再重启桌宠"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="合并写入 user/pet.patch.json")
    parser.add_argument("--pet-id", required=True)
    parser.add_argument(
        "--patch-json",
        help="完整 patch 片段 JSON 文件；或 - 表示 stdin",
    )
    parser.add_argument(
        "--sequences-json",
        help="仅 sequences 对象 JSON 文件（{seq_id: def}）",
    )
    parser.add_argument(
        "--append-sequences-only",
        action="store_true",
        help="只合并 sequences/categories，不触碰其它字段",
    )
    parser.add_argument(
        "--replace-default-activity",
        action="store_true",
        help="显式允许 patch-json 替换已有有效 defaultActivity",
    )
    parser.add_argument("--replace-sequence", action="append", default=[])
    parser.add_argument("--expected-patch-sha256")
    args = parser.parse_args()

    incoming: dict[str, Any] = {}
    if args.patch_json:
        raw = sys.stdin.read() if args.patch_json == "-" else Path(args.patch_json).read_text(
            encoding="utf-8"
        )
        incoming = json.loads(raw)
    if args.sequences_json:
        seq_raw = Path(args.sequences_json).read_text(encoding="utf-8")
        seqs = json.loads(seq_raw)
        if not isinstance(seqs, dict):
            raise ValueError("sequences-json 须为 object")
        incoming["sequences"] = seqs

    if not incoming:
        raise SystemExit("须提供 --patch-json 或 --sequences-json")

    report = apply_patch_file(
        args.pet_id,
        incoming,
        append_sequences_only=args.append_sequences_only or bool(args.sequences_json),
        replace_default_activity=args.replace_default_activity,
        replace_sequences=tuple(args.replace_sequence), expected_patch_sha256=args.expected_patch_sha256,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "err": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
