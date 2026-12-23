"""OPC 一致性校验：合并后自检，避免 PowerPoint 弹「需要修复」。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .merge import PresentationXML, collect_reachable, resolve_slide_order
from .opc import Package, rels_part_of, resolve_target


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, object] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "errors": self.errors,
            "warnings": self.warnings,
            "stats": self.stats,
        }


def validate(pkg: Package) -> Report:
    rep = Report()

    if "ppt/presentation.xml" not in pkg.parts:
        rep.errors.append("缺少 ppt/presentation.xml")
        return rep

    # ── 1. 关系目标存在性 + rId 唯一性 ───────────────────────────────────
    rels_parts = [n for n in pkg.parts if n.endswith(".rels")]
    dangling = 0
    dup_rid = 0
    for rp in rels_parts:
        owner = rp[: -len(".rels")].replace("/_rels/", "/")
        if rp == "_rels/.rels":
            owner = ""
        seen: set[str] = set()
        for r in pkg.read_rels(owner):
            if r.rid in seen:
                dup_rid += 1
                rep.errors.append(f"rId 重复：{rp} 中的 {r.rid}")
            seen.add(r.rid)
            if r.external:
                continue
            target = resolve_target(owner, r.target) if owner else r.target
            if target not in pkg.parts:
                dangling += 1
                rep.errors.append(f"关系目标缺失：{owner or '<root>'} --{r.rid}--> {r.target}")
    if dangling == 0:
        rep.stats["dangling_rels"] = 0
    if dup_rid == 0:
        rep.stats["duplicate_rids"] = 0

    # ── 2. 内容类型覆盖 ──────────────────────────────────────────────────
    uncovered = [
        n
        for n in pkg.parts
        if not n.endswith(".rels") and pkg.ct.type_of(n) is None
    ]
    for n in uncovered:
        rep.errors.append(f"缺少内容类型：{n}")
    rep.stats["parts_without_content_type"] = len(uncovered)

    ghost_overrides = [p for p in pkg.ct.overrides if p not in pkg.parts]
    for p in ghost_overrides:
        rep.warnings.append(f"Override 指向不存在的部件：/{p}")
    rep.stats["ghost_overrides"] = len(ghost_overrides)

    # ── 3. sldId / sldMasterId 唯一性与取值 ──────────────────────────────
    pres = PresentationXML(pkg.parts["ppt/presentation.xml"])
    sids = pres.sld_ids()
    id_list = [int(i) for i, _ in sids]
    if len(set(id_list)) != len(id_list):
        rep.errors.append("presentation.xml 中存在重复的 sldId")
    bad = [i for i in id_list if i < 256]
    if bad:
        rep.errors.append(f"sldId 小于 256（非法）：{bad}")

    mids = pres.master_ids()
    mid_list = [int(i) for i, _ in mids]
    if len(set(mid_list)) != len(mid_list):
        rep.errors.append("presentation.xml 中存在重复的 sldMasterId")
    bad_m = [i for i in mid_list if i < 2147483648]
    if bad_m:
        rep.errors.append(f"sldMasterId 小于 2^31（非法）：{bad_m}")
    if not mids:
        rep.errors.append("缺少 sldMasterIdLst（至少需要一个母版）")

    # ── 4. sldIdLst 引用的 slide 必须存在，且每个 slide 恰有一个 layout ──
    rels = {r.rid: r for r in pkg.read_rels("ppt/presentation.xml")}
    slides = resolve_slide_order(pkg)
    if len(slides) != len(sids):
        rep.errors.append(
            f"sldIdLst 有 {len(sids)} 项，但只解析到 {len(slides)} 个有效幻灯片"
        )
    for _sid, rid in sids:
        if rid not in rels:
            rep.errors.append(f"sldIdLst 引用了不存在的关系：{rid}")

    for s in slides:
        lays = pkg.rels_by_kind(s, "slideLayout")
        if len(lays) != 1:
            rep.errors.append(f"{s} 的 slideLayout 关系数量为 {len(lays)}（应为 1）")

    # ── 5. 图表必须带 externalData 关系 ──────────────────────────────────
    for n in sorted(p for p in pkg.parts if re.fullmatch(r"ppt/charts/chart\d+\.xml", p)):
        xml = pkg.parts[n].decode("utf-8")
        m = re.search(r'<c:externalData r:id="(rId\d+)"', xml)
        if not m:
            rep.warnings.append(f"{n} 未声明 c:externalData（图表将失去可编辑数据源）")
            continue
        if not any(r.rid == m.group(1) for r in pkg.read_rels(n)):
            rep.errors.append(f"{n} 的 externalData 关系 {m.group(1)} 不存在")

    # ── 6. 孤儿部件 ──────────────────────────────────────────────────────
    reach = collect_reachable(pkg, ["ppt/presentation.xml"])
    reach |= {rels_part_of(p) for p in reach}
    always = {"[Content_Types].xml", "_rels/.rels"}
    orphans = sorted(n for n in pkg.parts if n not in reach and n not in always)
    if orphans:
        rep.warnings.append(f"存在 {len(orphans)} 个孤儿部件（建议 --gc 回收）")
    rep.stats["orphans"] = len(orphans)

    # ── 7. 统计 ──────────────────────────────────────────────────────────
    rep.stats.update(
        {
            "slides": len(slides),
            "masters": len(mids),
            "layouts": len([n for n in pkg.parts if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n)]),
            "themes": len([n for n in pkg.parts if re.match(r"ppt/theme/theme\d+\.xml$", n)]),
            "charts": len([n for n in pkg.parts if re.match(r"ppt/charts/chart\d+\.xml$", n)]),
            "media": len([n for n in pkg.parts if n.startswith("ppt/media/")]),
            "fonts": len([n for n in pkg.parts if n.startswith("ppt/fonts/")]),
            "sldsz": list(pres.sld_size()),
            "parts_total": len(pkg.parts),
        }
    )
    return rep
