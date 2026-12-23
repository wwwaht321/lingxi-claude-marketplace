"""Deterministic, fail-closed quality gates for explicit fixed-A4 HTML pages.

Source geometry is CSS pixels with top-left origin. PDF geometry is converted
from points/bottom-left into points/top-left before matching. No model calls.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import time
import unicodedata


DOM_SCRIPT = Path(__file__).with_name("qc_dom.js").read_text(encoding="utf-8")
A4 = (210 * 72 / 25.4, 297 * 72 / 25.4)
PT_TOLERANCE = 2.0


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def finding(rule, status, *, page=None, element=None, expected=None, actual=None, severity="error"):
    return dict(rule=rule, status=status, page=page, element=element,
                expected=expected, actual=actual, severity=severity)


def summarize(checks, scope="full"):
    # Deduplicate by rule/page/element, preserving evidence and bounded reports.
    unique = {}
    for check in checks:
        key = (check["rule"], check.get("page"), check.get("element"), check["status"], check.get("severity", "error"))
        unique.setdefault(key, check)
    checks = list(unique.values())
    bad = [c for c in checks if c["status"] in ("fail", "unknown") and c.get("severity") != "warning"]
    status = "fail" if any(c["status"] == "fail" for c in bad) else "unknown" if bad else "pass"
    return {"schemaVersion": 1, "profile": "fixed-a4-v1", "scope": scope, "status": status,
            "accepted": scope == "full" and status == "pass", "checks": checks,
            "counts": {s: sum(c["status"] == s for c in checks) for s in ("pass", "fail", "unknown", "not_applicable")},
            "limits": ["No factual, image-semantic or aesthetic judgment.",
                       "Only static untransformed explicit A4 pages are supported.",
                       "Raster contrast is a deterministic visibility heuristic, not semantic image recognition."]}


def capture(page, selector, html_path):
    started = time.perf_counter()
    manifest = page.evaluate(DOM_SCRIPT, {"selector": selector, "prepare": True})
    if not isinstance(manifest, dict) or manifest.get("schemaVersion") != 1 or not manifest.get("pages"):
        raise ValueError("Source manifest was not collected; fixed .page contract is required")
    manifest["htmlSha256"] = digest(html_path)
    manifest["collectionMs"] = round((time.perf_counter()-started)*1000, 3)
    return manifest


def stable(page, selector, manifest):
    after = page.evaluate(DOM_SCRIPT, {"selector": selector, "prepare": False})
    # Ignore diagnostics (including build-time timing); authored content/geometry must match.
    if (not isinstance(after, dict) or after.get("pages") != manifest.get("pages") or
            after.get("findings") != manifest.get("findings")):
        manifest["findings"].append(finding("source.stability", "unknown", expected="unchanged content and geometry across export", actual="changed"))


def save_manifest(manifest, path, pdf_path):
    manifest["pdfSha256"] = digest(pdf_path)
    _json(path, manifest)


def source_checks(manifest):
    checks = [finding("source.contract", "pass", expected="fixed A4 source manifest", actual=manifest.get("profile"))]
    checks.extend(manifest.get("findings", []))
    required_fonts=any(p.get('fonts') for p in manifest['pages'])
    font_report=manifest.get('fontPreflight',{})
    if required_fonts:
        confirmed=bool(font_report.get('checks')) and all(c.get('available') for c in font_report['checks'])
        checks.append(finding('source.fonts','pass' if confirmed else 'unknown',expected='confirmed Chinese primary families/weights',actual=font_report.get('status','missing')))
    for category, key in (("code", "codes"), ("table", "tables"), ("toc", "toc")):
        exists = any(p.get(key) for p in manifest["pages"])
        checks.append(finding(f"{category}.source", "pass" if exists else "not_applicable"))
    return checks


def preflight(manifest):
    """Source-only evidence must never imply that a PDF has been accepted."""
    return summarize(source_checks(manifest), scope='source-only')


def _canon(char):
    return unicodedata.normalize("NFC", char)


def inspect_page(page, text_page, bitmap_image):
    """Read real PDFium character boxes and local raster evidence at the render scale."""
    import ctypes
    from pypdfium2 import raw as pdfium_raw
    width, height = page.get_size()
    chars = []
    scale = bitmap_image.width / width
    for index in range(text_page.count_chars()):
        char = text_page.get_text_range(index, 1)
        if not char or char.isspace() or char == "\x00":
            continue
        box = text_page.get_charbox(index, loose=False)
        loose = text_page.get_charbox(index, loose=True)
        tight = [float(box[0]), height-float(box[3]), float(box[2]), height-float(box[1])]
        r = [float(loose[0]), height-float(loose[3]), float(loose[2]), height-float(loose[1])]
        if not all(math.isfinite(n) for n in r):
            raise ValueError("Non-finite PDF character geometry")
        # Rendered variance catches completely covered/invisible extracted text.
        left = max(0, math.floor(tight[0]*scale)-1)
        top = max(0, math.floor(tight[1]*scale)-1)
        right = min(bitmap_image.width, math.ceil(tight[2]*scale)+1)
        bottom = min(bitmap_image.height, math.ceil(tight[3]*scale)+1)
        contrast = 0
        if right > left and bottom > top:
            crop = bitmap_image.crop((left,top,right,bottom)).convert("RGB")
            extrema = crop.getextrema()
            contrast = max(hi-lo for lo,hi in extrema)
            crop.close()
        matrix = pdfium_raw.FS_MATRIX()
        if not pdfium_raw.FPDFText_GetMatrix(text_page.raw, index, ctypes.byref(matrix)):
            raise ValueError("PDF character transform unavailable")
        # Chromium may emit CSS-pixel font sizes under a 0.75 page transform.
        # Apply the vertical text transform before comparing with source pt.
        font_size = float(pdfium_raw.FPDFText_GetFontSize(text_page.raw, index)) * math.hypot(matrix.c, matrix.d)
        if not math.isfinite(font_size) or font_size <= 0:
            raise ValueError("PDF effective character font size unavailable")
        chars.append({"index": index, "text": _canon(char), "rect": r, "ink": tight, "contrast": contrast,
                      "fontSize": font_size})
    return {"width": width, "height": height, "chars": chars}


def inspect_images(source, image, width):
    checks=[]
    scale=image.width/width
    for item in source.get('images',[]):
        r=item['rect']; sx=A4[0]/source['width']
        box=(max(0,int(r[0]*sx*scale)),max(0,int(r[1]*sx*scale)),
             min(image.width,math.ceil(r[2]*sx*scale)),min(image.height,math.ceil(r[3]*sx*scale)))
        if box[2]<=box[0] or box[3]<=box[1]:
            variation=0
        else:
            crop=image.crop(box).convert('RGB')
            variation=max(hi-lo for lo,hi in crop.getextrema()); crop.close()
        checks.append(finding('pdf.image_visibility','pass' if variation>=8 else 'unknown',page=source['number'],
                              element=item['element'],expected='non-uniform rendered image region',actual={'contrast':variation}))
    return checks


def _center(r):
    return ((r[0]+r[2])/2, (r[1]+r[3])/2)


def _compare_page_strict(source, actual):
    page_number = source["number"]
    checks = []
    width, height = actual["width"], actual["height"]
    if abs(width-A4[0]) > 1 or abs(height-A4[1]) > 1:
        checks.append(finding("pdf.a4", "fail", page=page_number, expected=A4, actual=[width,height]))
    else:
        checks.append(finding("pdf.a4", "pass", page=page_number))
    sx, sy = A4[0]/source["width"], A4[1]/source["height"]
    bins = defaultdict(list)
    for i, char in enumerate(actual["chars"]):
        x,y = _center(char["rect"])
        bins[(int(x//8),int(y//8))].append(i)
    used = set()
    positions = defaultdict(list)
    missing = defaultdict(list)
    visible = defaultdict(list)
    out_of_bounds = defaultdict(list)
    for char in source["chars"]:
        r = [char["rect"][0]*sx,char["rect"][1]*sy,char["rect"][2]*sx,char["rect"][3]*sy]
        x,y = _center(r)
        candidates=[]
        bx,by=int(x//8),int(y//8)
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                for i in bins[(bx+dx,by+dy)]:
                    p = actual["chars"][i]
                    if i in used or p["text"] != _canon(char["text"]):
                        continue
                    ax,ay=_center(p["rect"])
                    if abs(ax-x) <= PT_TOLERANCE and abs(ay-y) <= max(4,(r[3]-r[1])*.45):
                        candidates.append((abs(ax-x)+abs(ay-y),i))
        if not candidates:
            missing[char["element"]].append(char["text"])
            continue
        _,i=min(candidates)
        used.add(i)
        pdf_char=actual["chars"][i]
        bounds = [v*s for v,s in zip(source.get('bodyBounds',[0,0,source['width'],source['height']]),(sx,sy,sx,sy))] if char.get('role')=='body' else [0,0,width,height]
        ink=pdf_char.get('ink',pdf_char['rect'])
        if ink[0]<bounds[0]-1 or ink[1]<bounds[1]-1 or ink[2]>bounds[2]+1 or ink[3]>bounds[3]+1:
            out_of_bounds[char['element']].append(char['text'])
        if pdf_char["contrast"] < 8:
            visible[char["element"]].append(char["text"])
        if char.get("code"):
            positions[char["code"]].append((char,pdf_char))
    for element, chars in missing.items():
        checks.append(finding("pdf.text_mapping", "unknown", page=page_number, element=element,
                              expected="authored glyphs at expected coordinates", actual="".join(chars)[:160]))
    if not missing:
        checks.append(finding("pdf.text_mapping", "pass", page=page_number, actual=len(used)))
    for element, chars in visible.items():
        checks.append(finding("pdf.text_visibility", "fail", page=page_number, element=element,
                              expected="raster contrast at extracted glyphs", actual="".join(chars)[:160]))
    if not visible:
        checks.append(finding("pdf.text_visibility", "pass", page=page_number))
    for element, chars in out_of_bounds.items():
        checks.append(finding('pdf.text_bounds','fail',page=page_number,element=element,
                              expected='final text inside its body/page bounds',actual=''.join(chars)[:160]))
    # External SVGs embedded through img may keep vector text in the PDF.
    # Their internals are an explicitly tracked image, not authored DOM text.
    image_regions = [[v*s for v,s in zip(item['rect'],(sx,sy,sx,sy))]
                     for item in source.get('images',[]) if item.get('kind')=='IMG']
    def image_text(char):
        x,y=_center(char['rect'])
        return any(r[0]-1<=x<=r[2]+1 and r[1]-1<=y<=r[3]+1 for r in image_regions)
    extra = [c for i,c in enumerate(actual["chars"]) if i not in used and not image_text(c)]
    if extra:
        checks.append(finding("pdf.unexpected_text", "unknown", page=page_number,
                              expected="all final text accounted for",actual="".join(c["text"] for c in extra)[:160]))
    for code in source.get("codes",[]):
        pairs = positions[code["element"]]
        if any(abs(p["rect"][0]-s["rect"][0]*sx) > PT_TOLERANCE for s,p in pairs):
            checks.append(finding("code.indentation","fail",page=page_number,element=code["element"],expected="preserved line/glyph horizontal positions",actual="changed"))
        elif any(c.get("code")==code["element"] and c["element"] in missing for c in source["chars"]):
            checks.append(finding("code.indentation","unknown",page=page_number,element=code["element"],actual="unmapped code glyphs"))
        else:
            checks.append(finding("code.indentation","pass",page=page_number,element=code["element"],actual={"rawSha256":hashlib.sha256(code["raw"].encode()).hexdigest(),"tabSize":code["tabSize"]}))
    for table in source.get("tables",[]):
        # Descendant text can own its own ID; any page mapping failure prevents acceptance regardless.
        checks.append(finding("table.pdf_rows","unknown" if missing else "pass",page=page_number,element=table["element"],
                              expected="all row text on declared physical page",actual={"rows":len(table["rows"]),"columns":table["columns"]}))
    for toc in source.get("toc",[]):
        checks.append(finding("toc.pdf_page","unknown" if missing else "pass",page=page_number,element=toc["element"],
                              expected={"target":toc["target"],"physicalPage":toc["page"],"label":toc["label"]}))
    return checks


def compare_page(source, actual):
    checks = _compare_page_strict(source, actual)
    if not any(c['rule']=='pdf.text_mapping' and c['status']=='unknown' for c in checks):
        return checks
    from pdf_table_reflow import align
    recovered = align(source, actual, A4)
    if recovered is None:
        return checks
    aligned, evidence = recovered
    result = _compare_page_strict(aligned, actual)
    if any(c['status'] in ('unknown','fail') for c in result):
        return checks + [finding('table.reflow','unknown',page=source['number'],actual=evidence)]
    return result + [finding('table.reflow','pass',page=source['number'],element=evidence['table'],
                             expected='exact content, row/column order, page and bounds',actual=evidence)]


def load_manifest(path):
    value=json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(value,dict) or value.get("schemaVersion")!=1 or value.get("profile")!="fixed-a4-v1":
        raise ValueError("Unsupported source manifest schema/profile")
    if not isinstance(value.get("pages"),list) or not value["pages"] or not isinstance(value.get("pdfSha256"),str):
        raise ValueError("Incomplete source manifest")
    if not isinstance(value.get('findings'),list):raise ValueError('Missing source findings')
    for i,page in enumerate(value["pages"],1):
        if page.get("number")!=i or not isinstance(page.get("chars"),list):
            raise ValueError("Invalid source page sequence/characters")
        for key in ("width","height"):
            if not isinstance(page.get(key),(int,float)) or not math.isfinite(page[key]) or page[key]<=0:
                raise ValueError("Invalid source geometry")
        for char in page["chars"]:
            if (not isinstance(char.get("text"),str) or len(char.get("rect",[]))!=4 or
                not all(isinstance(n,(int,float)) and math.isfinite(n) for n in char["rect"])):
                raise ValueError("Invalid source character geometry")
    return value


def verify(pdf_path, manifest, inspections):
    if manifest is None:
        return summarize([finding("source.manifest", "unknown", expected="source manifest for full acceptance",actual="not provided")], scope="pdf-only")
    checks = source_checks(manifest)
    if manifest.get("pdfSha256") != digest(pdf_path):
        checks.append(finding("source.pdf_binding","fail",expected=manifest.get("pdfSha256"),actual=digest(pdf_path)))
        return summarize(checks)
    if len(manifest["pages"])!=len(inspections):
        checks.append(finding("pdf.page_count","fail",expected=len(manifest["pages"]),actual=len(inspections)))
    else:
        checks.append(finding("pdf.page_count","pass",actual=len(inspections)))
        for source,actual in zip(manifest["pages"],inspections):
            try:
                checks.extend(compare_page(source,actual))
                checks.extend(actual.get('imageChecks',[]))
            except Exception as exc:
                checks.append(finding("pdf.geometry","unknown",page=source.get("number"),actual=f"{type(exc).__name__}: {exc}"))
    return summarize(checks)


def issue_pages(quality, count):
    checks=[c for c in quality["checks"] if c["status"] in ("fail","unknown") and c.get("severity")!="warning"]
    if any(c.get("page") is None for c in checks):
        return set(range(1,count+1))
    return {c["page"] for c in checks if isinstance(c.get("page"),int) and 1<=c["page"]<=count}
