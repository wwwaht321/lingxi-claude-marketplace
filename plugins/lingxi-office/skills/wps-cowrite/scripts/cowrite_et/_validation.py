"""Literal dropdown validation contracts and verified, scoped CLI mutations."""

from __future__ import annotations

import json

_FULL_SHEET = {"row_from": 0, "row_to": 1048575, "col_from": 0, "col_to": 16383}


def validation_area(area: dict) -> dict:
    if not isinstance(area, dict) or any(
        type(area.get(k)) is not int for k in _FULL_SHEET
    ):
        raise ValueError("Data validation requires four integer coordinates")
    if not (
        0 <= area["row_from"] <= area["row_to"] <= 1048575
        and 0 <= area["col_from"] <= area["col_to"] <= 16383
    ):
        raise ValueError("Invalid data validation range")
    return {key: area[key] for key in _FULL_SHEET}


def parse_validations(body: dict) -> list[dict]:
    key = "infos" if "infos" in body else "data_validations"
    if key not in body:
        raise RuntimeError("CLI response is missing data validations")
    rows = body[key]
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise RuntimeError("CLI data validations must be a list")  # noqa: TRY004 - Remote response contract.
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise RuntimeError("CLI data validation must be an object")  # noqa: TRY004 - Remote response contract.
        native = key == "infos"
        ranges = [row] if native else row.get("ref_ranges")
        source = row.get("value_str") if native else row.get("formula1")
        kind = "List" if native else row.get("type")
        title = row.get("validation_error_title", "")
        text = row.get("validation_error_text", "")
        if (
            not isinstance(ranges, list)
            or not ranges
            or not all(isinstance(x, str) for x in [source, kind, title, text])
        ):
            raise RuntimeError("CLI data validation is missing type, source or ranges")
        if kind == "List" and source.startswith('"') and source.endswith('"'):
            source = source[1:-1]
        items = (
            source.split(",")
            if kind == "List" and not source.startswith("=") and source
            else None
        )
        for area in ranges:
            try:
                area = validation_area(area)
            except ValueError as error:
                raise RuntimeError("CLI data validation range is invalid") from error
            result.append(
                {
                    "type": kind,
                    "range": area,
                    "formula1": source,
                    "items": items,
                    "error_title": title,
                    "error_text": text,
                }
            )
    return result


def _options(items, title, text):
    if (
        not isinstance(items, list)
        or not items
        or any(
            not isinstance(item, str)
            or not item.strip()
            or any(c in item for c in ',"\r\n')
            for item in items
        )
        or items[0].startswith("=")
        or len(",".join(items)) > 255
    ):
        raise ValueError(
            "下拉选项须为非空文本列表，总长不超过255字符，不能包含英文逗号、双引号或换行，首项不能以等号开头"
        )
    if not isinstance(title, str) or not isinstance(text, str):
        raise TypeError("数据校验错误标题和提示必须为文本")
    return {
        "list_items": [{"value": item} for item in items],
        "validation_error_title": title,
        "validation_error_text": text,
    }


def validation_sheet(sheet_id: int, call):
    if type(sheet_id) is not int:
        raise ValueError("Data validation requires an integer worksheet id")
    sheets = call("sheet", "get-sheets-info", {}).get("sheetsInfo")
    if not isinstance(sheets, list) or any(not isinstance(s, dict) for s in sheets):
        raise RuntimeError("CLI response is missing sheetsInfo")
    if not any(s.get("sheetId") == sheet_id for s in sheets):
        raise ValueError("Data validation worksheet does not exist")


def read_validations(sheet_id: int, area: dict, call) -> list[dict]:
    return parse_validations(
        call("sheet", "get-data-validations", {"worksheet_id": sheet_id, **area})
    )


def _intersects(a, b):
    return not (
        a["row_to"] < b["row_from"]
        or a["row_from"] > b["row_to"]
        or a["col_to"] < b["col_from"]
        or a["col_from"] > b["col_to"]
    )


def change_validation(sheet_id, area, action, items, title, text, call) -> bool:
    area = validation_area(area)
    deleting = action == "delete-data-validations"
    if not deleting:
        _options(
            items, title if title is not None else "", text if text is not None else ""
        )
    validation_sheet(sheet_id, call)
    # Target-only queries clip existing rules and cannot prove their full scope.
    before = read_validations(sheet_id, _FULL_SHEET, call)
    hits = [row for row in before if _intersects(row["range"], area)]
    if action == "create-data-validations" and hits:
        raise ValueError(
            "目标区域已有数据校验，请先查询并使用 update_data_validation 修改"
        )
    if action == "update-data-validations" and (
        len(hits) != 1 or hits[0]["range"] != area or hits[0]["type"] != "List"
    ):
        raise ValueError("更新需唯一匹配完整的下拉规则区域，请先查询 applies_to")
    if deleting:
        for row in hits:
            r = row["range"]
            if not (
                area["row_from"] <= r["row_from"] <= r["row_to"] <= area["row_to"]
                and area["col_from"] <= r["col_from"] <= r["col_to"] <= area["col_to"]
            ):
                raise ValueError(
                    "目标区域只覆盖部分校验规则，请使用完整的 applies_to 区域"
                )
        if not hits:
            return False
    params = {"worksheet_id": sheet_id, "range": area}
    expected = [row for row in before if row not in hits]
    if not deleting:
        title = title if title is not None else (hits[0]["error_title"] if hits else "")
        text = text if text is not None else (hits[0]["error_text"] if hits else "")
        params.update(field_type="List", args=_options(items, title, text))
        expected.append(
            {
                "type": "List",
                "range": area,
                "items": items,
                "formula1": ",".join(items),
                "error_title": title,
                "error_text": text,
            }
        )
    call("sheet", action, params, write=True)
    after = read_validations(sheet_id, _FULL_SHEET, call)

    def canonical(rows):
        return sorted(
            json.dumps(row, sort_keys=True, ensure_ascii=False) for row in rows
        )

    if canonical(after) != canonical(expected):
        raise RuntimeError(
            "数据校验写后读回不一致；修改可能已生效，请先查询，勿重复写入"
        )
    return True
