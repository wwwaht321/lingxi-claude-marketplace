"""Add an independent footer to an existing last section of an unpacked copy.

The caller must verify that the last section occupies one page. This script
writes OOXML and package relationships; it does not render or paginate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from lxml import etree as ET

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
XML = "http://www.w3.org/XML/1998/namespace"
NS = {"w": W, "r": R}


def node(tag, **attrs):
    elem = ET.Element(f"{{{W}}}{tag}")
    for key, value in attrs.items():
        elem.set(f"{{{W}}}{key}", str(value))
    return elem


def positive(value):
    result = int(value)
    if result <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return result


def run(text, args, page=False):
    r = node("r")
    pr = node("rPr")
    font = (args.page_font or args.font) if page else args.font
    latin = font if page else (args.latin_font or args.font)
    size = (args.page_size or args.size) if page else args.size
    pr.extend([node("rFonts", ascii=latin, hAnsi=latin, cs=latin, eastAsia=font),
               node("b", val="0"), node("i", val="0"), node("color", val="000000"),
               node("sz", val=size), node("szCs", val=size)])
    r.append(pr)
    t = node("t")
    t.text = text
    if text[:1].isspace() or text[-1:].isspace():
        t.set(f"{{{XML}}}space", "preserve")
    r.append(t)
    return r


def paragraph(text, align, args):
    p = node("p")
    pr = node("pPr")
    pr.extend([node("keepNext", val="0"), node("keepLines"),
               node("spacing", before=0, after=0, line=args.line, lineRule="exact"),
               node("ind", left=0, right=0, firstLine=0), node("jc", val=align)])
    p.extend([pr, run(text, args)])
    return p


def footer(args):
    root = ET.Element(f"{{{W}}}ftr", nsmap={"w": W})
    table = node("tbl")
    props = node("tblPr")
    props.extend([node("tblW", w=sum(args.widths), type="dxa"), node("jc", val="center")])
    borders = node("tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        borders.append(node(edge, val="single", sz=args.rule_size, color="000000", space=0)
                       if edge in ("top", "bottom") else node(edge, val="nil"))
    margins = node("tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        margins.append(node(edge, w=0, type="dxa"))
    props.extend([borders, node("tblLayout", type="fixed"), margins])
    grid = node("tblGrid")
    grid.extend(node("gridCol", w=width) for width in args.widths)
    row = node("tr")
    trpr = node("trPr")
    trpr.append(node("cantSplit"))
    row.append(trpr)
    for width, text, align in zip(args.widths, [args.left, args.right], ["left", "right"]):
        cell = node("tc")
        tcpr = node("tcPr")
        tcpr.append(node("tcW", w=width, type="dxa"))
        cell.extend([tcpr, paragraph(text, align, args)])
        row.append(cell)
    table.extend([props, grid, row])
    root.append(table)
    # Keep the editor's closing paragraph explicit instead of inheriting a full line.
    if args.page_align:
        p = node("p")
        pp = node("pPr")
        pp.extend([node("keepNext", val="0"), node("keepLines"),
                   node("spacing", before=0, after=0,
                        line=args.page_line or args.line, lineRule="exact"),
                   node("ind", left=0, right=0, firstLine=0),
                   node("jc", val=args.page_align)])
        p.append(pp)
        p.append(run("— ", args, page=True))
        field = node("fldSimple", instr=" PAGE ", dirty="true")
        field.append(run("1", args, page=True))
        p.extend([field, run(" —", args, page=True)])
        root.append(p)
    else:
        p = node("p")
        pp = node("pPr")
        pp.extend([node("keepNext", val="0"), node("snapToGrid", val="0"),
                   node("spacing", before=0, after=0, line=20, lineRule="exact"),
                   node("ind", left=0, right=0, firstLine=0)])
        mark = node("rPr")
        mark.extend([node("sz", val=2), node("szCs", val=2)])
        pp.append(mark)
        p.append(pp)
        root.append(p)
    return root


def xml_bytes(root):
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unpacked", type=Path)
    parser.add_argument("--left", required=True)
    parser.add_argument("--right", required=True)
    parser.add_argument("--widths", nargs=2, type=positive, required=True, metavar=("LEFT", "RIGHT"))
    parser.add_argument("--font", required=True)
    parser.add_argument("--latin-font")
    parser.add_argument("--size", type=positive, required=True, help="font size in half points")
    parser.add_argument("--line", type=positive, required=True, help="exact line height in DXA")
    parser.add_argument("--rule-size", type=positive, required=True, help="border width in eighth points")
    parser.add_argument("--footer-distance", type=positive, help="distance from bottom edge in DXA")
    parser.add_argument("--page-align", choices=["left", "center", "right"])
    parser.add_argument("--page-font")
    parser.add_argument("--page-size", type=positive)
    parser.add_argument("--page-line", type=positive)
    parser.add_argument("--allow-single-section", action="store_true",
                        help="use only when the entire document is one page")
    args = parser.parse_args()
    base = args.unpacked.resolve()
    docpath = base / "word/document.xml"
    relpath = base / "word/_rels/document.xml.rels"
    ctpath = base / "[Content_Types].xml"
    for path in (docpath, relpath, ctpath):
        if not path.is_file():
            parser.error(f"not an unpacked DOCX: missing {path.name}")
    doc = ET.parse(str(docpath))
    rels = ET.parse(str(relpath))
    types = ET.parse(str(ctpath))
    sections = doc.xpath("./w:body/w:p/w:pPr/w:sectPr | ./w:body/w:sectPr", namespaces=NS)
    if not sections or (len(sections) == 1 and not args.allow_single_section):
        parser.error("requires an existing independent last section; a one-page document may use --allow-single-section")
    last = sections[-1]
    size = last.find(f"{{{W}}}pgSz")
    margin = last.find(f"{{{W}}}pgMar")
    if size is None or margin is None:
        parser.error("resolve the last section's page size and margins before using this example")
    try:
        usable = int(size.get(f"{{{W}}}w")) - sum(int(margin.get(f"{{{W}}}{x}", "0")) for x in ("left", "right", "gutter"))
    except (ValueError, TypeError):
        parser.error("invalid last-section page width or margins")
    if sum(args.widths) > usable:
        parser.error(f"table width {sum(args.widths)} exceeds last-section content width {usable}")
    content = xml_bytes(footer(args))
    name = "footer_reference_" + hashlib.sha256(content).hexdigest()[:20] + ".xml"
    footpath = base / "word" / name
    if footpath.exists():
        parser_xml = ET.XMLParser(remove_blank_text=True)
        previous = ET.fromstring(footpath.read_bytes(), parser_xml)
        wanted = ET.fromstring(content, parser_xml)
        if ET.tostring(previous, method="c14n") != ET.tostring(wanted, method="c14n"):
            parser.error("footer part name conflicts with existing content")
    relation = next((x for x in rels.getroot()
                     if x.get("Type") == R + "/footer" and x.get("Target") == name), None)
    if relation is None:
        used = {x.get("Id") for x in rels.getroot()}
        number = 1
        while f"rIdReferenceFooter{number}" in used:
            number += 1
        relation = ET.SubElement(rels.getroot(), f"{{{PKG}}}Relationship",
                                 Id=f"rIdReferenceFooter{number}", Type=R + "/footer", Target=name)
    rid = relation.get("Id")
    partname = "/word/" + name
    if not any(x.get("PartName") == partname for x in types.getroot()):
        ET.SubElement(types.getroot(), f"{{{CT}}}Override", PartName=partname,
                      ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml")
    kinds = {"default"}
    title_page = last.find(f"{{{W}}}titlePg")
    if title_page is not None and title_page.get(f"{{{W}}}val", "1") not in ("0", "false", "off"):
        kinds.add("first")
    settings = base / "word/settings.xml"
    if settings.exists():
        even = ET.parse(str(settings)).find(f"{{{W}}}evenAndOddHeaders")
        if even is not None and even.get(f"{{{W}}}val", "1") not in ("0", "false", "off"):
            kinds.add("even")
    # Replace this section's footer references only. Earlier sections keep their parts.
    for ref in list(last.findall(f"{{{W}}}footerReference")):
        last.remove(ref)
    # Header/footer references precede page properties in sectPr.
    index = 0
    while index < len(last) and last[index].tag == f"{{{W}}}headerReference":
        index += 1
    for kind in ("default", "first", "even"):
        if kind in kinds:
            ref = node("footerReference", type=kind)
            ref.set(f"{{{R}}}id", rid)
            last.insert(index, ref)
            index += 1
    if args.footer_distance is not None:
        margin.set(f"{{{W}}}footer", str(args.footer_distance))
    writes = {footpath: content, relpath: xml_bytes(rels.getroot()),
              ctpath: xml_bytes(types.getroot()), docpath: xml_bytes(doc.getroot())}
    for path, value in writes.items():
        path.write_bytes(value)
    print(json.dumps({"ok": True, "section": len(sections), "footer_part": name,
                      "types": sorted(kinds), "table_width": sum(args.widths),
                      "page_count_verified": False}, ensure_ascii=False))


if __name__ == "__main__":
    main()
