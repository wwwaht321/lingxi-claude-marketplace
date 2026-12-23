"""Conservative content/column/row matching for one ordinary flowing table.

Global glyph tolerances are untouched. Unsupported/ambiguous layouts keep the
original unknown verdict. Only newly captured, explicit flow metadata qualifies.
"""
from __future__ import annotations

import copy
import math
import unicodedata

MAX_REFLOW_PT = 48.0


def text(value):
    return "".join(unicodedata.normalize("NFC", value).split())


def center(char):
    r = char["rect"]
    return ((r[0]+r[2])/2, (r[1]+r[3])/2)


def reading(chars):
    lines = []
    for c in sorted(chars, key=lambda c: center(c)[1]):
        y = center(c)[1]
        if not lines or abs(y-lines[-1][0]) > 2:
            lines.append((y, [c]))
        else:
            lines[-1][1].append(c)
    return [c for _, line in lines for c in sorted(line, key=lambda c: center(c)[0])]


def occurrences(chars, expected):
    if not expected or any(len(c["text"]) != 1 for c in chars):
        return []
    haystack = "".join(c["text"] for c in chars)
    result, start = [], 0
    while True:
        pos = haystack.find(expected, start)
        if pos < 0:
            return result
        result.append(chars[pos:pos+len(expected)])
        start = pos+1


def align(source, actual, page_size):
    """Return (aligned source, evidence), or None; never modifies source/actual."""
    tables = source.get("tables", [])
    if len(tables) != 1:
        return None
    table = tables[0]
    metadata = table.get("reflow", {})
    if metadata.get("schemaVersion") != 1 or metadata.get("supported") is not True:
        return None
    rows, columns = table.get("rows", []), table.get("columns", 0)
    if not rows or columns < 2 or columns > 8 or len(table.get("rect", [])) != 4:
        return None
    sx, sy = page_size[0]/source["width"], page_size[1]/source["height"]
    scale = (sx, sy, sx, sy)
    box = lambda r: [v*s for v,s in zip(r, scale)]
    tr, body = box(table["rect"]), box(source["bodyBounds"])
    candidates = [dict(c, _i=i) for i,c in enumerate(actual["chars"])]
    source_cells = {}
    labels = []
    anchors = []
    used = set()
    for row in rows:
        if len(row.get("cells", [])) != columns or len(row.get("rect", [])) != 4:
            return None
        for cell in row["cells"]:
            if cell.get("colSpan") != 1 or cell.get("rowSpan") != 1 or len(cell.get("rect", [])) != 4:
                return None
            cs = [c for c in source["chars"] if c.get("cell") == cell["element"]]
            if not cs or any(c.get("code") for c in cs) or text("".join(c["text"] for c in cs)) != text(cell["text"]):
                return None
            source_cells[cell["element"]] = cs
        label_cell = row["cells"][0]
        label = text(label_cell["text"])
        if label in labels:
            return None
        labels.append(label)
        cr = box(label_cell["rect"])
        region = [c for c in candidates if cr[0] <= center(c)[0] <= cr[2]
                  and tr[1]-4 <= center(c)[1] <= min(body[3], tr[3]+MAX_REFLOW_PT)]
        found = occurrences(reading(region), label)
        if len(found) != 1:
            return None
        anchor = found[0]
        if max(center(c)[1] for c in anchor)-min(center(c)[1] for c in anchor) > 2:
            return None  # Wrapped/repeated row labels are not an unambiguous anchor.
        original = source_cells[label_cell["element"]]
        if abs(anchor[0]["rect"][0]-original[0]["rect"][0]*sx) > 2:
            return None
        displacement = center(anchor[0])[1]-center(dict(original[0], rect=box(original[0]["rect"])))[1]
        if abs(displacement) > MAX_REFLOW_PT or (not anchors and abs(displacement) > 4):
            return None
        if anchors and anchor[0]["rect"][1] <= anchors[-1][0]["rect"][1]+4:
            return None
        anchors.append(anchor)
    pairs = []
    row_boxes = []
    for row_index, row in enumerate(rows):
        label_top = min(c["rect"][1] for c in anchors[row_index])
        next_top = min(c["rect"][1] for c in anchors[row_index+1]) if row_index+1 < len(rows) else min(body[3],tr[3]+MAX_REFLOW_PT)
        original_label = source_cells[row["cells"][0]["element"]]
        row_top = label_top-(original_label[0]["rect"][1]-row["rect"][1])*sy
        matched = []
        for column, cell in enumerate(row["cells"]):
            cr = box(cell["rect"])
            region = [c for c in candidates if cr[0] <= center(c)[0] <= cr[2]
                      and label_top-2 <= c["rect"][1] < next_top-2]
            found = occurrences(reading(region), text(cell["text"]))
            if len(found) != 1:
                return None
            chosen = found[0]
            original = source_cells[cell["element"]]
            if (abs(chosen[0]["rect"][0]-original[0]["rect"][0]*sx) > 2
                    or abs(chosen[0]["rect"][1]-label_top) > 2
                    or any(c["_i"] in used for c in chosen)):
                return None
            if len(chosen) != len(original) or any(text(s["text"]) != a["text"] for s,a in zip(original,chosen)):
                return None
            for s,a in zip(original,chosen):
                r = a["rect"]
                if (not all(math.isfinite(v) for v in r) or r[0] < max(cr[0],body[0])-1
                        or r[2] > min(cr[2],body[2])+1 or r[1] < body[1]-1 or r[3] > body[3]+1
                        or a.get("fontSize", 0) < 7.95
                        or not isinstance(s.get("size"), (int, float))
                        or abs(a["fontSize"]-s["size"]) > .3):
                    return None
                used.add(a["_i"])
                pairs.append((s,a))
                matched.append(a)
        if row_index+1 < len(rows):
            next_label = source_cells[rows[row_index+1]["cells"][0]["element"]][0]
            row_bottom = min(c["rect"][1] for c in anchors[row_index+1])-(next_label["rect"][1]-rows[row_index+1]["rect"][1])*sy
        else:
            original_bottom = max(c["rect"][3]*sy for cell in row["cells"] for c in source_cells[cell["element"]])
            padding = max(0, row["rect"][3]*sy-original_bottom)
            row_bottom = max(c["rect"][3] for c in matched)+padding
        if row_top < body[1]-1 or row_bottom > body[3]+1 or row_bottom <= row_top:
            return None
        if any(c["rect"][1] < row_top-1 or c["rect"][3] > row_bottom+1 for c in matched):
            return None
        row_boxes.append([tr[0],row_top,tr[2],row_bottom])
    # A content match must not conceal overprinted lines/letters. Tight ink boxes
    # avoid treating normal font ascent/line boxes as collisions.
    ink_boxes = sorted((a.get("ink", a["rect"]) for _, a in pairs), key=lambda r: r[1])
    for i, ar in enumerate(ink_boxes):
        for br in ink_boxes[i+1:]:
            if br[1] >= ar[3]-2:
                break
            if min(ar[2],br[2])-max(ar[0],br[0]) > 1.2 and min(ar[3],br[3])-max(ar[1],br[1]) > 2:
                return None
    delta = row_boxes[-1][3]-tr[3]
    if abs(delta) > MAX_REFLOW_PT:
        return None
    followers = set(metadata.get("followers", []))
    cell_ids = set(source_cells)
    for c in source["chars"]:
        if c.get("cell") in cell_ids or c.get("role") != "body":
            continue
        if c["rect"][1] >= table["rect"][3]-1 and (c["element"] not in followers or c.get("code")):
            return None
    aligned = copy.deepcopy(source)
    # Element + occurrence order avoids relying on mutable PDF object IDs.
    mapped = {}
    for s,a in pairs:
        mapped.setdefault(s["cell"], []).append(a)
    consumed = {}
    for original,c in zip(source["chars"],aligned["chars"]):
        if original.get("cell") in mapped:
            key=original["cell"]; n=consumed.get(key,0); a=mapped[key][n]; consumed[key]=n+1
            c["rect"]=[v/s for v,s in zip(a["rect"],scale)]
        elif original["element"] in followers and original.get("role")=="body":
            c["rect"][1] += delta/sy
            c["rect"][3] += delta/sy
            if c["rect"][1]*sy < row_boxes[-1][3]-1:
                return None
    return aligned, {"table":table["element"],"rows":len(rows),"columns":columns,
                     "followingTextShiftPt":round(delta,3),"maxShiftPt":MAX_REFLOW_PT,
                     "method":"exact-cell-content-and-unique-row-anchors"}
