"""URL path handling copied from the ET HTTP utilities."""
import re
import urllib.parse

_RESOURCE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def validate_resource_id(value: str, *, name: str = "id") -> str:
    """校验资源 ID 是否合法（仅字母数字 / 下划线 / 短横线，1-128 字符）。"""
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串")
    if not _RESOURCE_ID_RE.match(value):
        raise ValueError(f"非法 {name}: {value!r}（仅允许字母数字/下划线/短横线，最长 128 字符）")
    return value


def path_segment(value: str | int, *, name: str = "id") -> str:
    """将值转为安全的 URL 路径片段。

    - int：转为字符串，拒绝负数
    - str：常见 WPS ID（字母数字/_/-，≤128）原样返回；
      其它字符在拒绝路径注入符号（/ \\ ? # % ..）后做 URL 编码，
    """
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"非法 {name}: {value}（不允许负数）")
        return str(value)
    s = str(value).strip()
    if not s:
        raise ValueError(f"非法 {name}: 空字符串")
    if _RESOURCE_ID_RE.match(s):
        return s
    for ch in ("/", "\\", "?", "#", "%"):
        if ch in s:
            raise ValueError(f"非法 {name}: {value!r}（包含不允许的字符: {ch!r}）")
    if ".." in s:
        raise ValueError(f"非法 {name}: {value!r}（包含不允许的字符: '..'）")
    return urllib.parse.quote(s, safe="")
