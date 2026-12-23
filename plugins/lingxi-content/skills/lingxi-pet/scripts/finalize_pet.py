#!/usr/bin/env python3
"""One guarded delivery entrypoint for a completed lingxi-pet media build."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from character_profile import resolve_profile_path
from paths import ensure_user_dir


def adopted_reference(manifest_dir: Path, explicit: Path | None, user: Path) -> Path:
    """Resolve a durable reference without treating the workspace copy as durable."""
    existing = user / "reference.png"
    if existing.is_file():
        return existing
    if explicit is not None:
        return explicit.expanduser().resolve(strict=True)
    workspace = manifest_dir.expanduser().resolve().parent
    attempts = workspace / "reference" / "attempts.json"
    if attempts.is_file():
        state = json.loads(attempts.read_text(encoding="utf-8"))
        accepted = state.get("accepted") if isinstance(state, dict) else None
        candidate = accepted.get("candidate") if isinstance(accepted, dict) else None
        if isinstance(candidate, str) and candidate.strip():
            path = Path(candidate).expanduser()
            if not path.is_absolute():
                path = workspace / path
            return path.resolve(strict=True)
    raise ValueError("找不到已 adopt 的基准图；传 --reference，或在 workspace/reference/attempts.json 先完成 adopt")


def run_step(python: Path, scripts: Path, name: str, args: list[str]) -> dict[str, Any]:
    command = [str(python), str(scripts / args[0]), *args[1:]]
    result = subprocess.run(command, text=True, capture_output=True)
    return {"name": name, "ok": result.returncode == 0, "command": command,
            "stdout": result.stdout[-4000:], "stderr": result.stderr[-4000:]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pet-id", required=True)
    parser.add_argument("--manifest-dir", required=True, type=Path)
    parser.add_argument("--reference", type=Path, help="已 adopt 的基准图；省略时从 workspace/reference/attempts.json 自动解析")
    parser.add_argument("--character-profile", type=Path, default=None, help="角色档案 JSON；省略时自动查找 workspace/qa/character-profile.json")
    parser.add_argument("--display-name", required=True)
    parser.add_argument("--python", required=True, type=Path, help="预检返回的绝对解释器")
    parser.add_argument("--skip-soul", action="store_true", help="仅限用户明确要求跳过人设")
    parser.add_argument("--no-apply", action="store_true", help="只构建和校验，不热重载")
    args = parser.parse_args(argv)
    if not args.python.is_absolute() or not args.python.is_file():
        raise ValueError("--python 须为预检返回的存在的绝对解释器")
    info = ensure_user_dir(args.pet_id)
    user = Path(info["userDir"])
    reference = adopted_reference(args.manifest_dir, args.reference, user)
    workspace = args.manifest_dir.expanduser().resolve().parent
    profile_path = resolve_profile_path(workspace=workspace, explicit=args.character_profile)
    profile_args = ["--character-profile", str(profile_path)] if profile_path is not None else []
    scripts = Path(__file__).resolve().parent
    steps: list[tuple[str, list[str]]] = [
        ("persist-reference", ["persist_reference.py", "--pet-id", args.pet_id, "--reference", str(reference)]),
        ("build", ["build_pet_json.py", "--manifest-dir", str(args.manifest_dir), "--out", str(user),
                   "--pet-id", args.pet_id, "--display-name", args.display_name, "--default-activity", "idle",
                   "--merge", str(user / "pet.patch.json")]),
        ("readiness", ["action_readiness.py", "--pet", str(user / "pet.patch.json"), "--media-root", str(user)]),
        ("enrich", ["enrich_pet_patch.py", "--pet-id", args.pet_id, *profile_args]),
        ("enrich-check", ["enrich_pet_patch.py", "--pet-id", args.pet_id, "--check", "--strict-action-names", *profile_args]),
    ]
    if not args.skip_soul:
        steps.extend([
            ("soul", ["write_soul_patch.py", "--pet-id", args.pet_id, "--from-pet", *profile_args]),
            ("soul-check", ["write_soul_patch.py", "--pet-id", args.pet_id, "--check"]),
        ])
    steps.append(("bubbles", ["fill_base_mode_bubbles.py", "--pet-id", args.pet_id]))
    if not args.no_apply:
        steps.extend([
            ("apply-preflight", ["check_deps.py", "--profile", "config", "--host", "--phase", "apply", "--json"]),
            ("apply", ["apply_user_changes.py", "--pet-id", args.pet_id]),
        ])
    reports = []
    for name, command in steps:
        report = run_step(args.python, scripts, name, command)
        reports.append(report)
        if not report["ok"]:
            print(json.dumps({"ok": False, "petId": args.pet_id, "steps": reports,
                              "recovery": {"failedStep": name, "command": report["command"]}}, ensure_ascii=False))
            return 1
    print(json.dumps({"ok": True, "petId": args.pet_id, "userDir": str(user), "referencePath": str(user / "reference.png"), "steps": reports,
                      "applied": not args.no_apply, "soulSkipped": args.skip_soul}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2)
