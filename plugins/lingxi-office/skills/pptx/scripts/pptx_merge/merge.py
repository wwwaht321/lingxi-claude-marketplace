"""合并核心：统一部件搬运器、master 移植、页序控制、孤儿部件回收。"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

from .opc import (
    Package,
    Rel,
    RT,
    relpath,
    rels_part_of,
    resolve_target,
)
from xml.etree import ElementTree as ET
from xml.sax.saxutils import unescape

SLIDE_RE = re.compile(r"ppt/slides/slide\d+\.xml$")


# ═══════════════════════════════════════════════════════════════════════════
# presentation.xml 的字符串级读写（避免 ET 重序列化破坏命名空间前缀）
# ═══════════════════════════════════════════════════════════════════════════
class PresentationXML:
    """对 presentation.xml 做最小化的字符串级编辑。

    选择字符串而非 ElementTree，是为了不重写命名空间前缀、不破坏
    mc:Ignorable / p14 等扩展标记。
    """

    def __init__(self, raw: bytes) -> None:
        self.text = raw.decode("utf-8")

    def to_bytes(self) -> bytes:
        return self.text.encode("utf-8")

    # -- sldIdLst ----------------------------------------------------------
    def _block(self, tag: str) -> tuple[int, int] | None:
        m = re.search(rf"<p:{tag}>.*?</p:{tag}>", self.text, re.S)
        return (m.start(), m.end()) if m else None

    def _id_list(self, list_tag: str, tag: str) -> list[tuple[str, str]]:
        """读 <p:{list_tag}> 里每个 <p:{tag}> 的 (id, r:id)。

        关系 Id 按 OPC 规范可以是任意字符串（如骨架复制页的 rIdRm1），
        属性顺序也不固定，所以先取整个标签再分别读属性。
        """
        m = re.search(rf"<p:{list_tag}>(.*?)</p:{list_tag}>", self.text, re.S)
        if not m:
            return []
        out = []
        for attrs in re.findall(rf"<p:{tag}\b([^>]*)>", m.group(1)):
            i = re.search(r'(?<![:\w])id="(\d+)"', attrs)
            r = re.search(r'\br:id="([^"]+)"', attrs)
            if i and r:
                out.append((i.group(1), r.group(1)))
        return out

    def sld_ids(self) -> list[tuple[str, str]]:
        """返回 [(sldId, rId)]，顺序即展示顺序。"""
        return self._id_list("sldIdLst", "sldId")

    def master_ids(self) -> list[tuple[str, str]]:
        return self._id_list("sldMasterIdLst", "sldMasterId")

    @staticmethod
    def _render_sld(items: list[tuple[str, str]]) -> str:
        inner = "".join(f'<p:sldId id="{i}" r:id="{r}"/>' for i, r in items)
        return f"<p:sldIdLst>{inner}</p:sldIdLst>"

    def set_sld_ids(self, items: list[tuple[str, str]]) -> None:
        blk = self._block("sldIdLst")
        new = self._render_sld(items)
        if blk:
            self.text = self.text[: blk[0]] + new + self.text[blk[1] :]
        else:
            # 插到 sldMasterIdLst 之后（schema 顺序要求）
            m = re.search(r"</p:sldMasterIdLst>", self.text)
            pos = m.end() if m else self.text.find(">") + 1
            self.text = self.text[:pos] + new + self.text[pos:]

    def set_master_ids(self, items: list[tuple[str, str]]) -> None:
        inner = "".join(f'<p:sldMasterId id="{i}" r:id="{r}"/>' for i, r in items)
        new = f"<p:sldMasterIdLst>{inner}</p:sldMasterIdLst>"
        blk = self._block("sldMasterIdLst")
        if blk:
            self.text = self.text[: blk[0]] + new + self.text[blk[1] :]
        else:
            m = re.search(r"<p:presentation[^>]*>", self.text)
            pos = m.end() if m else self.text.find(">") + 1
            self.text = self.text[:pos] + new + self.text[pos:]

    # -- 画布尺寸 ----------------------------------------------------------
    def sld_size(self) -> tuple[int, int]:
        m = re.search(r'<p:sldSz cx="(\d+)" cy="(\d+)"', self.text)
        if not m:
            return (0, 0)
        return (int(m.group(1)), int(m.group(2)))


# ═══════════════════════════════════════════════════════════════════════════
# 统一部件搬运器
# ═══════════════════════════════════════════════════════════════════════════
@dataclass
class TransportReport:
    copied: dict[str, str] = field(default_factory=dict)  # 源部件 -> 新部件
    by_kind: dict[str, int] = field(default_factory=dict)

    def note(self, kind: str) -> None:
        self.by_kind[kind] = self.by_kind.get(kind, 0) + 1


class Transporter:
    """把源包中的部件搬到目标包，自动处理命名冲突、内容类型与关系重写。

    设计要点：media、chart、embeddings、tags、notesSlide 等在合并视角下是同一种
    东西——「被 rels 引用的叶子部件」。因此统一走一条通路：
        分配新名 → 拷贝字节 → 登记内容类型 → 递归搬运其自身 rels 指向的部件
    递归天然覆盖 chart → embeddings、notesSlide → notesMaster 这类两层依赖，
    并用 rename 映射做环保护（notesSlide 会反向引用 slide）。
    """

    def __init__(self, src: Package, dst: Package) -> None:
        self.src = src
        self.dst = dst
        self.rename: dict[str, str] = {}
        self.report = TransportReport()
        self._src_ct = src.ct

    def transport(self, part: str) -> str:
        if part in self.rename:
            return self.rename[part]
        if part not in self.src.parts:
            raise KeyError(f"源包中不存在部件: {part}")

        new = self._allocate_like(part)
        self.rename[part] = new
        self.dst.parts[new] = self.src.parts[part]

        ctype = self._src_ct.type_of(part)
        if ctype:
            self.dst.ct.ensure(new, ctype)

        rels = self.src.read_rels(part)
        if rels:
            new_rels: list[Rel] = []
            for r in rels:
                if r.external:
                    new_rels.append(r.copy())
                    continue
                target = resolve_target(part, r.target)
                if target not in self.src.parts:
                    # 源包本身就有悬空关系：保留原样，交给校验阶段报错
                    new_rels.append(r.copy())
                    continue
                new_target = self.transport(target)
                new_rels.append(Rel(r.rid, r.rtype, relpath(new, new_target), False))
            self.dst.write_rels(new, new_rels)

        kind = self._kind_of(part)
        self.report.copied[part] = new
        self.report.note(kind)
        return new

    # -- 内部 --------------------------------------------------------------
    def _allocate_like(self, part: str) -> str:
        d, b = posixpath.split(part)
        stem, ext = posixpath.splitext(b)
        m = re.fullmatch(r"([A-Za-z_]+?)(\d+)", stem)
        if m:
            return self.dst.allocate(d, m.group(1), ext)
        # 无序号部件（如 notesMaster1 已覆盖；这里兜底加序号）
        return self.dst.allocate(d, stem, ext)

    def _kind_of(self, part: str) -> str:
        d = posixpath.dirname(part)
        b = posixpath.basename(part)
        if d == "ppt/slides":
            return "slide"
        if d == "ppt/slideLayouts":
            return "slideLayout"
        if d == "ppt/slideMasters":
            return "slideMaster"
        if d == "ppt/theme":
            return "theme"
        if d == "ppt/media":
            return "media"
        if d == "ppt/charts":
            return "chart"
        if d == "ppt/embeddings":
            return "embeddings"
        if d == "ppt/tags":
            return "tags"
        if d == "ppt/notesSlides":
            return "notesSlide"
        if d == "ppt/notesMasters":
            return "notesMaster"
        return b


# ═══════════════════════════════════════════════════════════════════════════
# 可达性 / 孤儿回收
# ═══════════════════════════════════════════════════════════════════════════
ROOT_RELS = "_rels/.rels"
ALWAYS_KEEP = {"[Content_Types].xml", ROOT_RELS}


def _root_rels(pkg: Package) -> list[Rel]:
    raw = pkg.parts.get(ROOT_RELS)
    if raw is None:
        return []
    root = ET.fromstring(raw)
    out = []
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


def collect_reachable(pkg: Package, roots: list[str]) -> set[str]:
    """从 roots 出发沿 rels 求可达部件闭包。"""
    seen: set[str] = set()
    stack = list(roots)

    def push(owner: str, target: str) -> None:
        t = resolve_target(owner, target) if owner else target
        if t not in seen:
            stack.append(t)

    for r in _root_rels(pkg):
        if not r.external:
            push("", r.target)

    while stack:
        p = stack.pop()
        if p in seen or p not in pkg.parts:
            continue
        seen.add(p)
        for r in pkg.read_rels(p):
            if not r.external:
                push(p, r.target)
    return seen


def garbage_collect(pkg: Package, roots: list[str] | None = None) -> list[str]:
    """删除不可达部件及其关系部件，返回被删除的部件列表。"""
    roots = roots or ["ppt/presentation.xml"]
    reach = collect_reachable(pkg, roots)
    keep = set(reach) | ALWAYS_KEEP
    keep |= {rels_part_of(p) for p in reach}

    orphans = sorted(n for n in pkg.parts if n not in keep)
    for n in orphans:
        pkg.parts.pop(n, None)
        pkg.ct.drop(n)
    return orphans


# ═══════════════════════════════════════════════════════════════════════════
# 页序控制
# ═══════════════════════════════════════════════════════════════════════════
def resolve_slide_order(pkg: Package) -> list[str]:
    """按 presentation.xml 的 sldIdLst 返回展示顺序的 slide 部件名。"""
    pres = PresentationXML(pkg.parts["ppt/presentation.xml"])
    rels = {r.rid: r for r in pkg.read_rels("ppt/presentation.xml")}
    out: list[str] = []
    for _sid, rid in pres.sld_ids():
        r = rels.get(rid)
        if r and not r.external:
            out.append(resolve_target("ppt/presentation.xml", r.target))
    return out


def _parse_page_spec(spec: str | None) -> set[int]:
    if not spec:
        return set()
    out: set[int] = set()
    for chunk in re.split(r"[,\s]+", spec.strip()):
        if not chunk:
            continue
        if "-" in chunk:
            a, b = chunk.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(chunk))
    return out

# ═══════════════════════════════════════════════════════════════════════════
# 最终页序描述（--layout）
#
# 语义刻意设计成「最终成品从上到下长什么样」的字面描述，而不是插入偏移量。
# 插入偏移（insert-after N）在连续插入时会不断改变后续页号，是模型搞混页序的
# 主要来源；字面枚举没有偏移概念，写错也只会是「漏页/重复/越界」，可被校验拦住。
# ═══════════════════════════════════════════════════════════════════════════
LAYOUT_TOKEN_RE = re.compile(r"^([TGtg])(\d+)$")

LAYOUT_HINT = (
    "提示：--layout 描述的是【最终成品从上到下的页序】：\n"
    "      T = 模板页（merge 的第 1 个参数，1-based）\n"
    "      G = 生成件页（merge 的第 2 个参数，1-based）\n"
    '      例：--layout "T1,G1,G2,T2" 表示 模板第1页 → 生成件第1页 → 生成件第2页 → 模板第2页。'
)

def parse_layout(spec: str, base_total: int, insert_total: int) -> list[tuple[str, int]]:
    """解析最终页序描述，返回 [(kind, idx)]，kind ∈ {"T", "G"}。

    要求 T 与 G 各自恰好覆盖 1..N 的全部页号各一次：漏页、重复、越界都会
    直接报错，而不是静默产出一份顺序可疑的文件。
    """
    tokens = [t for t in re.split(r"[,\s]+", spec.strip()) if t]
    if not tokens:
        raise ValueError("--layout 为空。\n" + LAYOUT_HINT)

    plan: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    errors: list[str] = []

    for tok in tokens:
        m = LAYOUT_TOKEN_RE.match(tok)
        if not m:
            errors.append(f"{tok!r} 不是合法页标记（应形如 T1 或 G2）")
            continue
        kind = m.group(1).upper()
        idx = int(m.group(2))
        total, name = (base_total, "模板") if kind == "T" else (insert_total, "生成件")
        if idx < 1 or idx > total:
            errors.append(f"{tok} 越界（{name}共 {total} 页）")
            continue
        if (kind, idx) in seen:
            errors.append(f"{tok} 重复出现")
            continue
        seen.add((kind, idx))
        plan.append((kind, idx))

    for kind, name, total in (("T", "模板", base_total), ("G", "生成件", insert_total)):
        missing = [f"{kind}{i}" for i in range(1, total + 1) if (kind, i) not in seen]
        if missing:
            errors.append(
                f"{name}以下页未出现在 --layout 中：{', '.join(missing)}（{name}共 {total} 页）"
            )

    if errors:
        raise ValueError("--layout 有误：\n  · " + "\n  · ".join(errors) + "\n" + LAYOUT_HINT)
    return plan

def default_layout(base_total: int, insert_total: int) -> list[tuple[str, int]]:
    """省略 --layout 时的默认页序：模板全部页在前，生成件全部页追加在后。"""
    return [("T", i) for i in range(1, base_total + 1)] + [
        ("G", i) for i in range(1, insert_total + 1)
    ]

def format_plan(plan: list[tuple[str, int]]) -> str:
    return ",".join(f"{k}{i}" for k, i in plan)


@dataclass
class MergeOptions:
    layout: str | None = None  # 最终页序描述；None = 模板全部页 + 生成件追加在后
    gc: bool = True
    dry_run: bool = False  # 只计算不落盘


@dataclass
class MergeResult:
    output: str
    plan: str = ""  # 实际采用的页序描述
    order: list[str] = field(default_factory=list)  # 最终页序预览（含来源与首行文本）
    base_slides_kept: int = 0
    inserted_slides: int = 0
    final_slides: int = 0
    transported: dict[str, int] = field(default_factory=dict)
    removed_parts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sldsz: tuple[int, int] = (0, 0)



def _apply_layout(
    base: Package,
    base_order: list[str],
    new_slides: list[str],
    plan: list[tuple[str, int]],
) -> None:
    """按最终页序重建 base 的 sldIdLst：T 页复用原 sldId/rId，G 页新建并挂 rel。"""
    pres = PresentationXML(base.parts["ppt/presentation.xml"])
    rels = base.read_rels("ppt/presentation.xml")

    rid_to_part = {
        r.rid: resolve_target("ppt/presentation.xml", r.target)
        for r in rels
        if not r.external
    }
    pair_of_part: dict[str, tuple[str, str]] = {}
    for sid, rid in pres.sld_ids():
        part = rid_to_part.get(rid)
        if part:
            pair_of_part[part] = (sid, rid)

    used_rid = {r.rid for r in rels}
    rid_num = max(
        [int(m.group(1)) for r in rels if (m := re.fullmatch(r"rId(\d+)", r.rid))] or [0]
    )
    max_sid = max([int(i) for i, _ in pres.sld_ids()] or [255])

    items: list[tuple[str, str]] = []
    for kind, idx in plan:
        if kind == "T":
            part = base_order[idx - 1]
            pair = pair_of_part.get(part)
            if pair is None:
                raise ValueError(f"模板第 {idx} 页缺少 sldId 关系，无法排入最终页序")
            items.append(pair)
            continue

        part = new_slides[idx - 1]
        rid_num += 1
        rid = f"rId{rid_num}"
        while rid in used_rid:
            rid_num += 1
            rid = f"rId{rid_num}"
        used_rid.add(rid)
        rels.append(Rel(rid, RT["slide"], relpath("ppt/presentation.xml", part), False))
        max_sid += 1
        items.append((str(max_sid), rid))

    pres.set_sld_ids(items)
    base.parts["ppt/presentation.xml"] = pres.to_bytes()
    base.write_rels("ppt/presentation.xml", rels)


def _register_masters(base: Package, src_masters: list[str], new_masters: list[str]) -> None:
    pres = PresentationXML(base.parts["ppt/presentation.xml"])
    rels = base.read_rels("ppt/presentation.xml")

    rid_num = max(
        [int(m.group(1)) for r in rels if (m := re.fullmatch(r"rId(\d+)", r.rid))] or [0]
    )
    items = list(pres.master_ids())
    max_mid = max([int(i) for i, _ in items] or [2147483647])

    for new_master in new_masters:
        rid_num += 1
        rid = f"rId{rid_num}"
        rels.append(
            Rel(rid, RT["slideMaster"], relpath("ppt/presentation.xml", new_master), False)
        )
        max_mid += 1
        items.append((str(max_mid), rid))

    pres.set_master_ids(items)
    base.parts["ppt/presentation.xml"] = pres.to_bytes()
    base.write_rels("ppt/presentation.xml", rels)


def _resolve_insert_masters(ins: Package, slides: list[str]) -> list[str]:
    """经 slide → slideLayout → slideMaster 求出涉及的 master（去重保序）。"""
    seen: dict[str, None] = {}
    for s in slides:
        for lr in ins.rels_by_kind(s, "slideLayout"):
            lay = resolve_target(s, lr.target)
            for mr in ins.rels_by_kind(lay, "slideMaster"):
                seen.setdefault(resolve_target(lay, mr.target), None)
    return list(seen)


EXT_NS = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"
VT_NS = "http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"


def _slide_title(pkg: Package, part: str) -> str:
    """取幻灯片中第一个非空 <a:t> 文本作为标题（app.xml 仅作展示用）。

    直接返回 XML 中的原始（已转义）文本，便于原样写回。
    """
    raw = pkg.parts.get(part)
    if raw is None:
        return ""
    for m in re.finditer(r"<a:t>(.*?)</a:t>", raw.decode("utf-8"), re.S):
        if m.group(1).strip():
            return m.group(1)
    return ""


def _theme_names(pkg: Package) -> list[str]:
    out = []
    for n in sorted(p for p in pkg.parts if re.fullmatch(r"ppt/theme/theme\d+\.xml", p)):
        m = re.search(r'<a:theme[^>]*name="([^"]*)"', pkg.parts[n].decode("utf-8"))
        out.append(m.group(1) if m else "")
    return out


def _touch_app_props(pkg: Package, slide_count: int) -> None:
    """重建 docProps/app.xml 的 HeadingPairs / TitlesOfParts，保持自洽。

    这些字段是非权威元数据，PowerPoint 打开时会自行重算；但计数与向量长度
    不一致会让第三方解析器读到矛盾信息，因此按实际内容重建。
    采用字符串级替换以保留 app.xml 的其余字段；失败时退化为只更新 <Slides>。
    """
    raw = pkg.parts.get("docProps/app.xml")
    if raw is None:
        return
    text = raw.decode("utf-8")
    try:
        hp_m = re.search(r"<HeadingPairs>.*?</HeadingPairs>", text, re.S)
        tp_m = re.search(r"<TitlesOfParts>.*?</TitlesOfParts>", text, re.S)
        if not hp_m or not tp_m:
            raise ValueError("缺少 HeadingPairs/TitlesOfParts")

        pairs = re.findall(
            r"<vt:lpstr>(.*?)</vt:lpstr>\s*(?:</vt:variant>\s*<vt:variant>\s*)?"
            r"<vt:i4>(\d+)</vt:i4>",
            hp_m.group(0),
            re.S,
        )
        titles = re.findall(r"<vt:lpstr>(.*?)</vt:lpstr>", tp_m.group(0), re.S)

        fonts: list[str] = []
        offset = 0
        for name, cnt in pairs:
            n = int(cnt)
            if unescape(name) == "已用的字体":
                fonts = titles[offset : offset + n]
            offset += n

        themes = _theme_names(pkg)
        slides = [_slide_title(pkg, p) for p in resolve_slide_order(pkg)]
        notes = len(
            [n for n in pkg.parts if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", n)]
        )

        groups = [
            (n, v)
            for n, v in (("已用的字体", fonts), ("主题", themes), ("幻灯片标题", slides))
            if v
        ]
        flat = [x for _, v in groups for x in v]

        variants = "".join(
            f"<vt:variant><vt:lpstr>{name}</vt:lpstr></vt:variant>"
            f"<vt:variant><vt:i4>{len(v)}</vt:i4></vt:variant>"
            for name, v in groups
        )
        hp_new = (
            f'<HeadingPairs><vt:vector size="{len(groups) * 2}" baseType="variant">'
            f"{variants}</vt:vector></HeadingPairs>"
        )
        tp_new = (
            f'<TitlesOfParts><vt:vector size="{len(flat)}" baseType="lpstr">'
            + "".join(f"<vt:lpstr>{t}</vt:lpstr>" for t in flat)
            + "</vt:vector></TitlesOfParts>"
        )

        text = text[: hp_m.start()] + hp_new + text[hp_m.end() :]
        tp_m = re.search(r"<TitlesOfParts>.*?</TitlesOfParts>", text, re.S)
        text = text[: tp_m.start()] + tp_new + text[tp_m.end() :]
        text = re.sub(r"<Slides>\d+</Slides>", f"<Slides>{slide_count}</Slides>", text)
        text = re.sub(r"<Notes>\d+</Notes>", f"<Notes>{notes}</Notes>", text)
        pkg.parts["docProps/app.xml"] = text.encode("utf-8")
        return
    except Exception:
        pass

    text = re.sub(r"<Slides>\d+</Slides>", f"<Slides>{slide_count}</Slides>", text)
    pkg.parts["docProps/app.xml"] = text.encode("utf-8")
def merge(base_path: str, insert_path: str, out_path: str, options: MergeOptions) -> MergeResult:
    base = Package.load(base_path)
    ins = Package.load(insert_path)
    result = MergeResult(output=out_path)

    # ── 1. 解析最终页序 ───────────────────────────────────────────────
    base_order = resolve_slide_order(base)
    ins_order = resolve_slide_order(ins)
    if not base_order:
        raise ValueError("base 包中未解析到任何幻灯片")
    if not ins_order:
        raise ValueError("insert 包中未解析到任何幻灯片")

    plan = (
        parse_layout(options.layout, len(base_order), len(ins_order))
        if options.layout
        else default_layout(len(base_order), len(ins_order))
    )
    result.plan = format_plan(plan)
    result.base_slides_kept = len(base_order)

    # ── 2. 画布尺寸检查：始终沿用 base 的画布 ────────────────────────────
    base_sz = PresentationXML(base.parts["ppt/presentation.xml"]).sld_size()
    ins_sz = PresentationXML(ins.parts["ppt/presentation.xml"]).sld_size()
    if base_sz != ins_sz:
        result.warnings.append(
            f"画布尺寸不一致：base={base_sz[0]}x{base_sz[1]}，insert={ins_sz[0]}x{ins_sz[1]}"
            "（沿用 base 的画布，内容按绝对坐标放置，不会自动缩放）"
        )
    result.sldsz = base_sz

    # ── 3. 搬运 insert 的页与其依赖部件 ──────────────────────────────────
    tp = Transporter(ins, base)
    for master in _resolve_insert_masters(ins, ins_order):
        tp.transport(master)  # 递归带走该 master 的全部 layout 与 theme
    new_slides = [tp.transport(s) for s in ins_order]
    result.inserted_slides = len(new_slides)
    result.transported = dict(tp.report.by_kind)

    # ── 4. 注册 master 与页序 ────────────────────────────────────────────
    src_masters = _resolve_insert_masters(ins, ins_order)
    _register_masters(base, src_masters, [tp.rename[m] for m in src_masters])
    _apply_layout(base, base_order, new_slides, plan)

    # ── 5. 孤儿部件回收 ──────────────────────────────────────────────────
    if options.gc:
        result.removed_parts = garbage_collect(base)

    # ── 6. 元数据与页序预览 ──────────────────────────────────────────────
    final_order = resolve_slide_order(base)
    result.final_slides = len(final_order)
    _touch_app_props(base, result.final_slides)

    base_titles = {i + 1: _slide_title(base, p) for i, p in enumerate(base_order)}
    ins_titles = {i + 1: _slide_title(base, p) for i, p in enumerate(new_slides)}
    for pos, (kind, idx) in enumerate(plan, 1):
        title = unescape((base_titles if kind == "T" else ins_titles).get(idx, ""))
        title = " ".join(title.split())
        result.order.append(f"{pos:>3}. {kind}{idx:<4}{title[:30] or '(无文本)'}")

    if not options.dry_run:
        base.save(out_path)
    return result
