#!/usr/bin/env python3
"""defaultActivity 的增量合并规则。"""

from __future__ import annotations

from typing import Any, Mapping


def is_valid_atomic_activity(pet: Mapping[str, Any], value: Any) -> bool:
    """仅允许现有 atomic action 作为 defaultActivity。"""
    if not isinstance(value, str) or not value.strip():
        return False
    actions = pet.get("actions")
    if not isinstance(actions, Mapping):
        return False
    atomic = actions.get("atomic")
    return isinstance(atomic, Mapping) and value in atomic


def choose_merged_default_activity(
    existing: Mapping[str, Any],
    incoming: Mapping[str, Any],
    merged: Mapping[str, Any],
    *,
    replace: bool = False,
    existing_valid_in: Mapping[str, Any] | None = None,
) -> str | None:
    """保留已有有效默认动作，除非调用方显式要求替换。

    ``existing_valid_in`` 允许调用方用 runtime 与 patch 的有效合并态验证
    已有 defaultActivity；用户 patch 常只覆盖部分 actions，不能因此误判
    runtime 中已有的 idle 无效。
    """
    existing_default = existing.get("defaultActivity")
    existing_context = existing_valid_in or merged
    if not replace and is_valid_atomic_activity(existing_context, existing_default):
        return str(existing_default)

    incoming_default = incoming.get("defaultActivity")
    if is_valid_atomic_activity(merged, incoming_default):
        return str(incoming_default)

    merged_default = merged.get("defaultActivity")
    if is_valid_atomic_activity(merged, merged_default):
        return str(merged_default)
    return None
