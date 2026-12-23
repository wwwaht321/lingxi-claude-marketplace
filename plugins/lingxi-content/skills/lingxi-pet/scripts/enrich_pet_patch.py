#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
在 actions 门禁通过后补全 pet.patch.json（默认幂等、不覆盖已有键；显式启用离家时例外）。

补全：默认 sequences / categories.sequence / behaviors / clipLoopRange / homeAction；
baseModes 挂自定义 sequence（排除默认三态与 walk）；有左右跑素材时自动补 run_*_play + wander。
信箱未读气泡为显式可选能力；自动离家默认显式关闭，用户要求后才启用。
禁止抹掉 actions 素材字段。

HARD：创建宠六个默认 atomic 素材齐全后须跑本脚本生成 working_play/fail_play/happy_play；
禁止用 generate_sequences.py 代替。宣称完成前 --check。
"""

from __future__ import annotations

from pet_transaction import transactional_pet, transaction_info

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from base_mode_bubble import ensure_bubbles_on_base_modes  # noqa: E402
from action_labels import (  # noqa: E402
    SIX_STATE_ACTION_KEYS,
    SIX_STATE_ALIASES,
    display_name_for_action,
    is_bare_action_label,
    validate_six_state_action_names,
)
from behaviors_format import (  # noqa: E402
    fill_missing_locomotion,
    sanitize_behaviors_map,
)
from character_profile import load_character_profile  # noqa: E402
from locomotion_config import (  # noqa: E402
    RUN_LEFT_PLAY,
    RUN_RIGHT_PLAY,
    build_locomotion_enrichment,
    merge_wander_into_base_modes,
    resolve_locomotion_pair,
)
from merge_patch import (  # noqa: E402
    _should_skip_base_mode_sequence as _should_skip_for_base,
    append_sequences_to_base_modes,
    apply_patch_file,
    load_json,
)
from paths import ensure_user_dir  # noqa: E402

DEFAULT_TRIPLETS = ("working", "fail", "happy")
# 默认三态 sequence 中文显示名（atomic.name 缺失或误写为 ID 时回退）
DEFAULT_TRIPLET_LABELS = {
    "working": "工作",
    "fail": "失败",
    "happy": "开心",
}
# behaviors 事件键 → sequence id（success 对应 happy_play）
DEFAULT_BEHAVIOR_SEQ = {
    "working": "working_play",
    "success": "happy_play",
    "fail": "fail_play",
}

# 离家信箱：与三花 pet.json 时长对齐；序列仅在已有 id 时挂上（禁止编造）
DEFAULT_DISAPPEAR_AFTER_SEC = 1800
DEFAULT_DISAPPEAR_AWAY_SEC = 300
AWAY_SEQUENCE_CANDIDATES = (
    "away_disappear_play",
    "walk_away_play",
    "away_play",
)
READ_LETTER_SEQUENCE_CANDIDATES = (
    "return_appear_play",
    "read_letter_play",
    "return_play",
)

def _has_action(actions: dict[str, Any], kind: str, action_id: str) -> bool:
    bucket = (actions.get(kind) or {}) if isinstance(actions, dict) else {}
    return isinstance(bucket, dict) and action_id in bucket

# 六态缺省时的 Codex 素材别名回退：happy→jumping、fail→failed（与 action_readiness 一致）
DEFAULT_ATOMIC_ALIASES = {
    "happy": ("happy", "jumping"),
    "fail": ("fail", "failed"),
}

def _triplet_source_action(actions: dict[str, Any], state: str) -> str | None:
    """返回 state 可用的素材 atomic id；happy/fail 缺省时回退 jumping/failed。"""
    aliases = DEFAULT_ATOMIC_ALIASES.get(state)
    if aliases is None:
        return state if _has_action(actions, "atomic", state) else None
    for aid in aliases:
        if _has_action(actions, "atomic", aid):
            return aid
    return None


def list_enrichable_default_actions(patch: dict[str, Any]) -> list[str]:
    """默认 atomic 已齐、可由 enrich 生成一次性/循环 *_play 的动作列表。"""
    actions = patch.get("actions") or {}
    if not isinstance(actions, dict):
        return []
    ready: list[str] = []
    for state in DEFAULT_TRIPLETS:
        if _triplet_source_action(actions, state) is not None:
            ready.append(state)
    return ready


def list_enrichable_default_triplets(patch: dict[str, Any]) -> list[str]:
    """兼容旧 import 名；默认流程已改为 atomic-only。"""
    return list_enrichable_default_actions(patch)


def check_default_combo_complete(
    patch: dict[str, Any],
    *,
    profile: dict[str, Any] | None = None,
    strict_action_names: bool = False,
) -> dict[str, Any]:
    """
    检查默认三态组合是否已由 enrich 落盘；启用 strict_action_names 或提供角色档案时，
    同步执行六态动作拟人命名硬门禁（六态 atomic + 5 个面板组合，不含 idle_play）。

    - actions 为空：ok=False。reference 图 / 空 patch 不能进入角色配置或热生效。
    - applicable=False：已有部分 atomic、但无可 enrich 三态（如仅导入 atomic）→ 未启用严格命名门禁时 ok=True
    - applicable=True：须具备对应 *_play sequences 与 behaviors 映射
    """
    actions = patch.get("actions") if isinstance(patch.get("actions"), dict) else {}
    atomics = actions.get("atomic") if isinstance(actions.get("atomic"), dict) else {}
    transitions = (
        actions.get("transition") if isinstance(actions.get("transition"), dict) else {}
    )
    if not atomics and not transitions:
        return {
            "ok": False,
            "applicable": True,
            "enrichable": [],
            "errors": ["actions 为空：基准图不是动作素材，禁止 enrich 或热生效"],
            "hint": "先生成或导入通过动作门禁的素材；无视频生成能力（CLI）时请上传动作帧/GIF/WebP",
        }

    check_names = strict_action_names or profile is not None
    enrichable = list_enrichable_default_actions(patch)
    seqs = patch.get("sequences") if isinstance(patch.get("sequences"), dict) else {}
    behaviors, _ = sanitize_behaviors_map(patch.get("behaviors"), strict=False)
    errors: list[str] = []

    if not enrichable:
        if check_names:
            errors.extend(validate_six_state_action_names(patch, profile=profile))
        return {
            "ok": not errors,
            "applicable": False,
            "enrichable": [],
            "errors": errors,
            "hint": (
                "无可 enrich 的默认三态；组合请走 compose-sequence / merge_patch"
                if not errors
                else "请将六态动作名称改为贴合角色设定的拟人动作名，禁止裸状态词、一下/中结尾及禁词"
            ),
        }

    for state in enrichable:
        seq_id = f"{state}_play"
        if seq_id not in seqs:
            errors.append(
                f"缺少 sequence: {seq_id}（请先 python scripts/enrich_pet_patch.py --pet-id <id>）",
            )

    state_to_beh = {"working": "working", "fail": "fail", "happy": "success"}
    for state in enrichable:
        beh_key = state_to_beh[state]
        seq_id = DEFAULT_BEHAVIOR_SEQ[beh_key]
        if beh_key not in behaviors:
            errors.append(f"behaviors 缺少 {beh_key}→{seq_id}（请先 enrich）")
        elif behaviors.get(beh_key) != seq_id:
            errors.append(
                f"behaviors.{beh_key}={behaviors.get(beh_key)!r}，期望 {seq_id!r}",
            )

    if check_names:
        if resolve_locomotion_pair(actions) is not None:
            for run_seq_id in (RUN_LEFT_PLAY, RUN_RIGHT_PLAY):
                if run_seq_id not in seqs:
                    errors.append(
                        f"缺少位移 sequence: {run_seq_id}（请先 python scripts/enrich_pet_patch.py --pet-id <id>）",
                    )
        errors.extend(validate_six_state_action_names(patch, profile=profile))

    return {
        "ok": not errors,
        "applicable": True,
        "enrichable": enrichable,
        "errors": errors,
        "hint": (
            "默认组合与动作命名已通过校验（面板保持 5 项；idle 仅进文案体系）"
            if not errors
            else "请先运行 enrich_pet_patch.py 补全组合，并修正未通过六态拟人命名门禁的名称"
        ),
    }


def check_enrich_file(
    patch_path: Path,
    *,
    profile: dict[str, Any] | None = None,
    strict_action_names: bool = False,
) -> dict[str, Any]:
    if not patch_path.is_file():
        return {
            "ok": False,
            "applicable": False,
            "patch": str(patch_path),
            "errors": [f"缺少 pet.patch.json: {patch_path}"],
        }
    patch = load_json(patch_path)
    report = check_default_combo_complete(
        patch,
        profile=profile,
        strict_action_names=strict_action_names,
    )
    report["patch"] = str(patch_path)
    return report


def _triplet_label(
    actions: dict[str, Any],
    state: str,
    *,
    profile: dict[str, Any] | None = None,
) -> str:
    """优先用用户显示名；生成器写入的英文 ID 必须回退中文，有角色档案时用拟人回退。"""
    atomic_block = actions.get("atomic")
    source = _triplet_source_action(actions, state) or state
    entry = atomic_block.get(source) if isinstance(atomic_block, dict) else None
    if isinstance(entry, dict):
        supplied = entry.get("name")
        if supplied == source:
            supplied = None
        return display_name_for_action(state, supplied, profile=profile)
    return display_name_for_action(state, profile=profile)


def _resolve_six_state_atomic_names(
    actions: dict[str, Any],
    profile: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """
    有角色档案时，为六态 atomic（含 idle 与左右跑）中缺失或仍为裸状态词的 name 派生拟人名。
    返回 (带更新名称的 actions 视图, 待写入 incoming.actions.atomic 的最小增量)。
    """
    if profile is None:
        return actions, {}
    atomic_raw = actions.get("atomic")
    if not isinstance(atomic_raw, dict):
        return actions, {}

    updated_atomic = dict(atomic_raw)
    name_patch: dict[str, dict[str, str]] = {}
    for state in SIX_STATE_ACTION_KEYS:
        for aid in SIX_STATE_ALIASES[state]:
            entry = atomic_raw.get(aid)
            if not isinstance(entry, dict):
                continue
            current_name = entry.get("name")
            if is_bare_action_label(aid, current_name):
                resolved = display_name_for_action(state, current_name, profile=profile)
                if resolved != current_name:
                    name_patch[aid] = {"name": resolved}
                    updated_atomic[aid] = {**entry, "name": resolved}
            break

    if not name_patch:
        return actions, {}
    return {**actions, "atomic": updated_atomic}, name_patch


def _make_default_sequence(
    state: str,
    *,
    label: str | None = None,
    action: str | None = None,
) -> dict[str, Any]:
    display = (label or DEFAULT_TRIPLET_LABELS.get(state, state)).strip() or state
    loop = state == "working"
    return {
        "name": display,
        "groups": [
            {
                "hold": {
                    "action": action or state,
                    "duration": {"mode": "clip" if loop else "once"},
                },
            }
        ],
        "onComplete": {"action": "idle"},
    }


def build_mailbox_presentation_add(
    patch: dict[str, Any],
    available_seqs: set[str],
) -> dict[str, Any] | None:
    """
    生成显式启用离家的 mailboxPresentation 增量。
    idleAwayEnabled 设为 true；其余键只在缺失时补。away/readLetter 仅当候选 sequence 已存在时写入；
    永不写入 mailboxImage（程序内置兜底）。
    """
    existing = patch.get("mailboxPresentation")
    if not isinstance(existing, dict):
        existing = {}

    add: dict[str, Any] = {}
    if existing.get("idleAwayEnabled") is not True:
        add["idleAwayEnabled"] = True
    if "disappearAfterSec" not in existing:
        add["disappearAfterSec"] = DEFAULT_DISAPPEAR_AFTER_SEC
    if "disappearAwaySec" not in existing:
        add["disappearAwaySec"] = DEFAULT_DISAPPEAR_AWAY_SEC

    if "awaySequence" not in existing:
        for cand in AWAY_SEQUENCE_CANDIDATES:
            if cand in available_seqs:
                add["awaySequence"] = cand
                break

    if "readLetterSequence" not in existing:
        for cand in READ_LETTER_SEQUENCE_CANDIDATES:
            if cand in available_seqs:
                add["readLetterSequence"] = cand
                break

    return add or None


def build_idle_away_default_add(patch: dict[str, Any]) -> dict[str, Any] | None:
    """新建宠默认显式关闭自动离家，保留已有的用户选择。"""
    existing = patch.get("mailboxPresentation")
    if isinstance(existing, dict) and "idleAwayEnabled" in existing:
        return None
    return {"idleAwayEnabled": False}


def build_enrichment(
    patch: dict[str, Any],
    *,
    soul: dict[str, Any] | None = None,
    include_mailbox_presentation: bool = False,
    include_mailbox_unread: bool = False,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """根据已有 actions 生成待 merge 的增量（仅缺失项；有档案时补全六态拟人动作名，面板保持 5 项组合）。"""
    raw_actions = patch.get("actions") or {}
    if not isinstance(raw_actions, dict):
        raw_actions = {}
    actions, atomic_name_patch = _resolve_six_state_atomic_names(raw_actions, profile)

    existing_seqs = patch.get("sequences") or {}
    if not isinstance(existing_seqs, dict):
        existing_seqs = {}

    new_sequences: dict[str, Any] = {}
    seq_states: list[str] = []
    soul = soul or {}

    for state in DEFAULT_TRIPLETS:
        seq_id = f"{state}_play"
        src = _triplet_source_action(actions, state)
        if src is None:
            continue
        if seq_id in existing_seqs:
            seq_states.append(seq_id)
            continue
        new_sequences[seq_id] = _make_default_sequence(
            state,
            label=_triplet_label(actions, state, profile=profile),
            action=src,
        )
        seq_states.append(seq_id)

    loco_incoming = build_locomotion_enrichment(
        {**patch, "actions": actions, "sequences": {**existing_seqs, **new_sequences}},
        existing_seq_ids=set(existing_seqs) | set(new_sequences),
        soul=soul,
        profile=profile,
    )
    loco_seqs = loco_incoming.get("sequences") if isinstance(loco_incoming.get("sequences"), dict) else {}
    if loco_seqs:
        new_sequences.update(loco_seqs)
        for sid in loco_seqs:
            if sid not in seq_states:
                seq_states.append(sid)

    for sid in existing_seqs:
        if sid not in seq_states:
            seq_states.append(sid)

    incoming: dict[str, Any] = {}
    if atomic_name_patch:
        incoming["actions"] = {"atomic": atomic_name_patch}
    if new_sequences:
        incoming["sequences"] = new_sequences
        incoming["categories"] = {
            "sequence": {
                "name": "组合",
                "states": list(new_sequences.keys()),
            }
        }

    behaviors_raw = patch.get("behaviors")
    behaviors, _beh_warns = sanitize_behaviors_map(behaviors_raw, strict=False)
    available = set(existing_seqs) | set(new_sequences)
    filled = fill_missing_locomotion(behaviors, actions)
    for key, seq_id in (
        ("working", "working_play"),
        ("success", "happy_play"),
        ("fail", "fail_play"),
    ):
        if key not in filled and seq_id in available:
            filled[key] = seq_id

    # 写回：补 locomotion / 三态映射，或把历史 object 形态规范成 string
    if filled != behaviors_raw:
        incoming["behaviors"] = filled

    if "clipLoopRange" not in patch:
        incoming["clipLoopRange"] = [2, 10]
    if "homeAction" not in patch and _has_action(actions, "atomic", "idle"):
        incoming["homeAction"] = "idle"

    if include_mailbox_presentation:
        mp_add = build_mailbox_presentation_add(patch, available)
        if mp_add:
            incoming["mailboxPresentation"] = mp_add
    else:
        mp_add = build_idle_away_default_add(patch)
        if mp_add:
            incoming["mailboxPresentation"] = mp_add


    candidates = [s for s in seq_states if not _should_skip_for_base(s)]
    if "baseModes" not in patch:
        base_modes, _attached = append_sequences_to_base_modes(
            {}, {}, candidates, soul=soul
        )
        if base_modes is not None:
            if _has_action(actions, "atomic", "idle"):
                base_modes["homeActivity"] = "idle"
            elif isinstance(actions.get("atomic"), dict) and actions["atomic"]:
                base_modes["homeActivity"] = next(iter(actions["atomic"]))
            base_modes, _ = ensure_bubbles_on_base_modes(
                base_modes,
                pet=patch,
                soul=soul,
                only_missing=True,
                include_mailbox_unread=include_mailbox_unread,
            )
            incoming["baseModes"] = base_modes
    else:
        base_modes, attached = append_sequences_to_base_modes(
            patch, {}, candidates, soul=soul
        )
        if base_modes is not None and attached:
            base_modes, _ = ensure_bubbles_on_base_modes(
                base_modes,
                pet=patch,
                soul=soul,
                only_missing=True,
                include_mailbox_unread=include_mailbox_unread,
            )
            incoming["baseModes"] = base_modes
        else:
            filled_bm, filled_ids = ensure_bubbles_on_base_modes(
                patch["baseModes"],
                pet=patch,
                soul=soul,
                only_missing=True,
                include_mailbox_unread=include_mailbox_unread,
            )
            if filled_ids:
                incoming["baseModes"] = filled_bm

    patch_for_wander = {**patch, "sequences": {**existing_seqs, **new_sequences}}
    wander_bm = merge_wander_into_base_modes(
        patch_for_wander,
        soul,
        existing_base_modes=incoming.get("baseModes")
        if isinstance(incoming.get("baseModes"), dict)
        else (patch.get("baseModes") if isinstance(patch.get("baseModes"), dict) else None),
    )
    if wander_bm:
        incoming["baseModes"] = wander_bm

    return incoming


@transactional_pet
def enrich_pet(
    pet_id: str,
    *,
    include_mailbox_presentation: bool = False,
    include_mailbox_unread: bool = False,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    info = transaction_info(ensure_user_dir(pet_id))
    patch_path = Path(info["patch"])
    patch = load_json(patch_path)
    if not patch:
        raise FileNotFoundError(f"缺少 pet.patch.json: {patch_path}")

    actions = patch.get("actions") if isinstance(patch.get("actions"), dict) else {}
    atomics = actions.get("atomic") if isinstance(actions.get("atomic"), dict) else {}
    transitions = (
        actions.get("transition") if isinstance(actions.get("transition"), dict) else {}
    )
    if not atomics and not transitions:
        raise ValueError(
            "actions 为空：reference 图只能作为后续动作生成的基准图，"
            "请先生成或导入动作素材，禁止继续 enrich。"
        )

    soul = load_json(Path(info["soulJson"]))
    incoming = build_enrichment(
        patch,
        soul=soul,
        include_mailbox_presentation=include_mailbox_presentation,
        include_mailbox_unread=include_mailbox_unread,
        profile=profile,
    )
    report: dict[str, Any] = {
        "ok": True,
        "petId": pet_id,
        "patch": str(patch_path),
        "enrichedKeys": sorted(incoming.keys()),
        "skipped": incoming == {},
    }
    if not incoming:
        report["hint"] = "无需补全（字段已齐或缺少可用四态）"
        return report

    merge_report = apply_patch_file(pet_id, incoming, append_sequences_only=False)
    report["merge"] = merge_report
    report["hint"] = (
        "已补全 pet.patch；请 write_soul_patch.py --from-pet，再 --check，然后 fill_base_mode_bubbles.py，"
        "再用角色口吻润色 bubble 并热生效"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="补全 user/pet.patch.json")
    parser.add_argument("--pet-id", required=True)
    parser.add_argument(
        "--character-profile",
        type=Path,
        default=None,
        help="角色档案 JSON 路径（如 workspace/qa/character-profile.json），用于六态拟人动作名回退与禁词校验",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只打印将写入的增量，不落盘",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="仅检查默认三态组合（*_play + behaviors）是否已 enrich（收尾 HARD）",
    )
    parser.add_argument(
        "--strict-action-names",
        action="store_true",
        help="--check 时启用六态拟人动作名硬门禁（禁止裸状态词、一下/中结尾及角色档案禁词）",
    )
    parser.add_argument(
        "--with-mailbox-presentation",
        action="store_true",
        help="用户明确要求闲置离家/信箱表现时，启用自动离家并补 mailboxPresentation",
    )
    parser.add_argument(
        "--with-mailbox-unread",
        action="store_true",
        help="用户明确要求未读信箱气泡时，向 baseModes 补 {mailboxUnread}",
    )
    args = parser.parse_args()
    profile = load_character_profile(args.character_profile) if args.character_profile else None

    if args.check:
        info = ensure_user_dir(args.pet_id)
        report = check_enrich_file(
            Path(info["patch"]),
            profile=profile,
            strict_action_names=args.strict_action_names,
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if not report["ok"]:
            print(
                "默认组合或六态拟人动作命名未通过门禁，禁止宣称创建/角色配置完成。"
                f"请修正动作名并运行: python scripts/enrich_pet_patch.py --pet-id {args.pet_id}",
                file=sys.stderr,
            )
            for e in report.get("errors") or []:
                print(f"  - {e}", file=sys.stderr)
            return 1
        return 0

    if args.dry_run:
        info = ensure_user_dir(args.pet_id)
        patch = load_json(Path(info["patch"]))
        soul = load_json(Path(info["soulJson"]))
        incoming = build_enrichment(
            patch,
            soul=soul,
            include_mailbox_presentation=args.with_mailbox_presentation,
            include_mailbox_unread=args.with_mailbox_unread,
            profile=profile,
        )
        print(json.dumps({"ok": True, "incoming": incoming}, ensure_ascii=False, indent=2))
        return 0

    report = enrich_pet(
        args.pet_id,
        include_mailbox_presentation=args.with_mailbox_presentation,
        include_mailbox_unread=args.with_mailbox_unread,
        profile=profile,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "err": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
