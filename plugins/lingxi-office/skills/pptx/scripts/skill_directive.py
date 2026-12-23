"""输出宿主会剥离的 skill 指令行。

协议见 lingxi-app-server/docs/skill-directive-technical-design.md。
"""

from __future__ import annotations

import json
import sys
from typing import Any, Mapping

_PREFIX = "::skill-directive::"


def emit(type_: str, payload: Mapping[str, Any]) -> None:
    """向宿主发送一条 type_ 指令。"""
    body = json.dumps(
        {"type": type_, "payload": dict(payload)},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    try:
        # 单次写出整行，避免并发输出交错。
        sys.stderr.write("%s %s\n" % (_PREFIX, body))
        sys.stderr.flush()
    except Exception:
        pass


__all__ = ["emit"]
