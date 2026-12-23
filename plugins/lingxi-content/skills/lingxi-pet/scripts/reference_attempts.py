#!/usr/bin/env python3
"""Record the finite, user-visible baseline-image generation budget.

The state lives only in ``{workspace}/reference/attempts.json``.  Call this
script successfully *before* every ``generate_image`` request; it prevents an
agent from silently making an unbounded series of self-corrections.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


STATE_VERSION = 2
REQUESTS = ("initial", "auto", "user")
MODES = ("guided", "quick")
SUBJECT_MODES = ("single", "group")


class AttemptError(ValueError):
    """A requested generation is outside the finite retry contract."""


def state_path(workspace: Path) -> Path:
    return workspace / "reference" / "attempts.json"


def _new_state(mode: str) -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "mode": mode,
        "cycle": 1,
        "automaticRetries": 0,
        "requestedSubject": None,
        "attempts": [],
        "accepted": None,
    }


def _read_state(workspace: Path, mode: str) -> dict[str, Any]:
    path = state_path(workspace)
    if not path.exists():
        return _new_state(mode)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AttemptError(f"无法读取重试状态：{exc}") from exc
    if not isinstance(data, dict) or data.get("version") not in (1, STATE_VERSION):
        raise AttemptError("重试状态版本无效；请保留现有候选图并让用户决定下一步")
    if data.get("mode") != mode:
        raise AttemptError(f"该工作区已使用 {data.get('mode')} 档位，不能切换为 {mode}")
    if not isinstance(data.get("attempts"), list):
        raise AttemptError("重试状态缺少 attempts；请让用户选择替换参考图或新建工作区")
    # Version 1 states predate the generation-time subject contract.  Keep
    # their candidates usable, but require an explicit contract before the
    # next new request (or seed it from an explicit adoption below).
    if data.get("version") == 1:
        data["version"] = STATE_VERSION
        data.setdefault("requestedSubject", None)
    return data


def _write_state(workspace: Path, data: dict[str, Any]) -> None:
    path = state_path(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _subject_contract(subject_mode: str | None, subject_count: int | None) -> dict[str, int | str]:
    """Validate one explicit subject intent for an image generation request."""
    if subject_mode not in SUBJECT_MODES:
        raise AttemptError("subjectMode 必须为 single 或 group")
    if subject_count is None:
        raise AttemptError("主体数量 subjectCount 必须明确填写")
    if isinstance(subject_count, bool) or not isinstance(subject_count, int):
        raise AttemptError("主体数量 subjectCount 必须是正整数")
    if subject_count < 1:
        raise AttemptError("主体数量 subjectCount 必须是正整数")
    if subject_mode == "single" and subject_count != 1:
        raise AttemptError("single 的 subjectCount 必须为 1")
    if subject_mode == "group" and subject_count < 2:
        raise AttemptError("group 的 subjectCount 至少为 2")
    return {"mode": subject_mode, "count": subject_count}


def _state_subject_contract(state: dict[str, Any]) -> dict[str, int | str] | None:
    value = state.get("requestedSubject")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise AttemptError("主体契约格式无效；请让用户确认后新建一次生成请求")
    return _subject_contract(value.get("mode"), value.get("count"))


def _resolve_subject_contract(
    state: dict[str, Any],
    *,
    request: str,
    subject_mode: str | None,
    subject_count: int | None,
) -> tuple[dict[str, int | str], bool]:
    """Return the contract for this request and whether a user changed it."""
    has_mode = subject_mode is not None
    has_count = subject_count is not None
    if has_mode != has_count:
        raise AttemptError("主体契约须同时提供 --subject-mode 与 --subject-count")

    current = _state_subject_contract(state)
    supplied = _subject_contract(subject_mode, subject_count) if has_mode else None
    if current is None:
        if supplied is None:
            raise AttemptError("生成前必须明确主体契约：提供 --subject-mode 与 --subject-count")
        state["requestedSubject"] = supplied
        return supplied, False
    if supplied is None or supplied == current:
        return current, False
    if request != "user":
        raise AttemptError("主体契约只能在用户明确调整生成意图后随 --request user 变更")
    state["requestedSubject"] = supplied
    return supplied, True


def record_attempt(
    workspace: Path,
    *,
    mode: str,
    request: str,
    candidate: str | None = None,
    decision: str | None = None,
    subject_mode: str | None = None,
    subject_count: int | None = None,
) -> dict[str, Any]:
    """Authorize and persist one request that will call ``generate_image``."""
    if mode not in MODES or request not in REQUESTS:
        raise AttemptError("未知档位或请求来源")
    state = _read_state(workspace, mode)
    attempts: list[dict[str, Any]] = state["attempts"]

    if request == "initial":
        if attempts:
            raise AttemptError("初始基准图已经生成；后续重生成必须来自用户选择")
    elif request == "auto":
        if mode != "quick":
            raise AttemptError("guided 档位不允许隐藏自动重试；请先展示候选并等待用户选择")
        if decision != "block":
            raise AttemptError("自动重试只适用于 analyze_reference 的明确 block")
        if state.get("automaticRetries", 0) >= 1:
            raise AttemptError("本轮 quick 自动重试已用完；请展示候选并等待用户选择")
        state["automaticRetries"] = int(state.get("automaticRetries", 0)) + 1
    else:  # user
        if not attempts:
            raise AttemptError("尚未生成初始基准图；请先使用 request=initial")
        state["cycle"] = int(state.get("cycle", 1)) + 1
        state["automaticRetries"] = 0

    contract, changed = _resolve_subject_contract(
        state,
        request=request,
        subject_mode=subject_mode,
        subject_count=subject_count,
    )

    attempt = {
        "number": len(attempts) + 1,
        "cycle": state["cycle"],
        "mode": mode,
        "request": request,
        "automaticRetries": state["automaticRetries"],
        "requestedSubject": contract,
    }
    if changed:
        attempt["subjectContractChangedByUser"] = True
    if candidate:
        attempt["candidate"] = candidate
    attempts.append(attempt)
    _write_state(workspace, state)
    return {
        "allowed": True,
        **attempt,
        "subjectMode": contract["mode"],
        "subjectCount": contract["count"],
        "statePath": str(state_path(workspace)),
    }


def adopt_candidate(
    workspace: Path,
    *,
    mode: str,
    candidate: str,
    subject_mode: str,
    subject_count: int,
    accept_subject_change: bool = False,
) -> dict[str, Any]:
    """Persist the user-approved subject result used by every video request."""
    state = _read_state(workspace, mode)
    if not state["attempts"]:
        raise AttemptError("没有已生成的候选图，不能锁定基准图")
    accepted_subject = _subject_contract(subject_mode, subject_count)
    requested_subject = _state_subject_contract(state)
    if requested_subject is None:
        # Compatibility for a legacy candidate.  The user is now
        # explicitly choosing its subject meaning, so that is the only safe
        # contract to persist.
        state["requestedSubject"] = accepted_subject
        requested_subject = accepted_subject
    subject_changed = accepted_subject != requested_subject
    if subject_changed and not accept_subject_change:
        raise AttemptError(
            "候选主体与生成前契约不一致；展示图片后由用户明确同意改变主体范围时，才可传 --accept-subject-change"
        )
    state["accepted"] = {
        "candidate": candidate,
        "subjectMode": accepted_subject["mode"],
        "subjectCount": accepted_subject["count"],
        "groupBehavior": "move_together" if accepted_subject["mode"] == "group" else None,
        "subjectChangedWithUserConfirmation": subject_changed,
    }
    _write_state(workspace, state)
    return {
        "accepted": True,
        "candidate": candidate,
        "subjectMode": accepted_subject["mode"],
        "subjectCount": accepted_subject["count"],
        "groupBehavior": state["accepted"]["groupBehavior"],
        "subjectChangedWithUserConfirmation": subject_changed,
        "statePath": str(state_path(workspace)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="基准图有限重试状态")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--mode", choices=MODES, default="guided")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--request", choices=REQUESTS)
    action.add_argument("--adopt", metavar="CANDIDATE")
    action.add_argument("--status", action="store_true")
    parser.add_argument("--candidate")
    parser.add_argument("--decision", choices=("pass", "warning", "block"))
    parser.add_argument("--subject-mode", choices=SUBJECT_MODES)
    parser.add_argument("--subject-count", type=int)
    parser.add_argument(
        "--accept-subject-change",
        action="store_true",
        help="仅在用户看图后明确同意把候选按不同主体契约采用时使用",
    )
    args = parser.parse_args()

    try:
        if args.status:
            result = _read_state(args.workspace, args.mode)
            result = {"statePath": str(state_path(args.workspace)), **result}
        elif args.adopt:
            if not args.subject_mode or args.subject_count is None:
                raise AttemptError("锁定基准图时必须传 --subject-mode 与 --subject-count")
            result = adopt_candidate(
                args.workspace,
                mode=args.mode,
                candidate=args.adopt,
                subject_mode=args.subject_mode,
                subject_count=args.subject_count,
                accept_subject_change=args.accept_subject_change,
            )
        else:
            result = record_attempt(
                args.workspace,
                mode=args.mode,
                request=args.request,
                candidate=args.candidate,
                decision=args.decision,
                subject_mode=args.subject_mode,
                subject_count=args.subject_count,
            )
    except AttemptError as exc:
        print(json.dumps({"allowed": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
