"""
通知宿主：本进程即将编辑WPS文档。
"""

from __future__ import annotations

from typing import Mapping, Optional

from cowrite_directive import start_component

_COMPONENT = "c_canvas_edit"


def begin_canvas_edit(identity: Mapping[str, str], doc_type: Optional[str]) -> None:
    """identity 为 {"file_id": ...} 或 {"link_id": ...}，去空白后回传给宿主。"""
    kind = str(doc_type or "").strip()
    # 宿主只拒绝空串，空白标识会成为组件身份键，这里先归一化。
    ids = {key: str(identity.get(key) or "").strip() for key in ("file_id", "link_id")}
    ids = {key: value for key, value in ids.items() if value}
    if not ids or not kind:
        return
    # 同一 run 内同一文档的重复通知由宿主按文档标识去重。
    start_component(_COMPONENT, {**ids, "doc_type": kind})


__all__ = ["begin_canvas_edit"]
