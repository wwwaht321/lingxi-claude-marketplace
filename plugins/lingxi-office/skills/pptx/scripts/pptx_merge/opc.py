"""OPC 底层：包读写、关系（rels）、内容类型（Content_Types）、部件命名分配。

只依赖标准库（zipfile + xml.etree），保证在无第三方依赖的环境下可直接运行。
"""
from __future__ import annotations

import posixpath
import re
import zipfile
from dataclasses import dataclass, replace
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

# ── 命名空间 ────────────────────────────────────────────────────────────────
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
PML_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
DML_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
ODR_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

# ── 关系类型 ────────────────────────────────────────────────────────────────
RT = {
    "slide": f"{ODR_NS}/slide",
    "slideLayout": f"{ODR_NS}/slideLayout",
    "slideMaster": f"{ODR_NS}/slideMaster",
    "theme": f"{ODR_NS}/theme",
    "image": f"{ODR_NS}/image",
    "chart": f"{ODR_NS}/chart",
    "package": f"{ODR_NS}/package",
    "notesSlide": f"{ODR_NS}/notesSlide",
    "notesMaster": f"{ODR_NS}/notesMaster",
    "tags": f"{ODR_NS}/tags",
    "font": f"{ODR_NS}/font",
    "hyperlinks": f"{ODR_NS}/hyperlink",
    "commentAuthors": f"{ODR_NS}/commentAuthors",
}
RT_BY_URI = {v: k for k, v in RT.items()}

XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def _attr(value: str) -> str:
    """属性值转义（含引号）。"""
    return escape(value, {'"': "&quot;"})

# ET 输出时使用的命名空间前缀
for _prefix, _uri in (
    ("", REL_NS),
    ("", CT_NS),
    ("p", PML_NS),
    ("a", DML_NS),
    ("r", ODR_NS),
):
    ET.register_namespace(_prefix, _uri)


def qn(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


# ── 关系 ────────────────────────────────────────────────────────────────────
@dataclass
class Rel:
    rid: str
    rtype: str
    target: str
    external: bool = False

    @property
    def kind(self) -> str:
        return RT_BY_URI.get(self.rtype, self.rtype.rsplit("/", 1)[-1])

    def copy(self) -> "Rel":
        return replace(self)


def rels_part_of(part: str) -> str:
    """给定部件名，返回其关系部件名。"""
    d, b = posixpath.split(part)
    return posixpath.join(d, "_rels", b + ".rels")


def part_of_rels(rels_part: str) -> str | None:
    """给定关系部件名，返回其宿主部件名（非 _rels 约定则返回 None）。"""
    d, b = posixpath.split(rels_part)
    if posixpath.basename(d) != "_rels":
        return None
    if not b.endswith(".rels"):
        return None
    return posixpath.join(posixpath.dirname(d), b[: -len(".rels")])


def resolve_target(owner_part: str, target: str) -> str:
    """把 rels 中的相对 Target 解析为包内绝对部件名。"""
    return posixpath.normpath(posixpath.join(posixpath.dirname(owner_part), target))


def relpath(from_part: str, to_part: str) -> str:
    """生成从 from_part 指向 to_part 的相对 Target（正斜杠，包内规范）。"""
    return posixpath.relpath(to_part, posixpath.dirname(from_part))


def _max_rid(rels: list[Rel]) -> int:
    mx = 0
    for r in rels:
        m = re.fullmatch(r"rId(\d+)", r.rid)
        if m:
            mx = max(mx, int(m.group(1)))
    return mx


# ── 内容类型 ────────────────────────────────────────────────────────────────
class ContentTypes:
    """维护 [Content_Types].xml 的 Default / Override 两类映射。"""

    def __init__(self) -> None:
        self.defaults: dict[str, str] = {}
        self.overrides: dict[str, str] = {}

    @classmethod
    def from_bytes(cls, data: bytes) -> "ContentTypes":
        ct = cls()
        root = ET.fromstring(data)
        for el in root:
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "Default":
                ext = (el.get("Extension") or "").lower()
                ct.defaults[ext] = el.get("ContentType") or ""
            elif tag == "Override":
                name = el.get("PartName") or ""
                ct.overrides[name.lstrip("/")] = el.get("ContentType") or ""
        return ct

    @staticmethod
    def _ext(part: str) -> str:
        return posixpath.splitext(part)[1].lstrip(".").lower()

    def type_of(self, part: str) -> str | None:
        """查询某部件的内容类型：先 Override，再按扩展名找 Default。"""
        if part in self.overrides:
            return self.overrides[part]
        return self.defaults.get(self._ext(part))

    def ensure(self, part: str, ctype: str) -> None:
        """保证 part 有正确的内容类型，尽量复用 Default，避免产生冗余 Override。"""
        cur = self.type_of(part)
        if cur == ctype:
            return
        ext = self._ext(part)
        if ext and self.defaults.get(ext) in (None, ctype):
            # 该扩展名没有 Default，或 Default 就是同一类型 → 走 Default 即可
            self.defaults[ext] = ctype
            self.overrides.pop(part, None)
            return
        self.overrides[part] = ctype

    def drop(self, part: str) -> None:
        self.overrides.pop(part, None)

    def to_bytes(self) -> bytes:
        # 手写序列化：保证使用默认命名空间（不用 ET 的 ns0 前缀），形态与 Office 一致
        lines = [XML_DECL, f'<Types xmlns="{CT_NS}">']
        for ext in sorted(self.defaults):
            lines.append(
                f'<Default Extension="{_attr(ext)}" ContentType="{_attr(self.defaults[ext])}"/>'
            )
        for part in sorted(self.overrides):
            lines.append(
                f'<Override PartName="/{_attr(part)}" ContentType="{_attr(self.overrides[part])}"/>'
            )
        lines.append("</Types>")
        return "\n".join(lines).encode("utf-8")


# ── 包 ──────────────────────────────────────────────────────────────────────
class Package:
    """内存中的 OPC 包：部件名 → 字节内容。"""

    def __init__(self) -> None:
        self.parts: dict[str, bytes] = {}
        self._order: list[str] = []
        self._ct: ContentTypes | None = None

    # -- 载入 / 保存 --------------------------------------------------------
    @classmethod
    def load(cls, path: str) -> "Package":
        pkg = cls()
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.filename.endswith("/"):
                    continue
                pkg.parts[info.filename] = z.read(info.filename)
                pkg._order.append(info.filename)
        return pkg

    def save(self, path: str) -> None:
        """写回 .pptx。Content_Types 重新序列化，其余部件原样落盘。"""
        if self._ct is not None:
            self.parts["[Content_Types].xml"] = self._ct.to_bytes()

        ordered: list[str] = ["[Content_Types].xml"]
        ordered += [n for n in self._order if n in self.parts and n != "[Content_Types].xml"]
        ordered += [n for n in self.parts if n not in ordered]

        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name in ordered:
                z.writestr(name, self.parts[name])

    # -- 内容类型 -----------------------------------------------------------
    @property
    def ct(self) -> ContentTypes:
        if self._ct is None:
            raw = self.parts.get("[Content_Types].xml")
            if raw is None:
                raise ValueError("包内缺少 [Content_Types].xml")
            self._ct = ContentTypes.from_bytes(raw)
        return self._ct

    # -- 关系 ---------------------------------------------------------------
    def has_rels(self, part: str) -> bool:
        return rels_part_of(part) in self.parts

    def read_rels(self, part: str) -> list[Rel]:
        name = rels_part_of(part)
        raw = self.parts.get(name)
        if raw is None:
            return []
        root = ET.fromstring(raw)
        out: list[Rel] = []
        for el in root:
            if el.tag.rsplit("}", 1)[-1] != "Relationship":
                continue
            out.append(
                Rel(
                    rid=el.get("Id") or "",
                    rtype=el.get("Type") or "",
                    target=el.get("Target") or "",
                    external=(el.get("TargetMode") == "External"),
                )
            )
        return out

    def write_rels(self, part: str, rels: list[Rel]) -> None:
        name = rels_part_of(part)
        if not rels:
            self.parts.pop(name, None)
            return
        lines = [XML_DECL, f'<Relationships xmlns="{REL_NS}">']
        for r in rels:
            mode = ' TargetMode="External"' if r.external else ""
            lines.append(
                f'<Relationship Id="{_attr(r.rid)}" Type="{_attr(r.rtype)}" '
                f'Target="{_attr(r.target)}"{mode}/>'
            )
        lines.append("</Relationships>")
        self.parts[name] = "\n".join(lines).encode("utf-8")

    def rels_by_kind(self, part: str, kind: str) -> list[Rel]:
        want = RT.get(kind)
        return [r for r in self.read_rels(part) if want is not None and r.rtype == want]

    def next_rid(self, part: str) -> str:
        return f"rId{_max_rid(self.read_rels(part)) + 1}"

    # -- 部件增删 -----------------------------------------------------------
    def add_part(self, name: str, data: bytes) -> None:
        self.parts[name] = data

    def remove_part(self, name: str) -> None:
        self.parts.pop(name, None)
        self.parts.pop(rels_part_of(name), None)
        if self._ct is not None:
            self._ct.drop(name)

    def allocate(self, directory: str, stem: str, ext: str) -> str:
        """在 directory 下分配一个不与现有部件冲突的 `<stem>N<ext>` 名字。"""
        i = 1
        while True:
            cand = posixpath.join(directory, f"{stem}{i}{ext}")
            if cand not in self.parts:
                return cand
            i += 1

    # -- 便捷查询 -----------------------------------------------------------
    def slide_parts(self) -> list[str]:
        """按文件名序号排序的幻灯片部件（与展示顺序无关）。"""
        out = [n for n in self.parts if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        return sorted(out, key=lambda n: int(re.search(r"(\d+)", posixpath.basename(n)).group(1)))

    def content_type_name(self, part: str) -> str:
        return (self.ct.type_of(part) or "").rsplit(".", 1)[-1]
