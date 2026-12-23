"""ET 传输适配：所有文档请求通过 CLI 执行，保留原 Python 对象接口。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import cowrite_save
from cowrite_canvas import begin_canvas_edit
from cowrite_local import (
    current_app_id,
    is_local_doc_id,
    is_local_params,
    normalize_cli_params,
    resolve_cli_route,
)

from . import _structure
from ._adapter import (
    _keys,
    _snake,
    checked_response,
    completed_local_result,
    condition_rules,
    decode_condition,
    delete_condition,
    encode_condition,
    local_condition_script,
    require_list,
    script_object,
    script_result,
)
from ._validation import (
    change_validation,
    read_validations,
    validation_area,
    validation_sheet,
)

_LOCAL_COMPLETION_TOOLS = frozenset(
    {
        "list-hyperlinks",
        "update-hyperlink",
        "add-chart",
        "get-chart-information",
        "update-chart",
        "create-pivot-table",
        "get-pivot-tables",
        "update-pivot-table",
        "update-pivot-field",
        "delete-pivot-table",
    }
)
_SHEET_TOOLS = _LOCAL_COMPLETION_TOOLS | {
    "auto-fit",
    "clear-range",
    "insert-rows-cols",
    "range-auto-fill",
    "range-sort",
    "set-range-width-height",
    "list-objects",
    "set-hyperlink",
    "delete-hyperlink",
}


def _sheet_tool_result(body, *, write: bool) -> dict:
    for _ in range(6):
        if body is None and write:
            return {}
        if isinstance(body, str):
            if body == "[Undefined]" and write:
                return {}
            try:
                body = json.loads(body)
            except ValueError:
                raise RuntimeError("表格工具返回无效 JSON") from None
        if not isinstance(body, dict):
            raise RuntimeError("表格工具返回结构异常")  # noqa: TRY004 - Remote contract.
        if (
            body.get("code", 0) not in (0, "0")
            or body.get("error")
            or body.get("success") is False
            or body.get("status") in ("failed", "error")
            or body.get("ok") is False
        ):
            raise RuntimeError(
                safe_error(
                    body.get("error")
                    or body.get("msg")
                    or body.get("message")
                    or "表格工具执行失败"
                )
            )
        if "result" in body and body["result"] != "ok":
            body = body["result"]
        elif isinstance(body.get("data"), dict):
            body = body["data"]
        elif isinstance(body.get("detail"), dict):
            body = body["detail"]
        else:
            return {
                key: value
                for key, value in body.items()
                if key
                not in ("code", "msg", "message", "logs", "status", "error", "result")
            }
    raise RuntimeError("表格工具返回嵌套结构异常")


def safe_error(value: object) -> str:
    message = str(value)
    for key, secret in os.environ.items():
        if secret and any(
            part in key.upper() for part in ("TOKEN", "SID", "TMP_LX", "SECRET")
        ):
            message = message.replace(secret, "[REDACTED]")
    return message[:500]


def cli_path() -> str:
    configured = (os.environ.get("KDOCS_CLI_PATH") or "").strip()
    if configured:
        path = Path(configured).expanduser()
        if not path.is_file():
            raise RuntimeError("KDOCS_CLI_PATH 未指向有效的 kdocs-cli 文件")
        return str(path)
    found = shutil.which("kdocs-cli")
    if not found:
        raise RuntimeError("未找到 kdocs-cli，请设置 KDOCS_CLI_PATH")
    return found


def _error_body(output: str) -> dict:
    for candidate in (output, *reversed(output.splitlines())):
        try:
            body = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(body, dict) and any(
            key in body for key in ("message", "msg", "code")
        ):
            return body
    return {}


class JSAPIFileInfoDenied(RuntimeError):
    """The JSAPI service rejected file metadata access before running the script."""


def _check_jsapi_file_info_denial(service, action, code, message) -> None:
    if (
        (service, action) == ("coop", "exec-jsapi")
        and str(code) == "400100"
        and message in (
            "third-party service error: 获取 file info 失败 403",
            "第三方服务错误：获取 file info 失败 403",
            "获取 file info 失败 403",
        )
    ):
        raise JSAPIFileInfoDenied(f"kdocs-cli 请求失败：[{code}] {message}")


def invoke(service: str, action: str, params: dict, *, write: bool = False) -> Any:
    request_params = normalize_cli_params(params)
    local_document = is_local_params(request_params)
    local_jsapi = service == "coop" and action == "exec-jsapi" and local_document
    if local_jsapi:
        # Local JSAPI has a narrower schema; read-only intent remains in our call state.
        request_params.pop("runtime_version", None)
        request_params.pop("readonly", None)
    env = os.environ.copy()
    if not env.get("TMP_LX_UUID") and env.get("WPS_SID"):
        env["TMP_LX_UUID"] = env["WPS_SID"]
    endpoint, host_header, app_id = resolve_cli_route(request_params)
    command = [cli_path()]
    if endpoint:
        command += ["--endpoint", endpoint]
        if host_header:
            command += ["--host", host_header]
    command += [service, action, "--timeout", "35000"]
    if app_id:
        command += ["--appid", app_id]
    unknown = "；修改可能已生效，请先读回确认后再决定是否重试" if write else ""
    try:
        reply = subprocess.run(
            command,
            input=json.dumps(request_params, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("kdocs-cli 请求超时" + unknown) from None
    except OSError as error:
        raise RuntimeError("无法执行 kdocs-cli：" + safe_error(error)) from None
    body = None
    if reply.returncode:
        error = _error_body(reply.stderr) or _error_body(reply.stdout)
        if local_document and service == "sheet" and action in _LOCAL_COMPLETION_TOOLS:
            body = completed_local_result(error, action, write=write)
        if body is None:
            message = (
                error.get("message")
                or error.get("msg")
                or reply.stderr
                or reply.stdout
                or "空响应"
            )
            code = error.get("code", error.get("http_status"))
            _check_jsapi_file_info_denial(service, action, code, message)
            prefix = f"[{code}] " if code is not None else ""
            raise RuntimeError(
                "kdocs-cli 请求失败：" + prefix + safe_error(message) + unknown
            )
    else:
        try:
            body = json.loads(reply.stdout)
        except ValueError:
            raise RuntimeError("kdocs-cli 返回无效 JSON" + unknown) from None
    if local_jsapi and not reply.returncode:
        # New CLI versions return the local script value without an envelope.
        envelope_keys = {
            "result",
            "code",
            "success",
            "data",
            "detail",
            "status",
            "message",
            "msg",
            "error",
            "logs",
        }
        if not isinstance(body, dict) or not envelope_keys.intersection(body):
            body = {"result": body}
    if body is None and write and service == "sheet" and action in _SHEET_TOOLS:
        body = {}
    if not isinstance(body, dict):
        raise TypeError("kdocs-cli 返回结构异常" + unknown)
    if body.get("code", 0) not in (0, "0") or body.get("success") is False:
        _check_jsapi_file_info_denial(
            service, action, body.get("code"), body.get("message") or body.get("msg")
        )
        raise RuntimeError(
            "kdocs-cli 业务请求失败："
            + safe_error(body.get("message") or body.get("msg") or "未知错误")
            + unknown
        )
    if (
        local_jsapi
        and "result" not in body
        and "data" in body
        and type(body.get("code")) in (int, str)
        and body["code"] in (0, "0")
    ):
        body = {**body, "result": body["data"]}
    if (
        service != "coop"
        and not (service == "sheet" and action in _SHEET_TOOLS)
        and body.get("result", "ok") != "ok"
    ):
        raise RuntimeError(
            "kdocs-cli 操作失败："
            + safe_error(body.get("msg") or body.get("result"))
            + unknown
        )
    return body


class CLIClient:
    """Document-bound CLI operations with shared dirty and notification state."""

    def __init__(self, wps_sid: str, file_id: str):
        self._dirty = False
        self._wps_sid = wps_sid
        self._file_id = file_id
        self._jsa_context = None
        self._write_check_app_id = ""
        self.native_jsapi_features = (
            frozenset({"chart", "hyperlink", "pivot"})
            if is_local_doc_id(file_id)
            else frozenset()
        )

    @property
    def application_space_id(self) -> str:
        return "" if is_local_doc_id(self._file_id) else current_app_id()

    @property
    def supports_multiple_pivots(self) -> bool:
        return (
            is_local_doc_id(self._file_id)
            or not (os.environ.get("KDOCS_CLI_APP_ID") or "").strip()
        )

    def set_jsa_context(self, context: dict) -> None:
        self._jsa_context = context

    def sheet_tool(self, action: str, params: dict, *, write: bool = False) -> dict:
        if action not in _SHEET_TOOLS:
            raise ValueError("Unsupported sheet tool")
        if write:
            begin_canvas_edit({"link_id": self._file_id}, "et")
        body = invoke(
            "sheet", action, {**params, "file_id": self._file_id}, write=write
        )
        result = _sheet_tool_result(body, write=write)
        if write:
            self._dirty = True
        return result

    @property
    def dirty(self) -> bool:
        return self._dirty

    def save_document(self, file_id: str) -> None:
        if file_id != self._file_id:
            raise ValueError("Save must target the current document")
        if self.application_space_id:
            confirmation = cowrite_save.save_document(file_id)
            version = confirmation.get("version")
            if confirmation.get("ok") is True and type(version) is int and version >= 0:
                self._dirty = False
            else:
                reason = (
                    confirmation.get("error")
                    or confirmation.get("skipped")
                    or "保存接口未返回有效版本，请先核实保存状态"
                )
                self._log_save_failure(reason, stage="application-save")
            return

        save_script = (
            "var wb=Application.ActiveWorkbook; "
            'if(typeof wb.Save!=="function") throw new Error("Workbook.Save is unavailable"); '
        )
        if is_local_doc_id(file_id):
            save_script += (
                "var result=wb.Save(); "
                'if(result && typeof result==="object") return JSON.stringify(result); '
                "return JSON.stringify({saved:wb.Saved});"
            )
        else:
            save_script += "return JSON.stringify(wb.Save());"
        try:
            body = invoke(
                "coop",
                "exec-jsapi",
                {
                    "file_id": file_id,
                    "office_type": "s",
                    "runtime_version": "2.0",
                    "readonly": False,
                    "js_code": save_script,
                },
                write=True,
            )
            confirmation = script_object(body)
            saved_local = (
                is_local_doc_id(file_id)
                and "result" not in confirmation
                and confirmation.get("saved") is True
            )
            if confirmation.get("result") not in ("ok", "nochange") and not saved_local:
                raise RuntimeError("Workbook.Save 未返回明确成功确认，请先核实保存状态")
        except (RuntimeError, TypeError, ValueError) as error:
            self._log_save_failure(error, stage="cli-save")
            return
        self._dirty = False

    def _log_save_failure(self, error: object, *, stage: str) -> None:
        message = safe_error(error)
        if self._wps_sid:
            message = message.replace(self._wps_sid, "[REDACTED]")
        print(f"当前文档保存失败：{message}（stage={stage}）", flush=True)

    def _call(self, service: str, action: str, params: dict, *, write=False) -> dict:
        if write:
            begin_canvas_edit({"link_id": self._file_id}, "et")
        body = invoke(
            service, action, {**params, "file_id": self._file_id}, write=write
        )
        try:
            if service == "coop":
                script_result(body)
            else:
                body = checked_response(body)
        except RuntimeError as error:
            raise RuntimeError(safe_error(error)) from None
        if write:
            self._dirty = True
        return body

    def get_permission(self) -> str:
        app_id = self.application_space_id
        if app_id and app_id == self._write_check_app_id:
            return "check_on_write"
        self._write_check_app_id = ""
        try:
            body = self._call(
                "coop",
                "exec-jsapi",
                {
                    "office_type": "s",
                    "runtime_version": "2.0",
                    "readonly": True,
                    "js_code": "return JSON.stringify({readonly: Application.ActiveWorkbook.ReadOnly});",
                },
            )
        except JSAPIFileInfoDenied:
            if not app_id:
                raise
            # Cache probe unavailability for this route; the write tool owns authorization.
            self._write_check_app_id = app_id
            return "check_on_write"
        permission = script_object(body)
        if type(permission.get("readonly")) is not bool:
            raise RuntimeError(
                "Cannot determine document edit permission from Workbook.ReadOnly"
            )
        return "visible" if permission["readonly"] else "edit"

    def get_sheets_info(self) -> dict:
        result = self._call("sheet", "get-sheets-info", {})
        require_list(result, "sheetsInfo")
        return result

    def add_sheet(
        self,
        name: str,
        *,
        end=True,
        count=1,
        sheet_type="xlWorksheet",
        def_col_width=None,
    ) -> dict:
        if sheet_type != "xlWorksheet":
            raise ValueError("Only xlWorksheet creation is supported")
        params = {"name": name, "end": end, "count": count}
        if def_col_width is not None:
            params["defColWidth"] = def_col_width
        result = self._call("sheet", "add-sheet", params, write=True)
        if type(result.get("sheetId")) is not int:
            raise RuntimeError(
                "CLI add sheet response is missing sheetId; read back before retrying"
            )
        return result

    def rename_sheet(self, sheet_id: int, name: str) -> dict:
        return self._call(
            "sheet",
            "update-sheet",
            {"worksheet_id": sheet_id, "name": name},
            write=True,
        )

    def delete_sheets(self, sheet_ids: list[int]) -> dict:
        if (
            not isinstance(sheet_ids, list)
            or not sheet_ids
            or any(type(i) is not int for i in sheet_ids)
        ):
            raise ValueError("An explicit nonempty worksheet ID list is required")
        return self._call(
            "sheet", "delete-sheets", {"worksheet_ids": sheet_ids}, write=True
        )

    def unmerge_range(self, sheet_id: int, area: dict) -> bool:
        return _structure.unmerge_range(
            sheet_id, area, self._call, local=is_local_doc_id(self._file_id)
        )

    def move_sheet(self, sheet_id: int, reference_id: int, *, before: bool) -> None:
        _structure.move_sheet(
            sheet_id,
            reference_id,
            self._call,
            local=is_local_doc_id(self._file_id),
            before=before,
        )

    def get_range_data(self, sheet_id: int, area: dict) -> dict:
        result = self._call(
            "sheet", "get-range-data", {"worksheet_id": sheet_id, "range": area}
        )
        if "rangeData" in result and result["rangeData"] is None:
            result = {**result, "rangeData": []}
        require_list(result, "rangeData")
        return result

    def update_range_data(self, sheet_id: int, operations: list[dict]) -> dict:
        return self._call(
            "sheet",
            "update-range-data",
            {"worksheet_id": sheet_id, "rangeData": operations},
            write=True,
        )

    def delete_range(self, sheet_id: int, ranges: list[dict], shift: str) -> dict:
        shift_type = {"etShiftUp": "shift_up", "etShiftToLeft": "shift_left"}.get(shift)
        if shift_type is None:
            raise ValueError("Unsupported cell deletion shift")
        return self._call(
            "sheet",
            "delete-range-data",
            {
                "worksheet_id": sheet_id,
                "range_data": _keys(ranges, _snake),
                "shift_type": shift_type,
            },
            write=True,
        )

    def get_data_validations(self, sheet_id: int, area: dict) -> list[dict]:
        area = validation_area(area)
        validation_sheet(sheet_id, self._call)
        return read_validations(sheet_id, area, self._call)

    def create_data_validation(
        self,
        sheet_id: int,
        area: dict,
        items: list[str],
        error_title: str = "",
        error_text: str = "",
    ) -> bool:
        return change_validation(
            sheet_id,
            area,
            "create-data-validations",
            items,
            error_title,
            error_text,
            self._call,
        )

    def update_data_validation(
        self,
        sheet_id: int,
        area: dict,
        items: list[str],
        error_title: str | None = None,
        error_text: str | None = None,
    ) -> bool:
        return change_validation(
            sheet_id,
            area,
            "update-data-validations",
            items,
            error_title,
            error_text,
            self._call,
        )

    def delete_data_validations(self, sheet_id: int, area: dict) -> bool:
        return change_validation(
            sheet_id, area, "delete-data-validations", None, None, None, self._call
        )

    def create_format_condition(self, sheet_id: int, rule: dict) -> dict:
        if is_local_doc_id(self._file_id):
            if rule.get("type") == "rankAverage":
                raise RuntimeError(
                    "当前本地专用工具的排名/平均值规则映射不可靠，已停止创建，避免生成错误规则"
                )
            local_text = rule.get("type") == "containsValue" and rule.get(
                "operator"
            ) in {
                "stringConclude",
                "stringExclude",
                "stringBeginsWith",
                "stringEndsWith",
            }
            local_numeric = rule.get("type") == "valueRange" and rule.get(
                "operator"
            ) in {
                "equal",
                "notEqual",
                "greaterEqual",
                "lessEqual",
            }
            if local_text or local_numeric or rule.get("type") == "expression":
                sheets = self.get_sheets_info()["sheetsInfo"]
                sheet = next(
                    (item for item in sheets if item["sheetId"] == sheet_id), None
                )
                if sheet is None:
                    raise ValueError("Cannot locate conditional format worksheet")
                body = self._call(
                    "coop",
                    "exec-jsapi",
                    {
                        "office_type": "s",
                        "readonly": False,
                        "js_code": local_condition_script(sheet["sheetName"], rule),
                    },
                    write=True,
                )
                if script_object(body).get("created") is not True:
                    raise RuntimeError(
                        "条件格式创建后读回不一致；修改可能已生效，请先查询，勿重复创建"
                    )
                return {}
        return self._call(
            "sheet",
            "create-conditional-format-rules",
            {"worksheet_id": sheet_id, "rule": encode_condition(rule)},
            write=True,
        )

    def get_format_conditions(self, sheet_id: int) -> dict:
        result = self._call(
            "sheet", "get-conditional-format-rules", {"worksheet_id": sheet_id}
        )
        return {"rules": [decode_condition(rule) for rule in condition_rules(result)]}

    def delete_format_condition(self, sheet_id: int, rule: dict) -> dict:
        try:
            return delete_condition(sheet_id, rule, self._call)
        except JSAPIFileInfoDenied:
            raise
        except RuntimeError as error:
            raise RuntimeError(safe_error(error)) from None

    def clear_format_conditions(self, sheet_id: int, ranges: list[dict]) -> dict:
        return self._call(
            "sheet",
            "delete-conditional-format-rules",
            {"worksheet_id": sheet_id, "ranges": _keys(ranges, _snake)},
            write=True,
        )

    def run_script(self, script: str):
        body = self._call(
            "coop",
            "exec-jsapi",
            {"office_type": "s", "js_code": script, "readonly": False},
            write=True,
        )
        return script_result(body)

    def evaluate_script(self, script: str, *, read_only: bool = False) -> dict:
        if not read_only:
            begin_canvas_edit({"link_id": self._file_id}, "et")
        body = invoke(
            "coop",
            "exec-jsapi",
            {
                "file_id": self._file_id,
                "office_type": "s",
                "runtime_version": "2.0",
                "js_code": script,
                "readonly": read_only,
            },
            write=not read_only,
        )
        if "result" not in body:
            raise RuntimeError(
                "kdocs-cli 返回结构异常：缺少 result；修改可能已生效，请先读回确认"
            )
        result = script_result(body)
        if not read_only:
            self._dirty = True
        return {"success": True, "data": {"result": result}}

    def close(self) -> None:
        # The CLI owns transport resources; keep the workbook lifecycle hook.
        pass
