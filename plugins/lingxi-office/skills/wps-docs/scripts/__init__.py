"""
WPS Skill - wps-docs 共享脚本

drive / ap / dbsheet / mindmap 业务出口：``kdocs_bridge``。
``kdocs`` 仅会话目录与链接工具，不再提供 drive 工具函数。

使用方式：
    import sys
    sys.path.insert(0, "…/wps-docs/scripts")
    import kdocs_bridge

    result = kdocs_bridge.get_file_info(file_id="xxx")
"""

from .kdocs import SessionClient, WpsClient
from .wps_http import WpsSession

__all__ = [
    "SessionClient",
    "WpsClient",
    "WpsSession",
]