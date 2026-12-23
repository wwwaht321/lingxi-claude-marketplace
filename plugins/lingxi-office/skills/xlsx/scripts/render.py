"""Export PNG with WPS CLI and an internal lbo-cli fallback."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from zipfile import BadZipFile


def _run(command, timeout):
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout)


def _wps_executable():
    executable = os.environ.get("LINGXI_WPSCLI_PROXY_PATH") or "wpscli"
    # The Bash host supplies MSYS paths; CreateProcess requires a native drive path.
    if (sys.platform == "win32" and len(executable) > 3 and executable[0] == "/"
            and executable[1].lower() in "abcdefghijklmnopqrstuvwxyz" and executable[2] == "/"):
        executable = executable[1].upper() + ":" + executable[2:]
    return executable


def _shared_wps_failure(exc):
    reason = str(exc).lower()
    return (isinstance(exc, FileNotFoundError)
            or "timeout waiting for response.init" in reason
            or "bridge init stalled" in reason
            or "wpscli: 当前支持的命令格式" in reason)


def _check_png(path):
    from PIL import Image

    try:
        with Image.open(path) as image:
            if image.format != "PNG":
                raise ValueError(f"Output is not PNG: {path}")
            image.verify()
    except (OSError, SyntaxError) as exc:
        raise ValueError(f"Invalid PNG {path}: {exc}") from exc


def _require_success(process):
    if process.returncode:
        detail = (process.stderr or process.stdout or "").strip()
        raise ValueError(detail[:2000] or f"exit code {process.returncode}")
    try:
        payload = json.loads(process.stdout)
    except (ValueError, TypeError):
        return
    # The CLI can exit zero while the WPS bridge rejects the actual export.
    while isinstance(payload, dict):
        if payload.get("ok") is False or payload.get("success") is False:
            detail = payload.get("error") or payload.get("message") or "WPS CLI reported failure"
            raise ValueError(str(detail)[:2000])
        payload = payload.get("data")



def _range_coverage(sheet, region, sheets):
    from openpyxl.utils.cell import range_boundaries

    entries = sheets if isinstance(sheets, list) else []
    actual = [f"{item.get('name') or '未知工作表'}!{item.get('range') or '未知区域'}"
              for item in entries if isinstance(item, dict)]
    matching = [item for item in entries if isinstance(item, dict) and item.get('name') == sheet]
    status = "unknown"
    if len(entries) == len(matching) == 1:
        try:
            wanted = range_boundaries(region)
            bounds = range_boundaries(matching[0].get("range"))
            if (None not in bounds and 1 <= bounds[0] <= bounds[2] <= 16384
                    and 1 <= bounds[1] <= bounds[3] <= 1048576):
                if bounds == wanted:
                    status = "exact"
                elif (bounds[0] <= wanted[0] and bounds[1] <= wanted[1]
                      and bounds[2] >= wanted[2] and bounds[3] >= wanted[3]):
                    status = "expanded"
                else:
                    status = "incomplete"
        except (ValueError, TypeError):
            pass
    requested = f"{sheet}!{region}"
    return {"status": status, "requested": requested, "actual": actual}


def _render_lbo(source, output, sheet, timeout):
    if "," in sheet:
        raise ValueError("lbo-cli cannot select a single sheet whose name contains a comma")
    fallback_dir = output / f"lbo-{uuid.uuid4().hex}"
    fallback_dir.mkdir()
    process = _run([
        sys.executable, str(Path(__file__).with_name("lbo_cli.py")),
        "render", str(source), "--outdir", str(fallback_dir), "--sheets", sheet,
        "--features", "basic,condfmt,images,theme,charts", "--timeout", str(timeout),
    ], timeout + 10)
    _require_success(process)
    payload = json.loads(process.stdout)
    if not isinstance(payload, dict) or not payload.get("success"):
        raise ValueError("lbo-cli did not report success")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("images"), list) or not data["images"]:
        raise ValueError("lbo-cli did not produce any PNG images")
    images = []
    for value in data["images"]:
        if not isinstance(value, str):
            raise ValueError("lbo-cli returned an invalid PNG path")
        path = Path(value).resolve()
        _check_png(path)
        images.append(str(path))
    return {**data, "images": images}


def render_workbook(filename, *, outdir="preview", sheet=None, region,
                    timeout=180, workspace_roots=(), _wps_state=None):
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries
    from openpyxl.utils.exceptions import InvalidFileException

    result = {"success": False, "attempts": []}
    try:
        source = Path(filename).resolve(strict=True)
        output = Path(outdir).resolve()
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        bounds = range_boundaries(region)
        if (None in bounds or not 1 <= bounds[0] <= bounds[2] <= 16384
                or not 1 <= bounds[1] <= bounds[3] <= 1048576):
            raise ValueError("--range must be a bounded cell range such as A1:D20")
        workbook = load_workbook(source, read_only=True)
        try:
            sheet = sheet if sheet is not None else workbook.sheetnames[0]
            if sheet not in workbook.sheetnames:
                raise ValueError(f"Sheet does not exist: {sheet}")
        finally:
            workbook.close()
        output.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError, BadZipFile, InvalidFileException) as exc:
        result["error"] = str(exc)
        return result

    result["requested"] = {"input": str(source), "sheet": sheet, "range": region}
    process = None
    try:
        skipped_wps = bool(_wps_state and _wps_state.get("unavailable"))
        if skipped_wps:
            raise ValueError(_wps_state["unavailable"])
        executable = _wps_executable()
        if sys.platform == "darwin":
            roots = [Path(root).resolve(strict=True) for root in workspace_roots]
            if not roots or any(not root.is_dir() for root in roots):
                raise ValueError("macOS requires --workspace-root for directory authorization")
            if any(not any(path.is_relative_to(root) for root in roots) for path in (source, output)):
                raise ValueError("--workspace-root must cover both input and output")
            for root in dict.fromkeys(roots):
                process = _run([executable, "grant-dir-access", str(root)], timeout)
                _require_success(process)
        # A fresh path prevents an earlier export from masking this attempt's failure.
        png = output / f"wps-{uuid.uuid4().hex}.png"
        command = [executable, "sheet", "export", str(source), "--format", "png",
                   "--range", region, "--sheet", sheet, "-o", str(png)]
        process = _run(command, timeout)
        _require_success(process)
        _check_png(png)
        result.update(success=True, renderer="wpscli", data={
            "images": [str(png)],
            "sheets": [{"name": sheet, "range": region}],
        })
        result["attempts"].append({"renderer": "wpscli", "success": True})
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        reason = str(exc)
        attempt = {"renderer": "wpscli", "success": False, "error": reason}
        if process is not None:
            attempt.update(returncode=process.returncode, stdout=(process.stdout or "")[:2000],
                           stderr=(process.stderr or "")[:2000])
        if skipped_wps:
            attempt["skipped"] = True
        elif _wps_state is not None and _shared_wps_failure(exc):
            _wps_state["unavailable"] = reason
        result["attempts"].append(attempt)
        result["warning"] = "使用lbo_cli进行渲染"
        print(result["warning"], file=sys.stderr, flush=True)
    try:
        data = _render_lbo(source, output, sheet, timeout)
        coverage = _range_coverage(sheet, region, data.get("sheets"))
        result.update(success=True, renderer="lbo-cli", data=data, range_coverage=coverage)
        result["attempts"].append({"renderer": "lbo-cli", "success": True})
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        result["attempts"].append({"renderer": "lbo-cli", "success": False, "error": str(exc)})
        result["error"] = (f"WPS CLI 导出失败（{result['attempts'][0]['error']}）；"
                           f"lbo-cli 也失败（{exc}），预览未完成。")
        print(result["error"], file=sys.stderr, flush=True)
    return result
