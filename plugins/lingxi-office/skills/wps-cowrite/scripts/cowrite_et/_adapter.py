"""CLI response validation and conditional-format field conversion."""

from __future__ import annotations

import json
import re

_CF_TYPES = {"valueRange", "containsValue", "timePeriod", "rankAverage", "expression"}
_CF_OPERATORS = {
    "greater",
    "greaterEqual",
    "less",
    "lessEqual",
    "equal",
    "notEqual",
    "notBetween",
    "between",
    "stringConclude",
    "stringExclude",
    "stringBeginsWith",
    "stringEndsWith",
    "today",
    "yesterday",
    "last7Days",
    "thisWeek",
    "lastWeek",
    "lastMonth",
    "tomorrow",
    "nextWeek",
    "nextMonth",
    "thisMonth",
    "duplicateValues",
    "uniqueValues",
    "blanksCondition",
    "noBlanksCondition",
    "errors",
    "noErrors",
    "top10",
    "top10%",
    "last10",
    "last10%",
    "aboveAverage",
    "belowAverage",
}


def checked_response(body: dict) -> dict:
    if not isinstance(body, dict):
        raise RuntimeError("CLI response must be an object")  # noqa: TRY004 - Remote response contract.
    if (
        body.get("code", 0) not in (0, "0")
        or body.get("success") is False
        or body.get("result", "ok") not in ("ok", None)
    ):
        raise RuntimeError(
            str(body.get("msg") or body.get("message") or "CLI operation failed")
        )
    if isinstance(body.get("data"), dict):
        return checked_response(body["data"])
    detail = body.get("detail", body)
    if not isinstance(detail, dict):
        raise RuntimeError("CLI detail must be an object")  # noqa: TRY004 - Remote response contract.
    return detail


def completed_local_result(error: dict, action: str, *, write: bool) -> dict | None:
    """Recognize the local CLI's misclassified, explicitly completed tool frame."""
    if (
        error.get("code") not in (500000, "500000")
        or error.get("message") != "local tool did not complete successfully"
        or error.get("tool") != "sheet." + action.replace("-", "_")
    ):
        return None
    frame = error.get("data")
    if (
        not isinstance(frame, dict)
        or frame.get("status") != "finished"
        or frame.get("error") != ""
    ):
        return None
    data = frame.get("data")
    if not isinstance(data, dict) or "result" not in data:
        return None
    if not write:
        result = data["result"]
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                return None
        fields = {
            "get-chart-information": ("charts",),
            "get-pivot-tables": ("tables", "fields", "items"),
            "list-hyperlinks": ("hyperlinks",),
        }.get(action, ())
        if not isinstance(result, dict) or not any(
            isinstance(result.get(key), list) for key in fields
        ):
            return None
        items = next(result[key] for key in fields if isinstance(result.get(key), list))
        if "count" in result and (
            type(result["count"]) is not int or result["count"] != len(items)
        ):
            return None
    return data


def _snake(key: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower().replace("%", "_percent")


def _camel(key: str) -> str:
    parts = key.split("_")
    return parts[0] + "".join(part.capitalize() for part in parts[1:])


def _keys(value, convert):
    if isinstance(value, dict):
        return {convert(key): _keys(item, convert) for key, item in value.items()}
    if isinstance(value, list):
        return [_keys(item, convert) for item in value]
    return value


def encode_condition(rule: dict) -> dict:
    rule_type = rule.get("type")
    if rule_type not in _CF_TYPES:
        raise ValueError(f"Unsupported conditional format type: {rule_type}")
    operator = rule.get("operator")
    if operator is not None and operator not in _CF_OPERATORS:
        raise ValueError(f"Unsupported conditional format operator: {operator}")
    result = _keys(rule, _snake)
    del result["type"]
    result["cf_rule_type"] = "cf_rule_type_" + _snake(rule_type)
    if operator is not None:
        result["operator"] = "cf_rule_operator_" + _snake(operator)
    for key in ("formula1", "formula2", "rank"):
        result[key] = str(result.get(key, ""))
    result.setdefault("lastone", False)
    return result


def decode_condition(rule: dict) -> dict:
    result = _keys(rule, _camel)
    rule_type = rule.get("cf_rule_type")
    if rule_type is None:
        rule_type = rule.get("type", "")
    result.pop("cfRuleType", None)
    result["type"] = _camel(rule_type.removeprefix("cf_rule_type_"))
    if rule.get("operator"):
        result["operator"] = _camel(
            rule["operator"].removeprefix("cf_rule_operator_").replace("_percent", "%")
        )
    if isinstance(result.get("rank"), str) and result["rank"].isdigit():
        result["rank"] = int(result["rank"])

    def colors(value):
        if isinstance(value, dict):
            if value.get("type") == 2 and isinstance(value.get("value"), int):
                value["rgbValue"] = f"#{value['value'] & 0xFFFFFF:06X}"
            for item in value.values():
                colors(item)
        elif isinstance(value, list):
            for item in value:
                colors(item)

    colors(result)
    return result


def require_list(body: dict, key: str) -> list:
    value = body.get(key)
    if not isinstance(value, list):
        raise RuntimeError(f"CLI response is missing {key}")  # noqa: TRY004 - Remote response contract.
    return value


def condition_rules(body: dict) -> list[dict]:
    if "rules" in body and body["rules"] is None:
        return []
    rules = require_list(body, "rules")
    if any(not isinstance(rule, dict) for rule in rules):
        raise RuntimeError("CLI conditional format rule must be an object")
    return rules


def local_condition_script(sheet_name: str, rule: dict) -> str:
    """Build a rule without the local dedicated tool's incorrect enum mapping."""
    if rule["type"] == "containsValue":
        operators = {
            "stringConclude": 0,
            "stringExclude": 1,
            "stringBeginsWith": 2,
            "stringEndsWith": 3,
        }
        operator = operators[rule["operator"]]
        options = {"Type": 9, "String": rule["formula1"], "TextOperator": operator}
        rule_checks = [
            "condition.Type === 9",
            "condition.Text === " + json.dumps(rule["formula1"], ensure_ascii=False),
            f"condition.TextOperator === {operator}",
        ]
    elif rule["type"] == "valueRange":
        operators = {"equal": 3, "notEqual": 4, "greaterEqual": 7, "lessEqual": 8}
        operator = operators[rule["operator"]]
        options = {"Type": 1, "Operator": operator, "Formula1": rule["formula1"]}
        rule_checks = [
            "condition.Type === 1",
            f"condition.Operator === {operator}",
            "String(condition.Formula1).replace(/^=/, '') === "
            + json.dumps(str(rule["formula1"]).removeprefix("="), ensure_ascii=False),
        ]
    elif rule["type"] == "expression":
        options = {"Type": 2, "Formula1": rule["formula1"]}
        rule_checks = [
            "condition.Type === 2",
            "String(condition.Formula1).replace(/^=/, '') === "
            + json.dumps(str(rule["formula1"]).removeprefix("="), ensure_ascii=False),
        ]
    else:
        raise ValueError("Unsupported local conditional format type")
    ranges = rule.get("ranges", [])
    if len(ranges) != 1:
        raise ValueError("Local condition requires one range")
    address = _address(_keys(ranges[0], _snake))
    assignments = []
    checks = []
    font = rule.get("xf", {}).get("font", {})

    def set_property(prop, value):
        literal = json.dumps(value, ensure_ascii=False)
        assignments.append(f"condition.{prop} = {literal};")
        checks.append(f"condition.{prop} === {literal}")

    def set_color(prop, color):
        if color.get("type") != 2 or type(color.get("value")) is not int:
            raise ValueError("Local condition requires an RGB color")
        rgb = color["value"] & 0xFFFFFF
        # Native Font/Interior.Color use OLE BGR integers, not CSS strings.
        value = ((rgb & 0xFF) << 16) | (rgb & 0xFF00) | (rgb >> 16)
        set_property(prop, value)

    for key, prop in {
        "bls": "Bold",
        "italic": "Italic",
        "strikeout": "Strikethrough",
        "themeFont": "ThemeFont",
    }.items():
        if key in font:
            set_property("Font." + prop, font[key])
    if "color" in font:
        set_color("Font.Color", font["color"])
    if "uls" in font:
        underlines = {0: -4142, 1: 2, 2: -4119, 33: 4, 34: 5}
        if font["uls"] not in underlines:
            raise ValueError("Unsupported local condition underline")
        set_property("Font.Underline", underlines[font["uls"]])
    if "sss" in font:
        if font["sss"] not in (0, 1, 2):
            raise ValueError("Unsupported local condition superscript")
        set_property("Font.Superscript", font["sss"] == 1)
        set_property("Font.Subscript", font["sss"] == 2)
    fill = rule.get("xf", {}).get("fill")
    if fill:
        set_color("Interior.Color", fill["back"])
    if not rule.get("lastone", False):
        set_property("Priority", 1)
    checks.extend(["conditions.Count === before + 1", *rule_checks])
    script = """var sheet = Application.Worksheets.Item({});
var conditions = sheet.Range({}).FormatConditions;
var before = conditions.Count;
var condition = conditions.Add({});
{}
return JSON.stringify({{created: {}}});""".format(
        json.dumps(sheet_name, ensure_ascii=False),
        json.dumps(address),
        json.dumps(options, ensure_ascii=False),
        "\n".join(assignments),
        " && ".join(checks),
    )

    if rule["type"] != "expression":
        return script
    return _with_condition_anchor(sheet_name, address.split(":")[0], script)


def _with_condition_anchor(sheet_name: str, anchor: str, script: str) -> str:
    # Relative CF formulas use the active cell as their creation origin.
    return f"""function captureSelection() {{
    return {{sheet: Application.ActiveWorkbook.ActiveSheet.Name,
        address: Application.Selection.Address(), active: Application.ActiveCell.Address()}};
}}
function restoreSelection(state) {{
    var ws = Application.Worksheets.Item(state.sheet);
    ws.Activate();
    ws.Range(state.address).Select();
    ws.Range(state.active).Activate();
    var actual = captureSelection();
    if (actual.sheet !== state.sheet || actual.address !== state.address || actual.active !== state.active)
        throw new Error("selection restore readback mismatch");
}}
var original = captureSelection();
var target = null;
var failure = null;
var result;
try {{
    var ws = Application.Worksheets.Item({json.dumps(sheet_name, ensure_ascii=False)});
    ws.Activate();
    if (original.sheet !== ws.Name) target = captureSelection();
    ws.Range({json.dumps(anchor)}).Select();
    result = (function() {{
{script}
    }})();
}} catch (error) {{
    failure = error;
}} finally {{
    var restoreErrors = [];
    var states = target ? [target, original] : [original];
    for (var i = 0; i < states.length; i++) {{
        try {{ restoreSelection(states[i]); }}
        catch (restoreError) {{ restoreErrors.push(String(restoreError)); }}
    }}
    if (restoreErrors.length)
        throw new Error((failure ? String(failure) + "; " : "") +
            "conditional format selection restore failed: " + restoreErrors.join("; "));
}}
if (failure) throw failure;
return result;"""


def _address(area: dict) -> str:
    def cell(row, col):
        if (
            type(row) is not int
            or type(col) is not int
            or not 0 <= row < 1048576
            or not 0 <= col < 16384
        ):
            raise ValueError("Invalid conditional format range")
        name = ""
        col += 1
        while col:
            col, digit = divmod(col - 1, 26)
            name = chr(65 + digit) + name
        return name + str(row + 1)

    return (
        cell(area["row_from"], area["col_from"])
        + ":"
        + cell(area["row_to"], area["col_to"])
    )


def delete_condition(sheet_id: int, rule: dict, call):
    request = {"worksheet_id": sheet_id}
    before = condition_rules(call("sheet", "get-conditional-format-rules", request))
    identities = [rule.get("id") for rule in before]
    if None in identities or len(set(identities)) != len(identities):
        raise RuntimeError("Conditional format rules are missing unique identities")
    priority = rule.get("priority")
    rule_id = rule.get("id")
    if rule_id is None and type(priority) is not int:
        raise ValueError("A conditional format id or priority is required")
    matches = (
        [rule for rule in before if rule.get("id") == rule_id]
        if rule_id is not None
        else [rule for rule in before if rule.get("priority") == priority]
    )
    if len(matches) != 1:
        raise ValueError("Conditional format rule was not uniquely identified")
    target = matches[0]
    if type(target.get("priority")) is not int or target.get("id") is None:
        raise RuntimeError("Conditional format rule is missing identity")
    ranges = require_list(target, "ranges")
    if not ranges:
        raise RuntimeError("Conditional format rule has no range")
    sheets = require_list(call("sheet", "get-sheets-info", {}), "sheetsInfo")
    sheet = next((item for item in sheets if item.get("sheetId") == sheet_id), None)
    if not sheet or not isinstance(sheet.get("sheetName"), str):
        raise RuntimeError("Cannot locate conditional format worksheet")
    # Range deletion would also remove overlapping rules. Delete one priority only.
    code = """var sheet = Application.Worksheets.Item({});
var conditions = sheet.Range({}).FormatConditions;
var matches = [];
for (var i = 1; i <= conditions.Count; i++) {{
    if (conditions.Item(i).Priority === {}) matches.push(i);
}}
if (matches.length !== 1) throw new Error("Conditional format rule changed; nothing deleted");
conditions.Item(matches[0]).Delete();
return JSON.stringify({{deleted:true}});""".format(
        json.dumps(sheet["sheetName"], ensure_ascii=False),
        json.dumps(_address(ranges[0])),
        target["priority"],
    )
    call(
        "coop",
        "exec-jsapi",
        {"office_type": "s", "js_code": code, "readonly": False},
        write=True,
    )
    after = condition_rules(call("sheet", "get-conditional-format-rules", request))
    expected = {rule["id"] for rule in before if rule.get("id") != target["id"]}
    if {rule.get("id") for rule in after} != expected:
        raise RuntimeError(
            "Conditional format delete verification failed; read back before retrying"
        )
    return {}


def script_result(body: dict):
    if body.get("error") or body.get("status") in ("failed", "error", "cancelled"):
        raise RuntimeError(str(body.get("error") or "CLI script failed"))
    if "result" not in body:
        raise RuntimeError(
            "CLI script response is missing result; read back before retrying"
        )
    result = body["result"]
    if isinstance(result, dict) and "return" in result:
        result = result["return"]
    parsed = result
    if isinstance(result, str):
        try:
            parsed = json.loads(result)
        except ValueError:
            pass
    if isinstance(parsed, dict) and (
        parsed.get("ok") is False or parsed.get("success") is False
    ):
        raise RuntimeError(str(parsed.get("error") or "CLI script failed"))
    return None if result == "[Undefined]" else result


def script_object(body: dict) -> dict:
    """Read an explicit script object; void never confirms permissions or save."""
    result = script_result(body)
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            pass
    return result if isinstance(result, dict) else {}
