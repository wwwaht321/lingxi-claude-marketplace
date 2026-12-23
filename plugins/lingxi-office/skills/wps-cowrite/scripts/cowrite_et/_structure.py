"""Scoped unmerge and worksheet moves through CLI-specific backends."""

from __future__ import annotations

import json

from ._adapter import _address, script_object


def _area(area: dict) -> dict:
    keys = ("row_from", "row_to", "col_from", "col_to")
    if not isinstance(area, dict) or any(type(area.get(k)) is not int for k in keys):
        raise ValueError("取消合并需要四个整数坐标")
    value = {k: area[k] for k in keys}
    _address(value)
    if value["row_from"] > value["row_to"] or value["col_from"] > value["col_to"]:
        raise ValueError("取消合并区域起点不能大于终点")
    return value


def _sheets(call, *ids):
    if any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError("工作表ID必须是正整数")
    rows = call("sheet", "get-sheets-info", {}).get("sheetsInfo")
    if not isinstance(rows, list):
        raise RuntimeError("CLI response is missing sheetsInfo")  # noqa: TRY004 - Remote response contract.
    result = {}
    for i in ids:
        matches = [
            s
            for s in rows
            if isinstance(s, dict)
            and s.get("sheetId") == i
            and isinstance(s.get("sheetName"), str)
        ]
        if len(matches) != 1:
            raise ValueError("工作表不存在或无法唯一定位")
        result[i] = matches[0]["sheetName"]
    return result


def _intersects(a, b):
    return (
        a["row_from"] <= b["row_to"]
        and b["row_from"] <= a["row_to"]
        and a["col_from"] <= b["col_to"]
        and b["col_from"] <= a["col_to"]
    )


def _local_merged_script(name, area):
    return f"""var sheet=Application.Worksheets.Item({json.dumps(name, ensure_ascii=False)});
var used=sheet.UsedRange;
var ranges=[],seen={{}};
var rowEnd=Math.min({area["row_to"] + 1},used.Row+used.Rows.Count-1);
var colEnd=Math.min({area["col_to"] + 1},used.Column+used.Columns.Count-1);
for(var r=Math.max({area["row_from"] + 1},used.Row);r<=rowEnd;r++) {{
    for(var c=Math.max({area["col_from"] + 1},used.Column);c<=colEnd;c++) {{
        var cell=sheet.Cells(r,c);
        if(cell.MergeCells) {{
            var m=cell.MergeArea,key=m.Address();
            if(!seen[key]) {{
                seen[key]=true;
                ranges.push({{row_from:m.Row-1,row_to:m.Row+m.Rows.Count-2,
                    col_from:m.Column-1,col_to:m.Column+m.Columns.Count-2}});
            }}
            c=Math.max(c,m.Column+m.Columns.Count-1);
        }}
    }}
}}
return JSON.stringify({{merged_ranges:ranges}});"""


def _merged(sheet_id, name, area, call, local):
    if local:
        body = script_object(
            call(
                "coop",
                "exec-jsapi",
                {
                    "office_type": "s",
                    "readonly": True,
                    "js_code": _local_merged_script(name, area),
                },
            )
        )
    else:
        body = call(
            "sheet",
            "get-merged-cells",
            {
                "worksheet_id": sheet_id,
                "start_row": area["row_from"],
                "end_row": area["row_to"],
                "start_col": area["col_from"],
                "end_col": area["col_to"],
            },
        )
    if "merged_ranges" not in body:
        raise RuntimeError("CLI response is missing merged_ranges")
    rows = body["merged_ranges"]
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise RuntimeError("CLI merged_ranges must be a list")  # noqa: TRY004 - Remote response contract.
    result = []
    for row in rows:
        try:
            value = _area(row)
        except ValueError as e:
            raise RuntimeError("CLI returned invalid merged range") from e
        if not _intersects(value, area):
            raise RuntimeError("CLI returned unrelated merged range")
        if value not in result:
            result.append(value)
    return result


def unmerge_range(sheet_id, area, call, *, local):
    area = _area(area)
    name = _sheets(call, sheet_id)[sheet_id]
    before = _merged(sheet_id, name, area, call, local)
    if not before:
        return False
    if local:
        code = f"var sheet=Application.Worksheets.Item({json.dumps(name, ensure_ascii=False)});sheet.Range({json.dumps(_address(area))}).UnMerge();return JSON.stringify({{unmerged:true}});"
        result = script_object(
            call(
                "coop", "exec-jsapi", {"office_type": "s", "js_code": code}, write=True
            )
        )
        if result.get("unmerged") is not True:
            raise RuntimeError("取消合并未返回完成确认；请先读回核实，不要重复写入")
    else:
        call(
            "sheet",
            "unmerge-range",
            {"worksheet_id": sheet_id, "range": area},
            write=True,
        )
    bounds = {
        k: (min if k.endswith("from") else max)(r[k] for r in before) for k in area
    }
    after = _merged(sheet_id, name, bounds, call, local)
    if any(_intersects(a, b) for a in after for b in before):
        raise RuntimeError("取消合并后仍存在目标合并块；请先核实，不要重复写入")
    return True


def move_sheet(sheet_id, reference_id, call, *, local, before):
    if type(before) is not bool or sheet_id == reference_id:
        raise ValueError("移动位置参数不合法")
    names = _sheets(call, sheet_id, reference_id)
    if local:
        code = f"var sheet=Application.Worksheets.Item({json.dumps(names[sheet_id], ensure_ascii=False)});var ref=Application.Worksheets.Item({json.dumps(names[reference_id], ensure_ascii=False)});sheet.Move({{{'Before' if before else 'After'}:ref}});return JSON.stringify({{moved:true}});"
        result = script_object(
            call(
                "coop", "exec-jsapi", {"office_type": "s", "js_code": code}, write=True
            )
        )
        if result.get("moved") is not True:
            raise RuntimeError("移动工作表未返回完成确认；请先读回顺序，不要重复移动")
    else:
        call(
            "sheet",
            "update-worksheet",
            {
                "worksheet_id": sheet_id,
                "move_sheet_id": reference_id,
                "move_type": "sheet_move_type_" + ("before" if before else "after"),
            },
            write=True,
        )
