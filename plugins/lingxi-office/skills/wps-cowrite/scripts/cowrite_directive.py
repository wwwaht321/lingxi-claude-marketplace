"""
向宿主发送 skill 指令。

宿主从 bash 输出流中剥离以 ``::skill-directive::`` 开头的整行，翻译为界面组件，
这些行不会出现在模型可见的输出里。协议见 lingxi-app-server
docs/skill-directive-technical-design.md。
"""

from __future__ import annotations

import json
import sys
from typing import Any, Mapping

_PREFIX = "::skill-directive::"


def start_component(type_: str, payload: Mapping[str, Any]) -> None:
    """请求宿主打开一个 type_ 组件；同一组件的重复请求由宿主按 payload 去重。"""
    body = json.dumps(
        {"type": type_, "payload": dict(payload)},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    try:
        # 单次 write 写出整行，保证多线程并发输出时不被拆散。
        sys.stderr.write("%s %s\n" % (_PREFIX, body))
        sys.stderr.flush()
    except Exception:
        pass


__all__ = ["start_component"]
