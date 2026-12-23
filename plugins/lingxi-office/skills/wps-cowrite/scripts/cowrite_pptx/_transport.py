"""引擎外的一切：JSAPI 请求、图片上传、kdocs-cli 导出、落盘。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
import zipfile
import zlib
from pathlib import Path
from typing import Any, Mapping

_SCRIPTS = Path(__file__).resolve().parent.parent
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from cowrite_canvas import begin_canvas_edit  # noqa: E402
from cowrite_local import (  # noqa: E402
    LocalSkillServerUnavailableError,
    is_local_doc_id,
    is_local_params,
    normalize_cli_params,
    resolve_cli_route,
)
from cowrite_save import _save_ssl_context, save_document  # noqa: E402

from ._errors import PptxApiError, PptxArgError, PptxError  # noqa: E402

_DOC_TYPE = "pptx"
_JSAPI_TIMEOUT = 45  # 比 CLI 的 HTTP 超时长，留出进程启动和鉴权的时间
_CLI_TIMEOUT = 120
_LINGXI_API_ENV = "LINGXI_API_BASE"
_LINGXI_API = "https://lingxi.wps.cn/api/aioffice/v1"
_MAX_IMAGE_BYTES = 10 << 20
_PDF_POLL_INTERVAL = 2.0
_PDF_POLL_TIMEOUT = 120.0
_FRESH_RETRY_DELAY = 3.0  # 导出页数与文档对不上时，重新保存后等待再导出
# 基于 kdocs-cli 2.7.1 的 wpp 动作名
_MIN_CLI_VERSION = "2.7.1"
_EXPORT_IMAGE = "export.export.image"
_EXPORT_PDF = "export.export.pdf"
# SkillHub audit：kdocs-cli 上报为 X-Client-Component（见 KDOCS_CLIENT_COMPONENT）。
CLIENT_COMPONENT = "wps-cowrite"


def _cli_env() -> dict[str, str]:
    env = os.environ.copy()
    env["KDOCS_CLIENT_COMPONENT"] = CLIENT_COMPONENT
    return env


def _sid() -> str:
    sid = (os.environ.get("TMP_LX_UUID") or "").strip()
    if not sid:
        raise PptxError("缺少登录凭证（TMP_LX_UUID）")
    return sid


def _safe(message: object) -> str:
    text = str(message)
    for key, value in os.environ.items():
        if value and len(value) >= 6 and any(p in key.upper() for p in ("TOKEN", "SID", "TMP_LX", "SECRET")):
            text = text.replace(value, "[REDACTED]")
    return text[:500]


# ---------------------------------------------------------------------------
# JSAPI
# ---------------------------------------------------------------------------

_UNKNOWN = "完成状态未知：修改可能已生效，请先读取确认后再决定是否重试"


def _cli_error_body(output: str) -> dict[str, Any]:
    # kdocs-cli can emit warnings before its one-line JSON error.
    for candidate in (output, *reversed(output.splitlines())):
        try:
            body = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(body, dict) and any(key in body for key in ("code", "http_status", "message")):
            return body
    return {}


def _jsapi_error(body: Mapping[str, Any], detail: str, *, write: bool) -> PptxApiError:
    detail = str(body.get("message") or detail or "空响应")
    if "unknown action" in detail.lower() or "unknown service" in detail.lower():
        return PptxApiError("当前 kdocs-cli 不支持 PPTX JSAPI，请通过 KDOCS_CLI_PATH 指定 2.9.8 或兼容版本")
    status = body.get("http_status")
    code = body.get("code") or status
    hint = _UNKNOWN if write else None
    if status in (401, 403) or code in (400006, "400006"):
        permission = "编辑" if write else "访问"
        hint = "没有这份文档的%s权限，或登录凭证已失效" % permission
    elif isinstance(status, int) and 400 <= status < 500:
        hint = None
    if isinstance(code, (int, str)):
        detail = "[%s] %s" % (code, detail)
    return PptxApiError("脚本执行失败：" + _safe(detail), hint=hint, code=code)


def _post(identity: Mapping[str, str], script: str, *, write: bool, timeout: int = _JSAPI_TIMEOUT) -> Any:
    """通过 kdocs-cli 执行脚本，解析 JS 顶层 return 的 JSON 文本。"""

    try:
        endpoint, _, _ = resolve_cli_route(identity)
    except LocalSkillServerUnavailableError as error:
        raise PptxApiError(str(error)) from None
    if not endpoint:
        _sid()
    cli = _cli_path()
    params = {**identity, "office_type": "p", "js_code": script}
    unknown_hint = _UNKNOWN if write else None
    cli_timeout_ms = 35000 if timeout == _JSAPI_TIMEOUT else max(35000, (timeout - 10) * 1000)
    try:
        reply = _run_cli(cli, ["coop", "exec-jsapi", "--timeout", str(cli_timeout_ms)], params, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise PptxApiError("脚本请求超时", hint=unknown_hint) from None
    except OSError as error:
        raise PptxApiError("无法执行 kdocs-cli：" + _safe(error)) from None
    # CLI 也可能在退出码为 0 时把业务错误写入 stderr。普通警告没有错误回包。
    stderr_error = _cli_error_body(reply.stderr) if reply.stderr.strip() else {}
    if reply.returncode or stderr_error:
        body = stderr_error or _cli_error_body(reply.stdout)
        raise _jsapi_error(body, reply.stderr.strip() or reply.stdout.strip(), write=write)

    try:
        body = json.loads(reply.stdout)
    except ValueError:
        raise PptxApiError("kdocs-cli 返回无效 JSON：" + _safe(reply.stdout or "空响应"), hint=unknown_hint) from None
    result = None
    if isinstance(body, dict):
        if body.get("code") not in (None, 0, "0"):
            raise _jsapi_error(body, reply.stdout.strip(), write=write)
        data = body.get("data")
        result = data["result"] if isinstance(data, dict) and "result" in data else body.get("result")
    if result in (None, "[Undefined]"):
        raise PptxApiError("脚本没有返回执行结果", hint=unknown_hint)
    try:
        return json.loads(result) if isinstance(result, str) else result
    except ValueError:
        raise PptxApiError("脚本返回无法解析：" + _safe(result), hint=unknown_hint) from None


def save_note(doc_id: str) -> str | None:
    """保存文档；没能确认保存时返回一句提醒（之后的下载、截图、导出可能还是旧版本）。"""

    status = save_document(doc_id) or {}
    if status.get("ok") is False:
        return "修改已执行，但没能确认保存（%s）；之后下载、截图或导出可能还是修改前的版本" % _safe(status.get("error"))
    if status.get("ok") is None:
        return "缺少登录凭证，没有执行保存；之后下载、截图或导出可能还是修改前的版本"
    return None


def run(identity: Mapping[str, str], script: str, *, write: bool) -> Mapping[str, Any]:
    """一次请求：写操作先通知宿主（应用内运行时），结束后保存；保存没确认时把提醒放进结果。"""

    doc_id = next(iter(identity.values()))
    if write and ((os.environ.get("KDOCS_CLI_APP_ID") or "").strip() or is_local_doc_id(doc_id)):
        begin_canvas_edit(identity, _DOC_TYPE)
    note = None
    try:
        result = _post(identity, script, write=write)
    finally:
        if write:
            note = save_note(doc_id)
    if not isinstance(result, Mapping) or "ok" not in result:
        raise PptxApiError("JSAPI 返回格式异常：" + _safe(result), hint=_UNKNOWN if write else None)
    if note:
        result = dict(result)
        result["w"] = list(result.get("w") or []) + [note]
    return result


# ---------------------------------------------------------------------------
# 图片：本地文件和外部链接先上传到灵犀拿站内短链，再交给引擎取图（data URI 实测不稳定）
# ---------------------------------------------------------------------------

_IMAGE_TYPES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)
_SHORT_LINK = re.compile(r"^https?://lingxi\.wps\.cn/api/aioffice/v1/short_link/", re.I)
_UPLOADED: dict[str, str] = {}


def _image_mime(raw: bytes) -> str | None:
    for magic, mime in _IMAGE_TYPES:
        if raw.startswith(magic):
            return mime
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    head = raw[:512].lstrip(b"\xef\xbb\xbf").lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in raw[:2048].lower()):
        return "image/svg+xml"
    return None


def _image_bytes(src: str) -> tuple[bytes, str]:
    if re.match(r"https?://", src, re.I):
        request = urllib.request.Request(src, method="GET", headers={"User-Agent": "Mozilla/5.0"})
        context = _save_ssl_context() if request.type == "https" else None
        try:
            with urllib.request.urlopen(request, timeout=20, context=context) as response:
                raw = response.read(_MAX_IMAGE_BYTES + 1)
        except OSError as error:
            raise PptxArgError("图片链接无法下载：%s（%s）" % (src, _safe(error))) from None
    else:
        path = Path(src).expanduser()
        if not path.is_file():
            raise PptxArgError("找不到图片文件：%s（相对路径以当前工作目录为准）" % src)
        raw = path.read_bytes()
    if len(raw) > _MAX_IMAGE_BYTES:
        raise PptxArgError("图片超过 %d MB，请先压缩：%s" % (_MAX_IMAGE_BYTES >> 20, src))
    mime = _image_mime(raw)
    if mime == "image/svg+xml":
        raise PptxArgError("暂不支持 SVG，请先转成 PNG：" + src)
    if not mime:
        raise PptxArgError("不是可识别的图片（支持 PNG、JPEG、GIF、BMP、WebP）：" + src)
    return raw, mime


def _lingxi_post(path: str, body: bytes, content_type: str, *, cookie: bool) -> Mapping[str, Any]:
    headers = {"Content-Type": content_type}
    if cookie:
        headers["Cookie"] = "wps_sid=" + _sid()
    base = os.environ.get(_LINGXI_API_ENV) or _LINGXI_API
    request = urllib.request.Request(base + path, data=body, method="POST", headers=headers)
    context = _save_ssl_context() if request.type == "https" else None
    try:
        with urllib.request.urlopen(request, timeout=30, context=context) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        raise PptxApiError("图片上传失败（%s）" % _safe(error)) from None


def image_url(src: str) -> str:
    """把图片来源换成引擎能直接取的站内短链；同一进程内相同内容只上传一次。"""

    if not isinstance(src, str) or not src.strip():
        raise PptxArgError("图片来源须为本地文件路径或图片链接")
    src = src.strip()
    if _SHORT_LINK.match(src):
        return src
    raw, mime = _image_bytes(src)
    digest = hashlib.sha1(raw).hexdigest()
    if digest in _UPLOADED:
        return _UPLOADED[digest]
    boundary = uuid.uuid4().hex
    body = (
        ('--%s\r\nContent-Disposition: form-data; name="image"; filename="image.%s"\r\nContent-Type: %s\r\n\r\n'
         % (boundary, mime.split("/")[-1], mime)).encode()
        + raw + ("\r\n--%s--\r\n" % boundary).encode()
    )
    up = _lingxi_post("/sessions/images", body, "multipart/form-data; boundary=" + boundary, cookie=True)
    file_url = ((up.get("data") or {}) if isinstance(up, Mapping) else {}).get("file_url")
    if not file_url:
        raise PptxApiError("图片上传失败（%s）" % _safe(json.dumps(up, ensure_ascii=False)[:200]))
    sl = _lingxi_post("/short_link", urllib.parse.urlencode({"original_url": file_url}).encode(),
                      "application/x-www-form-urlencoded", cookie=False)
    key = (sl.get("data") or sl).get("short_link") if isinstance(sl, Mapping) else None
    if not key:
        raise PptxApiError("图片上传失败（未取得短链）")
    url = key if str(key).startswith("http") else (os.environ.get(_LINGXI_API_ENV) or _LINGXI_API) + "/short_link/" + str(key)
    _UPLOADED[digest] = url
    return url


# ---------------------------------------------------------------------------
# kdocs-cli 调用与导出
# ---------------------------------------------------------------------------

def _cli_path() -> str:
    """宿主注入的 KDOCS_CLI_PATH 优先，否则用 PATH 上的 kdocs-cli；不做任何下载或私有目录兜底。"""

    configured = (os.environ.get("KDOCS_CLI_PATH") or "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if not candidate.is_file():
            raise PptxError("KDOCS_CLI_PATH 未指向有效文件：" + str(candidate))
        return str(candidate)
    found = shutil.which("kdocs-cli")
    if not found:
        raise PptxError("未找到 kdocs-cli，请设置 KDOCS_CLI_PATH")
    return found


def _run_cli(cli: str, args: list[str], params: Mapping[str, Any], *, timeout: int) -> subprocess.CompletedProcess[str]:
    env = _cli_env()
    try:
        endpoint, host_header, app_id = resolve_cli_route(params)
    except LocalSkillServerUnavailableError as error:
        raise PptxApiError(str(error)) from None
    payload = normalize_cli_params(params)
    command = [cli]
    if endpoint:
        command += ["--endpoint", endpoint]
        if host_header:
            command += ["--host", host_header]
    command += args
    if not app_id:
        app_id = (env.get("KDOCS_CLI_APP_ID") or "").strip() or None
    if app_id:
        command += ["--appid", app_id]
    return subprocess.run(
        command, input=json.dumps(payload, ensure_ascii=False), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False, env=env,
    )


def _cli_version(cli: str) -> str:
    try:
        out = subprocess.run([cli, "version"], capture_output=True, text=True, timeout=10, check=False)
        return (out.stdout or out.stderr).strip().splitlines()[0][:40]
    except (OSError, subprocess.SubprocessError, IndexError):
        return "未知"


def _unwrap(value: Any) -> Any:
    for _ in range(8):
        if not isinstance(value, dict):
            return value
        code = value.get("code", value.get("errno"))
        if code not in (None, 0, "0") or value.get("success") is False:
            raise PptxError("导出服务失败：" + _safe(value.get("message") or value.get("msg") or value), code=code)
        if "data" in value and any(k in value for k in ("code", "errno", "message", "msg")):
            value = value["data"]
            continue
        return value
    return value


def invoke_cli(action: str, params: Mapping[str, Any]) -> Any:
    try:
        endpoint, _, _ = resolve_cli_route(params)
    except LocalSkillServerUnavailableError as error:
        raise PptxError(str(error)) from None
    if not endpoint:
        _sid()  # 云端导出同样需要登录凭证，缺失时在这里报清楚
    cli = _cli_path()
    try:
        result = _run_cli(cli, ["wpp", action, "-", "--compact", "--timeout", "60000"], params, timeout=_CLI_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise PptxError("导出请求超时") from None
    except OSError as error:
        raise PptxError("无法执行导出工具：" + _safe(error)) from None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        detail = result.stderr or result.stdout or "空响应"
        if "unknown action" in detail:
            raise PptxError(
                "kdocs-cli 版本不兼容：当前 %s（%s），导出需要 %s 及以上" % (_cli_version(cli), cli, _MIN_CLI_VERSION)
            ) from None
        raise PptxError("导出工具返回无效 JSON：" + _safe(detail)) from None
    return _unwrap(data)


def _temp_file(suffix: str = "", base_dir: Path | None = None) -> Path:
    """中间文件放临时目录：受限沙箱下可放工作区内临时子目录，其余放系统临时目录（匹配宿主删除策略）。"""

    fd, name = tempfile.mkstemp(prefix="cowrite_pptx_", suffix=suffix, dir=str(base_dir) if base_dir else None)
    os.close(fd)
    return Path(name)


def _place(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        mask = os.umask(0)
        os.umask(mask)
        try:
            os.chmod(src, 0o666 & ~mask)  # mkstemp 建的是 0600，按常规文件权限交付
        except OSError:
            pass
    else:
        # Windows 同卷 os.replace 会保留源文件 ACL 而不继承目标目录 ACL；
        # 源文件在系统临时目录（如受限沙箱 %TEMP%）而目标在其外时，改为复制落盘以继承目标目录 ACL。
        sys_tmp = Path(tempfile.gettempdir())
        if _is_inside(src, sys_tmp) and not _is_inside(dest, sys_tmp):
            shutil.copyfile(src, dest)
            try:
                src.unlink(missing_ok=True)
            except OSError:
                pass
            return
    try:
        os.replace(src, dest)
    except OSError:
        shutil.copyfile(src, dest)


def _download(url: str, dest: Path) -> int:
    request = urllib.request.Request(url, method="GET")
    context = _save_ssl_context() if request.type == "https" else None
    tmp = _temp_file(dest.suffix)
    try:
        try:
            with urllib.request.urlopen(request, timeout=_CLI_TIMEOUT, context=context) as response, tmp.open("wb") as out:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
        except OSError as error:
            raise PptxError("下载导出文件失败：" + _safe(error)) from None
        _place(tmp, dest)
        return dest.stat().st_size
    finally:
        tmp.unlink(missing_ok=True)


_INVALID_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def _stem(title: str) -> str:
    return (_INVALID_NAME.sub("_", Path(title or "").stem).strip(" ._") or "presentation")[:80]


def resolve_path(path: str | None, default: str) -> Path:
    target = Path(path).expanduser() if path else Path(default)
    if not target.is_absolute():
        target = Path.cwd() / target
    return target.resolve()


def _unzip_pages(archive: Path, folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = Path(info.filename).name
            if info.is_dir() or not name or name.startswith("."):
                continue
            (folder / name).write_bytes(zf.read(info))
    files = [p for p in folder.iterdir() if p.suffix.lower() == ".png"]

    def order(p: Path) -> tuple[int, str]:
        nums = re.findall(r"\d+", p.stem)
        return (int(nums[-1]) if nums else 0, p.name)

    return sorted(files, key=order)


def page_images(identity: Mapping[str, str], dpi: int) -> list[Path]:
    """逐页导出全稿 PNG（服务端忽略页码参数，只支持 PNG），返回按页序排列的临时文件。"""

    data = invoke_cli(_EXPORT_IMAGE, {
        **identity, "image_type": "PNG", "dpi": dpi, "water_mark": False, "combine_long_pic": False,
    })
    url = (data or {}).get("url")
    if not url:
        raise PptxError("图片导出未返回下载地址")
    tmp = Path(tempfile.mkdtemp(prefix="cowrite_pptx_"))
    _download(url, tmp / "pages.zip")
    return _unzip_pages(tmp / "pages.zip", tmp / "pages")


def _slice_pdf(path: Path, pages: list[int], tmp_dir: Path | None = None) -> str | None:
    try:
        from pypdf import PdfReader, PdfWriter  # type: ignore
    except ImportError:
        try:
            from PyPDF2 import PdfReader, PdfWriter  # type: ignore
        except ImportError:
            return "当前环境缺少 pypdf，已导出全稿 PDF（未按页截取）"
    reader = PdfReader(str(path))
    writer = PdfWriter()
    for p in pages:
        if 1 <= p <= len(reader.pages):
            writer.add_page(reader.pages[p - 1])
    tmp = _temp_file(".pdf", base_dir=tmp_dir)
    try:
        with tmp.open("wb") as fh:
            writer.write(fh)
        _place(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return None


# ---------------------------------------------------------------------------
# 本地 WO 文档：通过 PPT JSAPI 导出 PDF / PNG / 长图 / 截图
# ---------------------------------------------------------------------------

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_WORKSPACE_DIR_ENV = "WORKSPACE_DIR"
_SANDBOX_POLICY_MODE_ENV = "LINGXI_SANDBOX_POLICY_MODE"
_SANDBOX_CONFINED_MODE = "apply-acl"


def _is_inside(path: Path, parent: Path) -> bool:
    path_resolved = path.resolve()
    parent_resolved = parent.resolve()
    try:
        return path_resolved.is_relative_to(parent_resolved)
    except AttributeError:
        return parent_resolved in path_resolved.parents or path_resolved == parent_resolved


def _workspace_dir() -> Path | None:
    raw = (os.environ.get(_WORKSPACE_DIR_ENV) or "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def _safe_leaf_name(raw: str, default: str) -> str:
    if raw.endswith(("/", "\\")):
        return default
    cleaned = raw.replace("\\", "/").strip().rstrip("/")
    name = Path(cleaned).name if cleaned else ""
    if not name or name in (".", ".."):
        return default
    safe = _INVALID_NAME.sub("_", name).strip()
    return safe or default


def _resolve_workspace_path(
    path: str | None,
    default: str,
    *,
    is_dir: bool = False,
) -> tuple[Path, str | None, Path | None]:
    """解析本地导出交付路径，返回 (target_path, redirect_notice, workspace_dir)。

    设置 WORKSPACE_DIR 时始终交付到工作目录内，避免沙箱权限拒绝；
    调用方传入工作目录外的路径时，自动收敛到工作目录下并生成友好提示。
    """
    workspace = _workspace_dir()
    if workspace is None:
        return resolve_path(path, default), None, None

    if not path or not str(path).strip():
        return (workspace / default).resolve(), None, workspace

    raw = str(path).strip()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = workspace / candidate
    resolved = candidate.resolve()

    if _is_inside(resolved, workspace):
        if not is_dir and (resolved == workspace or resolved.is_dir()):
            resolved = (resolved / default).resolve()
        return resolved, None, workspace

    leaf = _safe_leaf_name(raw, default)
    redirected = (workspace / leaf).resolve()
    if not _is_inside(redirected, workspace) or (not is_dir and (redirected == workspace or redirected.is_dir())):
        redirected = (workspace / default).resolve()
    notice = "受沙箱权限限制，导出结果已保存至工作目录：%s（原指定路径 %s 不在工作目录内）" % (redirected, raw)
    return redirected, notice, workspace


def _mkdir_inherited_temp(parent: Path, prefix: str) -> Path:
    """使用默认权限普通 mkdir 创建临时子目录，避免 tempfile.mkdtemp(0o700) 在 Windows 上切断父目录 ACL 继承。"""
    parent.mkdir(parents=True, exist_ok=True)
    for _ in range(32):
        candidate = parent / (prefix + uuid.uuid4().hex[:10])
        try:
            candidate.mkdir(exist_ok=False)
            return candidate
        except FileExistsError:
            continue
    raise PptxError("无法创建导出中转目录：" + str(parent))


def _local_staging_dir(workspace: Path | None) -> Path:
    """为本地 JSAPI 导出创建中转目录：受限沙箱模式且存在 WORKSPACE_DIR 时放工作区内，避免跨账户 %TEMP% 权限冲突。"""
    if workspace is not None and os.environ.get(_SANDBOX_POLICY_MODE_ENV) == _SANDBOX_CONFINED_MODE:
        try:
            return _mkdir_inherited_temp(workspace, ".cowrite_pptx_tmp_")
        except OSError:
            pass
    return _mkdir_inherited_temp(Path(tempfile.gettempdir()), "cowrite_pptx_")


def _deliver_file(src: Path, dest: Path, tmp_dir: Path) -> None:
    """交付导出文件：临时目录内直接移入，外部路径先复制到临时文件再交付，不删改源路径。"""
    src_resolved = src.resolve()
    if _is_inside(src_resolved, tmp_dir):
        _place(src_resolved, dest)
        return
    tmp = _temp_file(dest.suffix, base_dir=tmp_dir)
    try:
        shutil.copyfile(src_resolved, tmp)
        _place(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _existing_file(raw: object) -> Path | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        candidate = Path(raw.strip())
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    except OSError:
        return None
    return None


def _extract_exported_entries(data: Any) -> tuple[dict[int, Path], list[Path]]:
    """从 exportPresentation / Slide.Export 返回的 data 中提取已存在的导出文件路径。"""
    indexed: dict[int, Path] = {}
    paths: list[Path] = []
    seen: set[Path] = set()

    def add_path(raw: object, page: object = None) -> None:
        path = _existing_file(raw)
        if path is None:
            return
        resolved = path.resolve()
        if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
            indexed.setdefault(page, path)
        if resolved not in seen:
            seen.add(resolved)
            paths.append(path)

    def walk(node: Any) -> None:
        if isinstance(node, str):
            add_path(node)
            return
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if isinstance(node, Mapping):
            page = None
            for key in ("slideIndex", "slide_index", "page", "index"):
                val = node.get(key)
                if isinstance(val, int) and not isinstance(val, bool) and val >= 1:
                    page = val
                    break
            for key in ("path", "file", "output"):
                if key in node:
                    add_path(node.get(key), page=page)
            for key in ("files", "paths", "outputs", "images"):
                val = node.get(key)
                if isinstance(val, (list, Mapping, str)):
                    walk(val)

    walk(data)
    return indexed, paths


def _trailing_num(path: Path) -> int | None:
    nums = re.findall(r"\d+", path.stem)
    return int(nums[-1]) if nums else None


def _png_sort_key(path: Path) -> tuple[int, str]:
    num = _trailing_num(path)
    return (num if num is not None else 0, path.name)


def _resolve_exported_images(
    data: Any,
    tmp_dir: Path,
    expected_output: Path,
    wanted: list[int],
    total: int | None,
) -> dict[int, Path]:
    indexed, data_paths = _extract_exported_entries(data)
    if indexed and all(p in indexed for p in wanted):
        return {p: indexed[p] for p in wanted}

    disk_pngs = sorted(
        (p for p in tmp_dir.rglob("*") if p.is_file() and p.suffix.lower() == ".png" and p.stat().st_size > 0),
        key=_png_sort_key,
    )
    data_pngs = [p for p in data_paths if p.suffix.lower() == ".png"] or data_paths
    all_files: list[Path] = []
    seen: set[Path] = set()
    for p in (*data_pngs, *disk_pngs):
        resolved = p.resolve()
        if resolved not in seen:
            seen.add(resolved)
            all_files.append(p)

    def map_by_num(candidates: list[Path]) -> dict[int, Path]:
        mapping: dict[int, Path] = {}
        for f in candidates:
            num = _trailing_num(f)
            if num is None or num in mapping:
                return {}
            mapping[num] = f
        return mapping

    if len(wanted) == 1:
        page = wanted[0]
        for direct in (expected_output, expected_output.with_name("%s_%d.png" % (expected_output.stem, page))):
            if direct.is_file() and direct.stat().st_size > 0:
                return {page: direct}
        if len(all_files) == 1:
            return {page: all_files[0]}
        by_num = map_by_num(all_files)
        if page in by_num:
            return {page: by_num[page]}
        if len(all_files) >= page:
            ordered = sorted(all_files, key=_png_sort_key)
            return {page: ordered[page - 1]}
        raise PptxError("图片导出未生成目标页文件（第 %d 页）" % page)

    if len(data_pngs) == len(wanted):
        by_num = map_by_num(data_pngs)
        if by_num and all(p in by_num for p in wanted):
            return {p: by_num[p] for p in wanted}
        return dict(zip(wanted, data_pngs))

    by_num = map_by_num(all_files)
    if by_num and all(p in by_num for p in wanted):
        return {p: by_num[p] for p in wanted}

    if len(all_files) == len(wanted):
        return dict(zip(wanted, sorted(all_files, key=_png_sort_key)))

    if (total and len(all_files) == total) or len(all_files) >= max(wanted):
        ordered = sorted(all_files, key=_png_sort_key)
        return {p: ordered[p - 1] for p in wanted}

    raise PptxError("图片导出文件数量异常：需要 %d 页，实际生成 %d 个文件" % (len(wanted), len(all_files)))


def _build_local_pdf_script(output_path: Path) -> str:
    out_js = json.dumps(str(output_path), ensure_ascii=False)
    return (
        "return JSON.stringify((function () {"
        "try {"
        "const pres = Application.ActivePresentation;"
        "const count = Number(pres.Slides.Count || 0);"
        "const output = " + out_js + ";"
        "if (typeof exportPresentation === 'function') {"
        "const res = exportPresentation({ format: 'PDF', output: output });"
        "if (res && res.ok === false) return { ok: false, error: String(res.message || 'exportPresentation PDF 失败'), count: count };"
        "return { ok: true, method: 'exportPresentation', count: count, data: res && res.data !== undefined ? res.data : res };"
        "}"
        "if (pres.ExportAsFixedFormat) {"
        "const pdfType = typeof ppFixedFormatTypePDF === 'number' ? ppFixedFormatTypePDF : 2;"
        "pres.ExportAsFixedFormat(output, pdfType);"
        "return { ok: true, method: 'ExportAsFixedFormat', count: count, data: { path: output } };"
        "}"
        "return { ok: false, error: '当前演示环境不支持导出 PDF', count: count };"
        "} catch (e) {"
        "return { ok: false, error: String((e && e.message) || e) };"
        "}"
        "})(), (k, v) => (typeof v === 'bigint' ? Number(v) : v));"
    )


def _build_local_image_script(tmp_dir: Path, output_path: Path, pages: list[int] | None, dpi: int) -> str:
    out_js = json.dumps(str(output_path), ensure_ascii=False)
    dir_js = json.dumps(str(tmp_dir), ensure_ascii=False)
    sep_js = json.dumps(os.sep, ensure_ascii=False)
    pages_js = json.dumps(pages, ensure_ascii=False)
    return (
        "return JSON.stringify((function () {"
        "try {"
        "const pres = Application.ActivePresentation;"
        "const count = Number(pres.Slides.Count || 0);"
        "const dpi = " + str(int(dpi)) + ";"
        "let sw = 0, sh = 0;"
        "try { sw = Number(pres.PageSetup.SlideWidth || 0); sh = Number(pres.PageSetup.SlideHeight || 0); } catch (e) {}"
        "const scaleWidth = Math.max(1, Math.round((sw > 0 ? sw : 720) * dpi / 72));"
        "const scaleHeight = Math.max(1, Math.round((sh > 0 ? sh : 540) * dpi / 72));"
        "const reqPages = " + pages_js + ";"
        "const pages = Array.isArray(reqPages) && reqPages.length ? reqPages : [];"
        "if (!pages.length) { for (let i = 1; i <= count; i++) pages.push(i); }"
        "if (!pages.length) return { ok: false, error: '演示文稿没有可导出的幻灯片', count: count };"
        "for (let i = 0; i < pages.length; i++) {"
        "if (pages[i] < 1 || pages[i] > count) return { ok: false, error: '页码越界：' + pages[i] + '（共 ' + count + ' 页）', count: count };"
        "}"
        "const output = " + out_js + ";"
        "if (typeof exportPresentation === 'function') {"
        "const res = exportPresentation({ format: 'IMAGE', output: output, slideIndexes: pages, imageType: 'PNG', scaleWidth: scaleWidth, scaleHeight: scaleHeight });"
        "if (res && res.ok === false) return { ok: false, error: String(res.message || 'exportPresentation IMAGE 失败'), count: count };"
        "return { ok: true, method: 'exportPresentation', count: count, pages: pages, scaleWidth: scaleWidth, scaleHeight: scaleHeight, data: res && res.data !== undefined ? res.data : res };"
        "}"
        "const dir = " + dir_js + ";"
        "const sep = " + sep_js + ";"
        "const files = [];"
        "for (let i = 0; i < pages.length; i++) {"
        "const p = pages[i];"
        "const s = pres.Slides.Item(p);"
        "if (!s || !s.Export) return { ok: false, error: '当前演示环境不支持导出图片', count: count };"
        "const filePath = dir + sep + 'slide_' + p + '.png';"
        "s.Export(filePath, 'PNG', scaleWidth, scaleHeight);"
        "files.push({ page: p, path: filePath });"
        "}"
        "return { ok: true, method: 'Slide.Export', count: count, pages: pages, scaleWidth: scaleWidth, scaleHeight: scaleHeight, data: { files: files } };"
        "} catch (e) {"
        "return { ok: false, error: String((e && e.message) || e) };"
        "}"
        "})(), (k, v) => (typeof v === 'bigint' ? Number(v) : v));"
    )


def _local_jsapi_export_pdf(identity: Mapping[str, str], tmp_dir: Path) -> tuple[Path, int]:
    out_path = (tmp_dir / "export.pdf").resolve()
    res = _post(identity, _build_local_pdf_script(out_path), write=False, timeout=_CLI_TIMEOUT)
    if not isinstance(res, Mapping) or res.get("ok") is not True:
        err = res.get("error") if isinstance(res, Mapping) else res
        raise PptxError("PDF 导出失败：" + _safe(err or "未知错误"))
    actual_count = res.get("count") if isinstance(res.get("count"), int) else 0
    if out_path.is_file() and out_path.stat().st_size > 0:
        return out_path, actual_count
    _, data_paths = _extract_exported_entries(res.get("data"))
    for candidate in data_paths:
        if candidate.suffix.lower() == ".pdf":
            return candidate, actual_count
    if data_paths:
        return data_paths[0], actual_count
    for candidate in sorted(tmp_dir.rglob("*")):
        if candidate.is_file() and candidate.suffix.lower() == ".pdf" and candidate.stat().st_size > 0:
            return candidate, actual_count
    raise PptxError("PDF 导出未生成输出文件")


def _local_jsapi_export_images(
    identity: Mapping[str, str],
    tmp_dir: Path,
    pages: list[int] | None,
    dpi: int,
) -> tuple[dict[int, Path], int, list[int]]:
    out_path = (tmp_dir / "slide.png").resolve()
    res = _post(identity, _build_local_image_script(tmp_dir.resolve(), out_path, pages, dpi), write=False, timeout=_CLI_TIMEOUT)
    if not isinstance(res, Mapping) or res.get("ok") is not True:
        err = res.get("error") if isinstance(res, Mapping) else res
        raise PptxError("图片导出失败：" + _safe(err or "未知错误"))
    actual_count = res.get("count") if isinstance(res.get("count"), int) else 0
    raw_pages = res.get("pages")
    if isinstance(raw_pages, list) and raw_pages and all(isinstance(p, int) and not isinstance(p, bool) for p in raw_pages):
        wanted = list(raw_pages)
    elif pages:
        wanted = list(pages)
    else:
        wanted = list(range(1, actual_count + 1))
    if not wanted:
        raise PptxError("演示文稿没有可导出的幻灯片")
    rendered = _resolve_exported_images(res.get("data"), tmp_dir, out_path, wanted, actual_count or None)
    return rendered, actual_count, wanted


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _parse_png(raw: bytes) -> tuple[int, int, int, int, bytes, bytes | None, bytes | None]:
    if not raw.startswith(_PNG_SIG):
        raise PptxError("导出图片不是有效的 PNG 文件")
    pos = len(_PNG_SIG)
    ihdr: tuple[int, int, int, int, int, int, int] | None = None
    idat: list[bytes] = []
    plte: bytes | None = None
    trns: bytes | None = None
    while pos + 8 <= len(raw):
        length, ctype = struct.unpack(">I4s", raw[pos : pos + 8])
        data_start = pos + 8
        data_end = data_start + length
        if data_end + 4 > len(raw):
            raise PptxError("PNG 数据不完整")
        data = raw[data_start:data_end]
        pos = data_end + 4
        if ctype == b"IHDR":
            if length != 13:
                raise PptxError("PNG IHDR 长度异常")
            ihdr = struct.unpack(">IIBBBBB", data)
        elif ctype == b"PLTE":
            plte = data
        elif ctype == b"tRNS":
            trns = data
        elif ctype == b"IDAT":
            idat.append(data)
        elif ctype == b"IEND":
            break
    if ihdr is None or not idat:
        raise PptxError("PNG 缺少必要数据块")
    width, height, bit_depth, color_type, compression, filter_method, interlace = ihdr
    if compression != 0 or filter_method != 0 or interlace != 0 or color_type not in _PNG_CHANNELS:
        raise PptxError("当前环境缺少 Pillow，无法拼接此 PNG 格式；请安装 Pillow 后重试")
    try:
        decompressed = zlib.decompress(b"".join(idat))
    except zlib.error as error:
        raise PptxError("PNG 解压失败：" + _safe(error)) from None
    channels = _PNG_CHANNELS[color_type]
    stride = (width * channels * bit_depth + 7) // 8
    if len(decompressed) != height * (1 + stride):
        raise PptxError("PNG 扫描行长度不匹配")
    return width, height, bit_depth, color_type, decompressed, plte, trns


def _normalize_png_first_row(decompressed: bytes, stride: int, bpp: int) -> bytes:
    """将图片第 0 行改写为不依赖前一行的过滤方式，便于直接纵向拼接扫描行。"""
    if not decompressed:
        return decompressed
    ftype = decompressed[0]
    if ftype in (0, 1):
        return decompressed
    if ftype == 2:
        return b"\x00" + decompressed[1:]
    if ftype == 4:
        return b"\x01" + decompressed[1:]
    if ftype == 3:
        row0 = decompressed[1 : 1 + stride]
        recon = bytearray(stride)
        for i in range(stride):
            left = recon[i - bpp] if i >= bpp else 0
            recon[i] = (row0[i] + (left >> 1)) & 0xFF
        return b"\x00" + bytes(recon) + decompressed[1 + stride :]
    raise PptxError("不支持的 PNG 过滤类型：%d" % ftype)


def _unfilter_png_rgba8(
    width: int,
    height: int,
    color_type: int,
    decompressed: bytes,
    plte: bytes | None,
    trns: bytes | None,
) -> list[bytes]:
    channels = _PNG_CHANNELS[color_type]
    stride = width * channels
    bpp = channels
    prev = bytearray(stride)
    rows: list[bytes] = []
    pos = 0
    for _ in range(height):
        ftype = decompressed[pos]
        src = decompressed[pos + 1 : pos + 1 + stride]
        pos += 1 + stride
        cur = bytearray(stride)
        if ftype == 0:
            cur[:] = src
        elif ftype == 1:
            for i in range(stride):
                cur[i] = (src[i] + (cur[i - bpp] if i >= bpp else 0)) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (src[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (src[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (src[i] + pr) & 0xFF
        else:
            raise PptxError("不支持的 PNG 过滤类型：%d" % ftype)
        prev = cur
        if color_type == 6:
            rows.append(bytes(cur))
        elif color_type == 2:
            rgba = bytearray(width * 4)
            rgba[0::4] = cur[0::3]
            rgba[1::4] = cur[1::3]
            rgba[2::4] = cur[2::3]
            rgba[3::4] = bytes([255]) * width
            rows.append(bytes(rgba))
        elif color_type == 0:
            rgba = bytearray(width * 4)
            rgba[0::4] = cur
            rgba[1::4] = cur
            rgba[2::4] = cur
            rgba[3::4] = bytes([255]) * width
            rows.append(bytes(rgba))
        elif color_type == 4:
            rgba = bytearray(width * 4)
            rgba[0::4] = cur[0::2]
            rgba[1::4] = cur[0::2]
            rgba[2::4] = cur[0::2]
            rgba[3::4] = cur[1::2]
            rows.append(bytes(rgba))
        elif color_type == 3 and plte is not None:
            rgba = bytearray(width * 4)
            for i, idx in enumerate(cur):
                off = idx * 3
                rgba[i * 4 : i * 4 + 3] = plte[off : off + 3] if off + 3 <= len(plte) else b"\x00\x00\x00"
                rgba[i * 4 + 3] = trns[idx] if (trns is not None and idx < len(trns)) else 255
            rows.append(bytes(rgba))
        else:
            raise PptxError("当前环境缺少 Pillow，无法拼接此 PNG 格式；请安装 Pillow 后重试")
    return rows


def _stitch_pngs_pillow(paths: list[Path], dest: Path, tmp_dir: Path | None = None) -> bool:
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return False
    images = []
    try:
        for path in paths:
            with Image.open(path) as im:
                images.append(im.convert("RGBA"))
        width = max(im.width for im in images)
        height = sum(im.height for im in images)
        has_alpha = any(im.getextrema()[3][0] < 255 for im in images)
        mode = "RGBA" if has_alpha else "RGB"
        bg = (255, 255, 255, 255) if has_alpha else (255, 255, 255)
        canvas = Image.new(mode, (width, height), bg)
        y = 0
        for im in images:
            x = (width - im.width) // 2
            canvas.paste(im if has_alpha else im.convert("RGB"), (x, y))
            y += im.height
        tmp = _temp_file(".png", base_dir=tmp_dir)
        try:
            canvas.save(tmp, format="PNG")
            _place(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
    finally:
        for im in images:
            im.close()
    return True


def _stitch_pngs_stdlib(paths: list[Path], dest: Path, tmp_dir: Path | None = None) -> None:
    parsed = [_parse_png(path.read_bytes()) for path in paths]
    first_w, _, first_depth, first_ct, _, first_plte, first_trns = parsed[0]
    uniform = all(
        w == first_w and bd == first_depth and ct == first_ct
        and plte == first_plte and trns == first_trns
        for w, _, bd, ct, _, plte, trns in parsed
    )
    if uniform:
        total_height = sum(item[1] for item in parsed)
        channels = _PNG_CHANNELS[first_ct]
        stride = (first_w * channels * first_depth + 7) // 8
        bpp = max(1, (channels * first_depth + 7) // 8)
        body = bytearray()
        for idx, (_, _, _, _, decompressed, _, _) in enumerate(parsed):
            body.extend(decompressed if idx == 0 else _normalize_png_first_row(decompressed, stride, bpp))
        chunks = [
            _PNG_SIG,
            _png_chunk(b"IHDR", struct.pack(">IIBBBBB", first_w, total_height, first_depth, first_ct, 0, 0, 0)),
        ]
        if first_plte is not None:
            chunks.append(_png_chunk(b"PLTE", first_plte))
        if first_trns is not None:
            chunks.append(_png_chunk(b"tRNS", first_trns))
        chunks.append(_png_chunk(b"IDAT", zlib.compress(bytes(body))))
        chunks.append(_png_chunk(b"IEND", b""))
        png_bytes = b"".join(chunks)
    else:
        if any(bd != 8 for _, _, bd, _, _, _, _ in parsed):
            raise PptxError("当前环境缺少 Pillow，无法拼接此 PNG 格式；请安装 Pillow 后重试")
        max_w = max(item[0] for item in parsed)
        total_height = sum(item[1] for item in parsed)
        body = bytearray()
        for w, h, _, ct, decompressed, plte, trns in parsed:
            pad_left = ((max_w - w) // 2) * 4
            pad_right = (max_w - w - (max_w - w) // 2) * 4
            left_bytes = b"\xff" * pad_left
            right_bytes = b"\xff" * pad_right
            for row in _unfilter_png_rgba8(w, h, ct, decompressed, plte, trns):
                body.append(0)
                body.extend(left_bytes)
                body.extend(row)
                body.extend(right_bytes)
        png_bytes = b"".join([
            _PNG_SIG,
            _png_chunk(b"IHDR", struct.pack(">IIBBBBB", max_w, total_height, 8, 6, 0, 0, 0)),
            _png_chunk(b"IDAT", zlib.compress(bytes(body))),
            _png_chunk(b"IEND", b""),
        ])
    tmp = _temp_file(".png", base_dir=tmp_dir)
    try:
        tmp.write_bytes(png_bytes)
        _place(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _stitch_pngs_vertical(paths: list[Path], dest: Path, tmp_dir: Path | None = None) -> None:
    if not _stitch_pngs_pillow(paths, dest, tmp_dir=tmp_dir):
        _stitch_pngs_stdlib(paths, dest, tmp_dir=tmp_dir)


def _export_local(
    identity: Mapping[str, str],
    title: str,
    count: int,
    fmt: str,
    pages: list[int] | None,
    dpi: int,
    to: str | None,
) -> dict[str, Any]:
    stem = _stem(title)
    if fmt == "pdf":
        dest, redirect_note, workspace = _resolve_workspace_path(to, stem + ".pdf", is_dir=False)
        tmp_dir = _local_staging_dir(workspace)
        try:
            pdf_path, actual_count = _local_jsapi_export_pdf(identity, tmp_dir)
            total = actual_count or count
            need_slice = bool(pages) and not (total > 0 and pages == list(range(1, total + 1)))
            note = None
            deliver_src = pdf_path
            if need_slice:
                if not _is_inside(pdf_path, tmp_dir):
                    work_pdf = tmp_dir / "work.pdf"
                    shutil.copyfile(pdf_path.resolve(), work_pdf)
                    deliver_src = work_pdf
                note = _slice_pdf(deliver_src, pages or [], tmp_dir=tmp_dir)
            _deliver_file(deliver_src, dest, tmp_dir)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        message = redirect_note or ("已导出 PDF 至工作目录：%s" % dest if workspace else "已导出 PDF 至：%s" % dest)
        if redirect_note:
            print("[cowrite_pptx] 提示：" + redirect_note)
        out: dict[str, Any] = {
            "format": "pdf",
            "path": str(dest),
            "pages": pages or "all",
            "bytes": dest.stat().st_size,
            "message": message,
        }
        if note:
            out["warning"] = note
        return out

    if fmt == "long":
        if pages:
            first, last = min(pages), max(pages)
            if len(pages) != last - first + 1:
                raise PptxArgError("长图只支持连续页码范围")
            req_pages: list[int] | None = list(range(first, last + 1))
        else:
            req_pages = list(range(1, count + 1)) if count > 0 else None
        dest, redirect_note, workspace = _resolve_workspace_path(to, stem + "_long.png", is_dir=False)
        tmp_dir = _local_staging_dir(workspace)
        try:
            rendered, _, wanted = _local_jsapi_export_images(identity, tmp_dir, req_pages, dpi)
            ordered = [rendered[p] for p in wanted]
            if len(ordered) == 1:
                _deliver_file(ordered[0], dest, tmp_dir)
            else:
                _stitch_pngs_vertical(ordered, dest, tmp_dir=tmp_dir)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        message = redirect_note or ("已导出长图至工作目录：%s" % dest if workspace else "已导出长图至：%s" % dest)
        if redirect_note:
            print("[cowrite_pptx] 提示：" + redirect_note)
        return {
            "format": "long",
            "path": str(dest),
            "pages": pages or "all",
            "bytes": dest.stat().st_size,
            "message": message,
        }

    folder, redirect_note, workspace = _resolve_workspace_path(to, stem + "_slides", is_dir=True)
    tmp_dir = _local_staging_dir(workspace)
    try:
        rendered, _, wanted = _local_jsapi_export_images(identity, tmp_dir, pages, dpi)
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for p in wanted:
            target = folder / ("slide_%02d.png" % p)
            target.write_bytes(rendered[p].read_bytes())
            paths.append(str(target))
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    message = redirect_note or (
        "已导出 %d 张逐页图片至工作目录：%s" % (len(paths), folder)
        if workspace else "已导出 %d 张逐页图片至：%s" % (len(paths), folder)
    )
    if redirect_note:
        print("[cowrite_pptx] 提示：" + redirect_note)
    return {
        "format": "png",
        "dir": str(folder),
        "files": paths,
        "pages": wanted,
        "message": message,
    }


def _snapshot_local(
    identity: Mapping[str, str],
    items: list[Mapping[str, Any]],
    expect: int | None = None,
) -> list[dict[str, Any]]:
    wanted = sorted({
        it["at"] for it in items
        if isinstance(it.get("at"), int) and not isinstance(it.get("at"), bool) and it["at"] >= 1
    })
    if not wanted:
        return []
    folder, _, workspace = _resolve_workspace_path(None, ".pptx_snapshots", is_dir=True)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = "%s_%s" % (time.strftime("%H%M%S"), uuid.uuid4().hex[:6])
    tmp_dir = _local_staging_dir(workspace)
    try:
        rendered, actual_count, _ = _local_jsapi_export_images(identity, tmp_dir, wanted, 96)
        note = None
        if expect and actual_count and actual_count != expect:
            note = "导出得到 %d 页，文档实际 %d 页：图片可能来自修改前的版本，请稍后重试" % (actual_count, expect)
            print("[cowrite_pptx] 提醒：" + note)
        out = []
        for it in items:
            at, page, frame = it.get("at"), it.get("page"), it.get("frame")
            if not isinstance(at, int) or isinstance(at, bool) or at not in rendered:
                continue
            name = "%s_p%02d.png" % (stamp, page or at) if frame is None else "%s_p%02d_f%02d.png" % (stamp, page or at, frame)
            target = folder / name
            target.write_bytes(rendered[at].read_bytes())
            item = {"page": page or at, "frame": frame, "file": str(target)}
            if note:
                item["warning"] = note
            out.append(item)
        return out
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def export(identity: Mapping[str, str], title: str, count: int, fmt: str, pages: list[int] | None,
           dpi: int, to: str | None) -> dict[str, Any]:
    if is_local_params(identity):
        return _export_local(identity, title, count, fmt, pages, dpi, to)
    # png 逐页导出在 fresh_pages 里保存并核对页数；pdf、长图在这里先保存
    note = save_note(next(iter(identity.values()))) if fmt != "png" else None
    out = _export(identity, title, count, fmt, pages, dpi, to)
    if note:
        out["warning"] = note + ("；" + out["warning"] if out.get("warning") else "")
        print("[cowrite_pptx] 提醒：" + note)
    return out


def _export(identity: Mapping[str, str], title: str, count: int, fmt: str, pages: list[int] | None,
            dpi: int, to: str | None) -> dict[str, Any]:
    stem = _stem(title)
    if fmt == "pdf":
        dest = resolve_path(to, stem + ".pdf")
        contiguous = bool(pages) and len(pages) == max(pages) - min(pages) + 1
        params: dict[str, Any] = dict(identity)
        if contiguous:
            # 2.7.1 起 PDF 的 from_slide/to_slide 生效；不连续页码先导全稿再本地截取。
            params.update({"from_slide": min(pages), "to_slide": max(pages)})
        task_id = (invoke_cli(_EXPORT_PDF, params) or {}).get("task_id")
        if not task_id:
            raise PptxError("PDF 导出未返回任务号")
        deadline = time.time() + _PDF_POLL_TIMEOUT
        url = None
        while time.time() < deadline:
            status = invoke_cli(_EXPORT_PDF, {**identity, "task_id": task_id, "task_type": "normal_export"})
            inner = status.get("data") if isinstance(status.get("data"), dict) else status
            if status.get("status") == "finished" or inner.get("url"):
                url = inner.get("url")
                break
            time.sleep(_PDF_POLL_INTERVAL)
        if not url:
            raise PptxError("PDF 导出超时未完成")
        _download(url, dest)
        out: dict[str, Any] = {"format": "pdf", "path": str(dest), "pages": pages or "all"}
        if pages and not contiguous:
            note = _slice_pdf(dest, pages)
            if note:
                out["warning"] = note
        out["bytes"] = dest.stat().st_size
        return out
    if fmt == "long":
        dest = resolve_path(to, stem + "_long.png")
        first, last = (min(pages), max(pages)) if pages else (1, count or 9999)
        if pages and len(pages) != last - first + 1:
            raise PptxArgError("长图只支持连续页码范围")
        data = invoke_cli(_EXPORT_IMAGE, {
            **identity, "image_type": "PNG", "dpi": dpi, "water_mark": False,
            "combine_long_pic": True, "use_xva": True, "from_slide": first, "to_slide": last,
        })
        if not (data or {}).get("url"):
            raise PptxError("长图导出未返回下载地址")
        _download(data["url"], dest)
        return {"format": "long", "path": str(dest), "pages": pages or "all", "bytes": dest.stat().st_size}
    folder = resolve_path(to, stem + "_slides")
    files, stale = fresh_pages(identity, dpi, count or None)
    wanted = pages or list(range(1, len(files) + 1))
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for p in wanted:
        if 1 <= p <= len(files):
            target = folder / ("slide_%02d.png" % p)
            target.write_bytes(files[p - 1].read_bytes())
            paths.append(str(target))
    out = {"format": "png", "dir": str(folder), "files": paths, "pages": wanted}
    if stale:
        out["warning"] = stale
    return out


def fresh_pages(identity: Mapping[str, str], dpi: int, expect: int | None) -> tuple[list[Path], str | None]:
    """先保存再逐页导出；导出页数和文档页数对不上时（云端还没同步到最新版本），重新保存、稍等再导一次。"""

    doc_id = next(iter(identity.values()))
    note = save_note(doc_id)
    files = page_images(identity, dpi)
    if expect and len(files) != expect:
        time.sleep(_FRESH_RETRY_DELAY)
        note = save_note(doc_id) or note
        files = page_images(identity, dpi)
        if len(files) != expect:
            note = "导出得到 %d 页，文档实际 %d 页：图片可能来自修改前的版本，请稍后重试" % (len(files), expect)
    if note:
        print("[cowrite_pptx] 提醒：" + note)
    return files, note


def snapshot(identity: Mapping[str, str], items: list[Mapping[str, Any]], expect: int | None = None) -> list[dict[str, Any]]:
    """items 每项 {at: 导出页码, page: 原页码, frame: 帧号或 None}，返回带 file 的列表（图片可能过期时每项带 warning）。"""

    if is_local_params(identity):
        return _snapshot_local(identity, items, expect)
    files, note = fresh_pages(identity, 96, expect)
    folder = resolve_path(None, ".pptx_snapshots")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = "%s_%s" % (time.strftime("%H%M%S"), uuid.uuid4().hex[:6])
    out = []
    for it in items:
        at, page, frame = it.get("at"), it.get("page"), it.get("frame")
        if not isinstance(at, int) or not 1 <= at <= len(files):
            continue
        name = "%s_p%02d.png" % (stamp, page or at) if frame is None else "%s_p%02d_f%02d.png" % (stamp, page or at, frame)
        target = folder / name
        target.write_bytes(files[at - 1].read_bytes())
        item = {"page": page or at, "frame": frame, "file": str(target)}
        if note:
            item["warning"] = note
        out.append(item)
    return out


def save_text(content: Any, path: str) -> dict[str, Any]:
    if not path:
        raise PptxArgError("save_text 需要目标路径")
    dest = resolve_path(path, "output.txt")
    dest.parent.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=1)
    dest.write_text(text, encoding="utf-8")
    return {"path": str(dest), "bytes": dest.stat().st_size}
