#!/usr/bin/env python3
"""Build and validate new PDFs from local HTML sources."""

from __future__ import annotations

import argparse
import hashlib
import importlib
from contextlib import contextmanager
import json
import os
import re
import shutil
import sys
import uuid
import time
from pathlib import Path
from typing import Any

from font_probe import candidate_specs, check_fonts
import pdf_quality as qc
from pdf_execution import TaskBudget, workspace, within
from pdf_workflow import synchronize as synchronize_workflow


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


MIN_FONT_PT = 8.0
BODY_FONT_TARGET_PT = 10.0
DEFAULT_DPI = 150
BUILDER_VERSION = "4.2.2"
PLACEHOLDER_PATTERNS = {
    "TODO": re.compile(r"\bTODO\b", re.IGNORECASE),
    "TBD": re.compile(r"\bTBD\b", re.IGNORECASE),
    "Lorem ipsum": re.compile(r"\blorem\s+ipsum\b", re.IGNORECASE),
    "placeholder": re.compile(r"\bplaceholder\b", re.IGNORECASE),
    "[insert ...]": re.compile(r"\[\s*insert\b", re.IGNORECASE),
    "XXX": re.compile(r"\bXXX\b", re.IGNORECASE),
}


class BuildError(RuntimeError):
    """Raised for a user-actionable build configuration error."""


class SourcePreflightError(BuildError):
    """Known source failure/unsupported layout, with evidence and no PDF export."""

    def __init__(self, source, quality):
        super().__init__("源页面预检未通过；未调用 PDF 导出，查看 quality.checks")
        self.source = source
        self.quality = quality


class EnvironmentError(BuildError):
    """Stable machine-readable runtime failure, with original diagnostics."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), **self.details}


def _dependency(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except Exception as exc:
        missing = isinstance(exc, ModuleNotFoundError)
        raise EnvironmentError(
            "PYTHON_DEPENDENCY_MISSING" if missing else "PYTHON_DEPENDENCY_UNAVAILABLE",
            f"Python 依赖 {name} {'缺失' if missing else '无法加载'}；请由宿主修复运行环境",
            module=name, reason=str(exc), exceptionType=type(exc).__name__,
        ) from exc


def _absolute(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()




def _json_path(path: Path) -> str:
    return str(path.resolve())


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _emit(payload: dict[str, Any]) -> None:
    if payload.get('command') == 'build':
        synchronize_workflow(payload)
        # Keep the terminal decision visible when a tool truncates long stdout.
        payload = {'agentAction': payload['agentAction'], **payload}
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _python_info():
    return {"status": "passed", "executable": sys.executable, "version": sys.version.split()[0],
            "launcher": os.environ.get("PDF_SKILL_PYTHON_LAUNCHER"),
            "libraryBin": os.environ.get("PDF_SKILL_PYTHON_LIBRARY_BIN"),
            "scope": "this launch only; reuse the Skill launcher, not bare python"}


def _parse_font_specs(values: list[str]) -> list[dict[str, str]]:
    specs: list[dict[str, str]] = []
    for raw in values:
        value = raw.strip()
        if not value:
            continue
        if ":" in value:
            family, weight = value.rsplit(":", 1)
        else:
            family, weight = value, "400"
        family = family.strip()
        weight = weight.strip() or "400"
        if not family:
            raise BuildError(f"无效字体参数: {raw!r}")
        if not re.fullmatch(r"(?:[1-9]00|normal|bold)", weight, re.IGNORECASE):
            raise BuildError(
                f"无效字体字重 {weight!r}；请使用 100-900、normal 或 bold"
            )
        specs.append({"family": family, "weight": weight})
    return specs


def _inspect_html_source(html_path: Path) -> tuple[list[str], list[str]]:
    text = html_path.read_text(encoding="utf-8").lstrip(chr(0xFEFF))
    failures: list[str] = []
    advisories: list[str] = []

    if not re.match(r"\s*<!doctype\s+html\b", text, re.IGNORECASE):
        failures.append("HTML 缺少 <!doctype html>")
    if not re.search(r"<html\b[^>]*\blang\s*=", text, re.IGNORECASE):
        failures.append("HTML 根元素缺少 lang 属性")
    if not re.search(
        r"<meta\b[^>]*(?:charset\s*=|http-equiv\s*=\s*['\"]?content-type)",
        text,
        re.IGNORECASE,
    ):
        failures.append("HTML 缺少字符集声明")
    title = re.search(r"<title\b[^>]*>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
    if not title or not re.sub(r"\s+", " ", title.group(1)).strip():
        failures.append("HTML 缺少描述性 <title>")
    if not re.search(r"@page\b", text, re.IGNORECASE):
        failures.append("Print CSS 缺少 @page 纸张规则")
    if "print-color-adjust" not in text:
        advisories.append("建议设置 print-color-adjust: exact 以保留打印背景色")

    return failures, advisories












def _select_backend(value: str = "iab") -> str:
    # "auto" remains an argument alias; it must never select another engine.
    if value not in ("auto", "iab"):
        raise EnvironmentError("BACKEND_UNSUPPORTED", "本版本仅使用灵犀 IAB，不支持独立浏览器后端")
    return "iab"


def _iab_bridge() -> Any:
    return _dependency("iab_backend")


@contextmanager
def _render_page(html_path, backend, browser_info, cleanup_warnings, timeout):
    """Acquire an ordinary IAB Guest; never discover or launch a browser."""
    _select_backend(backend)
    bridge = _iab_bridge()
    client = None
    browser_info.update(status="unverified", selected={"source": "in_app"})
    try:
        client = bridge.IabPdfClient(timeout)
        with client.page(html_path) as page:
            browser_info["status"] = "passed"
            yield page
    except bridge.IabPdfError as exc:
        details = dict(exc.details)
        if client is not None:
            details.update(timings=client.timings, operations=getattr(client, 'operations', []),
                           connectionRetries=getattr(client, 'connection_retries', 0),
                           recoveryEvents=getattr(client, 'recovery_events', []))
        raise EnvironmentError(exc.code, str(exc) or exc.code, **details) from exc
    finally:
        if client is not None:
            browser_info["timings"] = client.timings
            browser_info['recovery'] = {'connectionRetries':getattr(client,'connection_retries',0),
                                        'operations':getattr(client,'operations',[]),
                                        'events':getattr(client,'recovery_events',[])}
            cleanup_warnings.extend({
                'code': item.get('code', 'CLEANUP_FAILED'), 'resource': item.get('resource', 'iab-target'),
                'reason': item.get('reason', item.get('message', 'IAB target cleanup failed')),
            } for item in client.cleanup_warnings)


def _doctor_iab(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    specs = _parse_font_specs(args.font) if args.font else (candidate_specs() if args.check_fonts else [])
    result = {"ok": False, "command": "doctor", "skillVersion": BUILDER_VERSION, "backend": "iab",
              "python": _python_info(),
              "dependencies": {},
              "browser": {"status": "unverified", "selected": {"source": "in_app"}},
              "fonts": {"status": "not_requested", "checks": []}, "errors": []}
    if specs:
        result["fonts"] = {"status": "unknown", "checks": [
            {**spec, "status": "unknown", "available": False, "reason": "IAB_UNVERIFIED"} for spec in specs],
            "recommendation": None}
    try:
        for name in ("pypdfium2", "PIL.Image"):
            _dependency(name)
            result["dependencies"][name] = {"status": "passed"}
        bridge = _iab_bridge()
        try:
            client = bridge.IabPdfClient()
            result["browser"]["connection"] = client.check_connection()
            result["browser"]["export"] = {"method": "Page.printToPDF", "status": "unverified",
                "reason": "doctor does not export a PDF; frontend support requires integration testing"}
            result["browser"]["status"] = "passed"
            if specs:
                with client.page() as page:
                    result["fonts"] = check_fonts(page, specs)
                checks = result["fonts"]["checks"]
                if not result["fonts"].get("recommendation") or (args.font and any(not c["available"] for c in checks)):
                    raise EnvironmentError("FONT_PREFLIGHT_FAILED", "字体或字重未确认；使用已确认替代字体或报告阻塞")
            result["ok"] = True
        except bridge.IabPdfError as exc:
            raise EnvironmentError(exc.code, str(exc), **exc.details) from exc
    except EnvironmentError as exc:
        result["errors"].append(exc.as_dict())
    except Exception as exc:
        result["errors"].append({"code": "IAB_PROBE_FAILED", "message": str(exc)})
    if result["errors"]:
        result["errorCode"] = result["errors"][0]["code"]
    result["elapsedMs"] = round((time.perf_counter() - started) * 1000, 3)
    if args.output:
        _write_json(_absolute(args.output), result)
    return result


def _doctor(args: argparse.Namespace) -> dict[str, Any]:
    _select_backend(getattr(args, "backend", "iab"))
    return _doctor_iab(args)


def _audit_dom(
    page: Any,
    page_selector: str,
    fonts: list[dict[str, str]],
) -> dict[str, Any]:
    min_font_px = MIN_FONT_PT * 96.0 / 72.0
    body_target_px = BODY_FONT_TARGET_PT * 96.0 / 72.0
    script = r"""
({selector, fonts, minFontPx, bodyTargetPx}) => {
  const pages = Array.from(document.querySelectorAll(selector));
  const visible = (element) => {
    const style = getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    return style.display !== 'none' && style.visibility !== 'hidden' &&
      Number(style.opacity) !== 0 && rect.width > 0 && rect.height > 0;
  };

  const overflow = pages.flatMap((element, index) => {
    const overflowX = Math.max(0, element.scrollWidth - element.clientWidth);
    const overflowY = Math.max(0, element.scrollHeight - element.clientHeight);
    if (overflowX <= 1 && overflowY <= 1) return [];
    return [{
      index: index + 1,
      overflowX_px: Math.round(overflowX * 100) / 100,
      overflowY_px: Math.round(overflowY * 100) / 100,
    }];
  });

  const lowText = [];
  let textChars = 0;
  let belowTargetChars = 0;
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const text = (node.textContent || '').replace(/\s+/g, ' ').trim();
    if (!text || !node.parentElement || !visible(node.parentElement)) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    const rect = range.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const fontSize = Number.parseFloat(getComputedStyle(node.parentElement).fontSize);
    if (!Number.isFinite(fontSize)) continue;
    textChars += text.length;
    if (fontSize < bodyTargetPx) belowTargetChars += text.length;
    if (fontSize + 0.01 < minFontPx && lowText.length < 50) {
      lowText.push({
        text: text.slice(0, 80),
        fontSize_px: Math.round(fontSize * 100) / 100,
      });
    }
  }

  const images = Array.from(document.images).filter(visible).map((image, index) => {
    const rect = image.getBoundingClientRect();
    const source = (image.currentSrc || image.getAttribute('src') || '').slice(0, 180);
    const ratio = rect.width > 0 ? image.naturalWidth / rect.width : 0;
    return {
      index: index + 1,
      source,
      alt: image.getAttribute('alt') || '',
      naturalWidth: image.naturalWidth,
      naturalHeight: image.naturalHeight,
      renderedWidth_px: Math.round(rect.width * 100) / 100,
      renderedHeight_px: Math.round(rect.height * 100) / 100,
      resolutionRatio: Math.round(ratio * 100) / 100,
      loaded: image.complete && image.naturalWidth > 0 && image.naturalHeight > 0,
    };
  });

  const fontChecks = fonts.map(({family, weight}) => {
    const numericWeight = ({normal:'400', bold:'700'})[weight.toLowerCase()] || weight;
    const usedAsPrimary = Array.from(document.querySelectorAll('body *')).some(el => {
      if (!visible(el) || !Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim())) return false;
      const style = getComputedStyle(el);
      const primary = style.fontFamily.split(',')[0].trim().replace(/^['"]|['"]$/g, '');
      return primary.toLowerCase() === family.toLowerCase() && style.fontWeight === numericWeight;
    });
    return {
      family, weight, usedAsPrimary,
    };
  });

  return {
    authoredPages: pages.length,
    overflow,
    lowText,
    textChars,
    belowTargetRatio: textChars ? belowTargetChars / textChars : 0,
    images,
    fontChecks,
  };
}
"""
    return page.evaluate(
        script,
        {
            "selector": page_selector,
            "fonts": fonts,
            "minFontPx": min_font_px,
            "bodyTargetPx": body_target_px,
        },
    )


def _source_audit_summary(static_failures, static_advisories, audit, blocked_requests, page_selector):
    failures = list(static_failures)
    advisories = list(static_advisories)
    if audit["authoredPages"] == 0:
        failures.append(f"页面选择器 {page_selector!r} 未匹配任何逻辑页")
    if blocked_requests:
        failures.append(f"构建期间阻断了 {len(blocked_requests)} 个非本地资源请求")
    if audit["overflow"]:
        page_numbers = ", ".join(str(item["index"]) for item in audit["overflow"])
        failures.append(f"逻辑页存在 DOM 溢出: {page_numbers}")
    if audit["lowText"]:
        failures.append(
            f"发现 {len(audit['lowText'])} 处低于 {MIN_FONT_PT:g}pt 的可见文字"
        )

    missing_images = [item for item in audit["images"] if not item["loaded"]]
    low_resolution = [
        item
        for item in audit["images"]
        if item["loaded"] and item["resolutionRatio"] + 0.01 < 1.0
    ]
    advisory_resolution = [
        item
        for item in audit["images"]
        if item["loaded"] and 1.0 <= item["resolutionRatio"] < 2.0
    ]
    missing_fonts = [item for item in audit["fontChecks"] if not item["available"]]

    if missing_images:
        failures.append(f"发现 {len(missing_images)} 张未成功加载的可见图片")
    if low_resolution:
        failures.append(f"发现 {len(low_resolution)} 张低于实际显示宽度的图片")
    if missing_fonts:
        labels = ", ".join(
            f"{item['family']}:{item['weight']}" for item in missing_fonts
        )
        failures.append(f"关键字体不可用: {labels}")
    if advisory_resolution:
        advisories.append(
            f"有 {len(advisory_resolution)} 张图片不足 2 倍显示分辨率，打印可能不够锐利"
        )
    if audit["textChars"] and audit["belowTargetRatio"] > 0.5:
        advisories.append(
            f"多数正文低于 {BODY_FONT_TARGET_PT:g}pt 目标字号，请确认文档确需紧凑排版"
        )

    return failures, advisories


def _render_html_candidate(
    html_path: Path,
    candidate_pdf: Path,
    page_selector: str,
    font_specs: list[dict[str, str]],
    timeout_seconds: float,
    cleanup_warnings: list[dict[str, str]] | None = None,
    backend: str = "auto",
) -> dict[str, Any]:
    total_started=time.perf_counter()
    timings={}
    blocked_requests: list[dict[str, str]] = []
    static_failures, static_advisories = _inspect_html_source(html_path)

    browser_info: dict[str, Any] = {}
    cleanup_warnings = [] if cleanup_warnings is None else cleanup_warnings
    backend = _select_backend(backend)
    with _render_page(html_path, backend, browser_info, cleanup_warnings, timeout_seconds) as page:
        timings['setupMs']=round((time.perf_counter()-total_started)*1000,3)
        page.emulate_media(media="print")

        timeout_ms = int(timeout_seconds * 1000)
        load_started=time.perf_counter()
        page.goto(html_path.as_uri(), wait_until="load", timeout=timeout_ms)
        page.evaluate("document.fonts.ready")
        timings['loadMs']=round((time.perf_counter()-load_started)*1000,3)
        manifest = qc.capture(page, page_selector, html_path)
        timings['collectionMs']=manifest['collectionMs']
        audit_started=time.perf_counter()
        # Chinese primary families/weights are required even if flags were omitted.
        # Reuse V4's conservative probe; do not infer installation from CSS fallback.
        font_specs = list(font_specs)
        for manifest_page in manifest['pages']:
            for spec in manifest_page.get('fonts', []):
                if spec not in font_specs: font_specs.append(spec)
        audit = _audit_dom(page, page_selector, font_specs)
        font_report = check_fonts(page, font_specs) if font_specs else {"checks": [], "status": "not_requested"}
        manifest['fontPreflight'] = font_report
        audit["fontChecks"] = [
            {**item, "usedAsPrimary": usage["usedAsPrimary"]}
            for item, usage in zip(font_report["checks"], audit["fontChecks"])
        ]
        font_failures = [item for item in audit["fontChecks"]
                         if not item["available"] or not item["usedAsPrimary"]]
        if font_failures:
            raise EnvironmentError(
                "FONT_PREFLIGHT_FAILED", "PDF 生成前字体复核失败；查看 fonts 的字体、字重及 HTML 使用情况",
                fonts=font_report, fontUsage=audit["fontChecks"],
            )
        failures, advisories = _source_audit_summary(
            static_failures, static_advisories, audit, blocked_requests, page_selector)
        if failures:
            manifest['findings'].append(qc.finding('source.basic_audit', 'fail', actual=failures))
        manifest_path = candidate_pdf.parent / 'source-manifest.json'
        preflight_path = candidate_pdf.parent / 'source-preflight.json'
        source_quality = qc.preflight(manifest)
        timings['sourceAuditMs']=round((time.perf_counter()-audit_started)*1000,3)
        _write_json(preflight_path, source_quality)
        if source_quality['status'] != 'pass':
            # No pdfSha256: this is an unbound source snapshot, not full validation.
            _write_json(manifest_path, manifest)
            _write_json(candidate_pdf.parent / 'qc-report.json', source_quality)
            timings['exportMs'] = 0.0
            source = {
                'ok': False, 'html': _json_path(html_path), 'backend': backend, 'browser': browser_info,
                'cleanupWarnings': cleanup_warnings, 'pageSelector': page_selector,
                'authoredPages': audit['authoredPages'], 'blockedRequests': blocked_requests,
                'overflow': audit['overflow'], 'lowText': audit['lowText'], 'images': audit['images'],
                'fonts': audit['fontChecks'], 'fontPreflight': font_report,
                'sourceManifest': str(manifest_path), 'sourcePreflight': str(preflight_path),
                'collectionMs': manifest['collectionMs'], 'timings': timings, 'exported': False,
                'failures': failures or ['源页面规则未通过；查看 quality.checks'], 'advisories': advisories,
            }
            raise SourcePreflightError(source, source_quality)
        candidate_pdf.parent.mkdir(parents=True, exist_ok=True)
        export_started=time.perf_counter()
        page.pdf(
            path=str(candidate_pdf),
            print_background=True,
            prefer_css_page_size=True,
        )
        timings['exportMs']=round((time.perf_counter()-export_started)*1000,3)
        stability_started=time.perf_counter()
        qc.stable(page, page_selector, manifest)
        if qc.digest(html_path) != manifest['htmlSha256']:
            manifest['findings'].append(qc.finding('source.file_changed','unknown',
                expected='unchanged HTML source across export',actual='file changed'))
        timings['stabilityMs']=round((time.perf_counter()-stability_started)*1000,3)
        manifest_path = candidate_pdf.parent / "source-manifest.json"
        qc.save_manifest(manifest, manifest_path, candidate_pdf)


    return {
        "ok": not failures,
        "html": _json_path(html_path),
        "browser": browser_info,
        "backend": backend,
        "cleanupWarnings": cleanup_warnings,
        "pageSelector": page_selector,
        "authoredPages": audit["authoredPages"],
        "blockedRequests": blocked_requests,
        "overflow": audit["overflow"],
        "lowText": audit["lowText"],
        "images": audit["images"],
        "fonts": audit["fontChecks"],
        "fontPreflight": font_report,
        "sourceManifest": str(manifest_path),
        "sourcePreflight": str(preflight_path), "exported": True,
        "collectionMs": manifest["collectionMs"],
        "timings": {**timings,'totalMs':round((time.perf_counter()-total_started)*1000,3)},
        "failures": failures,
        "advisories": advisories,
    }


def _find_placeholders(text: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for label, pattern in PLACEHOLDER_PATTERNS.items():
        matches = list(pattern.finditer(text))
        if matches:
            findings.append({"pattern": label, "count": len(matches)})
    return findings


def _release_resource(action: Any, resource: str, warnings: list[dict[str, str]]) -> None:
    """Release handles once; a release error must not hide the primary result."""
    try:
        action()
    except Exception as exc:
        warnings.append({
            "code": "CLEANUP_FAILED", "stage": "cleanup", "resource": resource,
            "reason": str(exc), "exceptionType": type(exc).__name__,
            "suggestedAction": "保留工作目录并报告资源释放异常；不要因此重新渲染 PDF",
        })


def _close_pdfium_object(value: Any, warnings: list[dict[str, str]]) -> None:
    close = getattr(value, "close", None)
    if callable(close):
        _release_resource(close, type(value).__name__, warnings)


def _validate_pdf(
    pdf_path: Path,
    output_dir: Path,
    dpi: int,
    expected_pages: int | None,
    allow_empty_text: bool,
    cleanup_warnings: list[dict[str, str]] | None = None,
    source_manifest: Path | None = None,
    render_pages: str = "issues",
) -> dict[str, Any]:
    pdfium = _dependency("pypdfium2")
    _dependency("PIL.Image")

    if dpi < 72 or dpi > 600:
        raise BuildError("--dpi 必须在 72 到 600 之间")

    output_dir.mkdir(parents=True, exist_ok=True)
    cleanup_warnings = [] if cleanup_warnings is None else cleanup_warnings
    failures: list[str] = []
    advisories: list[str] = []
    pages: list[dict[str, Any]] = []
    pngs: list[str] = []
    extracted_pages: list[str] = []
    inspections = []
    manifest = None
    manifest_error = None
    if source_manifest is not None:
        try:
            manifest = qc.load_manifest(source_manifest)
        except Exception as exc:
            manifest_error = str(exc)
    if render_pages not in ("issues", "all"):
        raise BuildError("--render-pages 必须是 issues 或 all")
    render_ms = 0.0

    try:
        document = pdfium.PdfDocument(str(pdf_path))
    except Exception as exc:
        raise BuildError(f"PDF 无法重新打开: {exc}") from exc

    try:
        page_count = len(document)
        if page_count == 0:
            failures.append("PDF 没有页面")
        if expected_pages is not None and page_count != expected_pages:
            failures.append(
                f"PDF 页数 {page_count} 与 HTML 逻辑页数 {expected_pages} 不一致"
            )

        for index in range(page_count):
            page = document[index]
            try:
                width_pt, height_pt = page.get_size()
                if width_pt <= 0 or height_pt <= 0:
                    failures.append(f"第 {index + 1} 页尺寸无效")

                text_page = page.get_textpage()
                try:
                    text = text_page.get_text_range() or ""
                    render_started = time.perf_counter()
                    # QC always uses the same 72-DPI raster. Artifact options
                    # must not change a document's acceptance decision.
                    bitmap = page.render(scale=1)
                    try:
                        image = bitmap.to_pil()
                        try:
                            inspection=qc.inspect_page(page, text_page, image)
                            if manifest is not None and index<len(manifest['pages']):
                                inspection['imageChecks']=qc.inspect_images(manifest['pages'][index],image,width_pt)
                            inspections.append(inspection)
                            if render_pages == "all":
                                png_path = output_dir / f"page-{index + 1:03d}.png"
                                if dpi == 72:
                                    image.save(png_path, format="PNG")
                                else:
                                    artifact_bitmap=page.render(scale=dpi/72)
                                    try:
                                        artifact_image=artifact_bitmap.to_pil()
                                        try: artifact_image.save(png_path,format="PNG")
                                        finally: _release_resource(artifact_image.close,"artifact-image",cleanup_warnings)
                                    finally: _close_pdfium_object(artifact_bitmap,cleanup_warnings)
                                pngs.append(_json_path(png_path))
                        finally:
                            _release_resource(image.close, "validation-image", cleanup_warnings)
                    finally:
                        _close_pdfium_object(bitmap, cleanup_warnings)
                    render_ms += (time.perf_counter()-render_started)*1000
                finally:
                    _close_pdfium_object(text_page, cleanup_warnings)
                extracted_pages.append(text)
                pages.append(
                    {
                        "index": index + 1,
                        "width_pt": round(float(width_pt), 2),
                        "height_pt": round(float(height_pt), 2),
                        "textChars": len(text.strip()),
                        "png": _json_path(png_path) if render_pages == "all" else None,
                    }
                )
            except Exception as exc:
                failures.append(f"第 {index + 1} 页验证或渲染失败: {exc}")
            finally:
                _close_pdfium_object(page, cleanup_warnings)
    finally:
        _close_pdfium_object(document, cleanup_warnings)

    extracted_text = "\n\n\f\n\n".join(extracted_pages)
    extracted_path = output_dir / "extracted.txt"
    extracted_path.write_text(extracted_text, encoding="utf-8")
    placeholders = _find_placeholders(extracted_text)
    if placeholders:
        labels = ", ".join(item["pattern"] for item in placeholders)
        failures.append(f"提取文本中存在占位符: {labels}")
    if not extracted_text.strip() and not allow_empty_text:
        failures.append("PDF 未提取到可选择文本；纯图片文档需显式使用 --allow-empty-text")

    if any(page["textChars"] == 0 for page in pages) and extracted_text.strip():
        empty_pages = [str(page["index"]) for page in pages if page["textChars"] == 0]
        advisories.append(
            "以下页面未提取到文本，请确认是否为预期的纯图片页: " + ", ".join(empty_pages)
        )

    check_started = time.perf_counter()
    if manifest_error:
        quality = qc.summarize([qc.finding("source.manifest", "unknown", actual=manifest_error)])
    else:
        quality = qc.verify(pdf_path, manifest, inspections)
    if failures:
        quality = qc.summarize([*quality["checks"], qc.finding("pdf.basic_validation", "fail", actual=failures)], scope=quality["scope"])
    check_ms = (time.perf_counter()-check_started)*1000
    if source_manifest is not None and not quality["accepted"]:
        failures.append(f"脚本质量验收未通过: {quality['status']}；查看 quality.checks")
    if render_pages == "issues":
        # PDF-only structural validation is intentionally partial, not a full-QC error.
        issue_numbers = qc.issue_pages(quality, page_count) if source_manifest is not None or failures else set()
        if issue_numbers:
            evidence_doc = pdfium.PdfDocument(str(pdf_path))
            try:
                for number in sorted(issue_numbers):
                    evidence_page = evidence_doc[number-1]
                    try:
                        evidence_bitmap = evidence_page.render(scale=dpi/72)
                        try:
                            evidence_image = evidence_bitmap.to_pil()
                            try:
                                png_path = output_dir / f"page-{number:03d}.png"
                                evidence_image.save(png_path, format="PNG")
                                pngs.append(_json_path(png_path))
                                for page_report in pages:
                                    if page_report["index"] == number: page_report["png"] = _json_path(png_path)
                            finally: _release_resource(evidence_image.close, "issue-image", cleanup_warnings)
                        finally: _close_pdfium_object(evidence_bitmap, cleanup_warnings)
                    finally: _close_pdfium_object(evidence_page, cleanup_warnings)
            finally: _close_pdfium_object(evidence_doc, cleanup_warnings)
    quality_path = output_dir / "qc-report.json"
    _write_json(quality_path, quality)
    _write_json(output_dir / "pdf-inspection.json", {"pages": inspections, "pdfSha256": _file_digest(pdf_path)})

    return {
        "ok": not failures,
        "pdf": _json_path(pdf_path),
        "pageCount": page_count,
        "expectedPages": expected_pages,
        "dpi": dpi,
        "pages": pages,
        "pngs": pngs,
        "extractedText": _json_path(extracted_path),
        "placeholders": placeholders,
        "failures": failures,
        "advisories": advisories,
        "cleanupWarnings": cleanup_warnings,
        "quality": quality,
        "qualityReport": str(quality_path),
        "renderPages": render_pages,
        "timings": {"renderAndInspectMs": round(render_ms,3), "qualityCompareMs": round(check_ms,3)},
    }


def _new_run_directory(root: Path, prefix: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    directory = root / f"{prefix}-{uuid.uuid4().hex}"
    directory.mkdir(exist_ok=False)
    return directory


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _phase_failure(
    report: dict[str, Any], code: str, stage: str,
    reason: Exception | str, suggested_action: str,
) -> None:
    message = str(reason) or type(reason).__name__
    report.update({
        "ok": False, "stage": stage, "state": "failed",
        "error": message,
        "errorType": type(reason).__name__ if isinstance(reason, Exception) else "BuildError",
        "errorCode": reason.code if isinstance(reason, EnvironmentError) else code,
        "phaseErrorCode": code, "suggestedAction": suggested_action,
    })
    if isinstance(reason, EnvironmentError):
        report["details"] = reason.details
    report["failures"].append(message)
    report["errors"].append({
        "code": code, "stage": stage, "reason": message,
        "exceptionType": report["errorType"], "suggestedAction": suggested_action,
        "details": report.get('details', {}),
    })


def _finish_report(report: dict[str, Any]) -> dict[str, Any]:
    synchronize_workflow(report)
    warnings = [
        *report.get("source", {}).get("cleanupWarnings", []),
        *report.get("validation", {}).get("cleanupWarnings", []),
    ]
    report["cleanup"] = {
        "status": "warning" if warnings else "retained",
        "filesystemPolicy": "retain-run-directory", "deleteAttempts": 0,
        "warnings": warnings,
    }
    report["warnings"] = list(warnings)
    report["advisories"].extend(
        f"{item['code']}: {item['resource']}: {item['reason']}" for item in warnings
    )
    try:
        _write_json(Path(report["reportPath"]), report)
    except Exception as exc:
        # stdout remains authoritative if only the final metadata write fails.
        # A verified delivery is not invalidated by inability to save its report.
        warning = {
            "code": "REPORT_WRITE_FAILED", "stage": "report", "reason": str(exc),
            "exceptionType": type(exc).__name__,
            "suggestedAction": "保存 stdout JSON 和已保留的验证记录；不要因此重新渲染",
        }
        report["warnings"].append(warning)
        report["advisories"].append(f"REPORT_WRITE_FAILED: {exc}")
    return report


def _publish_candidate(
    candidate: Path, target: Path, verified_digest: str, publication: dict[str, Any],
) -> None:
    """Create a new target exclusively. Never replace, rename or delete files."""
    if _file_digest(candidate) != verified_digest:
        raise BuildError("候选 PDF 在验证后发生变化，禁止发布")
    target.parent.mkdir(parents=True, exist_ok=True)
    # 'xb' also protects against a target appearing after the earlier preflight.
    with target.open("xb") as destination:
        publication["targetCreated"] = True
        with candidate.open("rb") as source:
            shutil.copyfileobj(source, destination)
    published_digest = _file_digest(target)
    publication["sha256"] = published_digest
    if not target.is_file() or published_digest != verified_digest:
        raise BuildError("正式 PDF 与已验证候选文件的 SHA-256 不一致，禁止交付")
    publication["verified"] = True


def _build(args: argparse.Namespace) -> dict[str, Any]:
    try:
        root = workspace()
    except ValueError as exc:
        raise EnvironmentError('WORKSPACE_INVALID', str(exc)) from exc
    if root is None:
        # Compatibility for offline/standalone tools; Main still authorizes navigation.
        return _build_once(args)
    html = _absolute(args.html)
    validate = _absolute(args.validate_dir) if args.validate_dir else (
        html.parent / 'validate' if within(html, root) else root / '.src/validate')
    for path in (Path(args.pdf), validate):
        if not within(path, root):
            raise EnvironmentError('WORKSPACE_PATH_INVALID',
                'PDF and validation output must be inside host WORKSPACE_DIR; do not change permissions',
                workspace=str(root), path=str(path))
    try:
        with TaskBudget(root, html) as budget:
            if not within(html, root):
                work = _new_run_directory(validate, 'build')
                report = {'command':'build','ok':False,'published':False,'rendered':False,
                          'validated':False,'state':'failed','skillVersion':BUILDER_VERSION,
                          'buildId':work.name,'workDir':str(work),'validationDir':str(work),
                          'candidatePdf':str(work/'candidate.pdf'),
                          'backend':'iab','source':{'backend':'iab','exported':False},
                          'publication':{'targetCreated':False,'verified':False},
                          'stage':'source_preflight','errorCode':'SOURCE_PATH_OUTSIDE_WORKSPACE',
                          'error':'HTML must be in the authorized workspace',
                          'reportPath':str(work/'report.json'), 'pdf':str(args.pdf),
                          'quality':qc.summarize([qc.finding('source.path','fail',
                              expected=str(root), actual=str(html))], scope='source-only'),
                          'errors':[{'code':'SOURCE_PATH_OUTSIDE_WORKSPACE','stage':'source_preflight',
                                     'reason':'HTML must be in the authorized workspace'}],
                          'advisories':[], 'failures':['Source outside host workspace']}
                synchronize_workflow(report)
            else:
                report = _build_once(args)
            try:
                budget.finish(report)
            except OSError as exc:
                if report['agentAction']['action'] != 'deliver':
                    raise
                report.setdefault('warnings', []).append({'code':'RECOVERY_STATE_WRITE_FAILED', 'reason':str(exc)})
            # If there is no allowance for the next repair, make that explicit now.
            if budget.state['sourceRepairs'] >= 3 and report['agentAction']['action'] == 'repair_source':
                report['recoveryExhausted'] = True
                synchronize_workflow(report)
                budget.finish(report)
    except (ValueError, FileExistsError) as exc:
        raise EnvironmentError('PDF_RECOVERY_BLOCKED', str(exc), retryAllowed=False) from exc
    # Context exit can append lock-release diagnostics; persist the final object.
    try:
        _write_json(Path(report['reportPath']), report)
    except OSError as exc:
        report.setdefault('warnings', []).append({'code':'REPORT_WRITE_FAILED', 'reason':str(exc)})
    return report


def _build_once(args: argparse.Namespace) -> dict[str, Any]:
    html_path = _absolute(args.html)
    # Preserve the final path component so existing/dangling symlinks are also
    # rejected as existing targets, rather than resolving through them to write.
    pdf_path = Path(args.pdf).expanduser().absolute()
    if not html_path.is_file():
        raise BuildError(f"HTML 文件不存在: {html_path}")
    if pdf_path.suffix.lower() != ".pdf":
        raise BuildError("--pdf 输出路径必须以 .pdf 结尾")
    if args.timeout <= 0:
        raise BuildError("--timeout 必须大于 0")
    backend = _select_backend(getattr(args, "backend", "iab"))
    # Fail before rendering when PDF verification cannot run.
    _dependency("pypdfium2")
    _dependency("PIL.Image")

    validate_root = (
        _absolute(args.validate_dir)
        if args.validate_dir
        else html_path.parent / "validate"
    )
    font_specs = _parse_font_specs(args.font)
    work_dir = _new_run_directory(validate_root, "build")
    candidate_pdf = work_dir / "candidate.pdf"
    report: dict[str, Any] = {
        "ok": False, "command": "build", "skillVersion": BUILDER_VERSION,
        "buildId": work_dir.name, "state": "initialized", "stage": "initialize",
        "pdf": _json_path(pdf_path), "published": False, "rendered": False, "validated": False,
        "candidatePdf": _json_path(candidate_pdf), "workDir": _json_path(work_dir),
        "validationDir": _json_path(work_dir), "reportPath": _json_path(work_dir / "report.json"),
        "backend": backend, "source": {"backend": backend}, "validation": {}, "failures": [], "advisories": [], "errors": [],
        "publication": {"targetCreated": False, "verified": False},
        "quality": qc.summarize([qc.finding("build.complete", "unknown", actual="not yet validated")]),
    }
    if os.path.lexists(pdf_path):
        _phase_failure(report, "PUBLISH_FAILED", "publish", "目标 PDF 已存在；未授权覆盖，未启动渲染",
                       "停止并报告，选择新的输出文件名；不得删除、覆盖或反复重建")
        return _finish_report(report)

    source_started = time.perf_counter()
    try:
        report["source"] = _render_html_candidate(
            html_path=html_path,
            candidate_pdf=candidate_pdf,
            page_selector=args.page_selector,
            font_specs=font_specs,
            timeout_seconds=args.timeout,
            cleanup_warnings=report["source"].setdefault("cleanupWarnings", []),
            backend=getattr(args, "backend", "auto"),
        )
        report.update({"rendered": True, "state": "rendered", "stage": "validation"})
    except SourcePreflightError as exc:
        report['source'] = exc.source
        report['source']['timings']['totalMs'] = round((time.perf_counter()-source_started)*1000,3)
        report['quality'] = exc.quality
        report['failures'] = list(exc.source['failures'])
        report['advisories'] = list(exc.source['advisories'])
        _phase_failure(report, 'SOURCE_PREFLIGHT_FAILED', 'source_preflight', exc,
                       '按统一 agentAction 处理；没有候选 PDF，不得尝试看图补判')
        return _finish_report(report)
    except Exception as exc:
        _phase_failure(report, "RENDER_FAILED", "render", exc,
                       "检查具体渲染或环境原因；只有源内容修复或环境改变后才重建，权限错误不重试")
        return _finish_report(report)

    try:
        validation_started = time.perf_counter()
        candidate_digest = _file_digest(candidate_pdf)
        pdf_report = _validate_pdf(
            pdf_path=candidate_pdf,
            output_dir=work_dir,
            dpi=args.dpi,
            expected_pages=report["source"]["authoredPages"] or None,
            allow_empty_text=args.allow_empty_text,
            cleanup_warnings=report["validation"].setdefault("cleanupWarnings", []),
            source_manifest=Path(report["source"].get("sourceManifest", work_dir / "source-manifest.json")),
            render_pages=getattr(args, "render_pages", "issues"),
        )
        pdf_report["elapsedMs"] = round((time.perf_counter() - validation_started) * 1000, 3)
        report["validation"] = pdf_report
        report["quality"] = pdf_report.get("quality", qc.summarize([qc.finding("quality.report", "unknown", actual="missing validation quality report")]))
        report["failures"] = [
            *report["source"]["failures"],
            *pdf_report["failures"],
        ]
        report["advisories"] = [
            *report["source"]["advisories"],
            *pdf_report["advisories"],
        ]
        if report["failures"] or not report["source"]["ok"] or not pdf_report["ok"] or not report["quality"]["accepted"]:
            _phase_failure(report, "VALIDATION_FAILED", "validation", "源审计或 PDF 质量门禁未通过",
                           "根据 source/validation.failures 修改 HTML 或源数据后重建；不得发布该候选")
            return _finish_report(report)
        if _file_digest(candidate_pdf) != candidate_digest:
            raise BuildError("候选 PDF 在验证过程中发生变化，验证无效")
        report.update({"validated": True, "state": "validated", "candidateSha256": candidate_digest})
        # Persist successful validation before attempting publication. This record
        # and the unchanged candidate survive a publication or final report error.
        _write_json(work_dir / "validated.json", report)
    except Exception as exc:
        _phase_failure(report, "VALIDATION_FAILED", "validation", exc,
                       "保留候选和本轮报告；权限/读写错误应停止报告，只有内容质量错误才修改 HTML 重建")
        return _finish_report(report)

    try:
        _publish_candidate(candidate_pdf, pdf_path, candidate_digest, report["publication"])
        report.update({"ok": True, "published": True, "state": "published", "stage": "complete"})
        report["validation"]["pdf"] = _json_path(pdf_path)
    except Exception as exc:
        _phase_failure(report, "PUBLISH_FAILED", "publish", exc,
                       "停止并报告发布原因；保留候选、validated.json 和报告，不重渲染，不改用其他命令绕过策略；"
                       "若目标已创建但未核验成功，视为未发布文件，不交付也不自动删除")
    return _finish_report(report)


def _validate(args: argparse.Namespace) -> dict[str, Any]:
    pdf_path = _absolute(args.pdf)
    output_root = _absolute(args.output)
    if not pdf_path.is_file():
        raise BuildError(f"PDF 文件不存在: {pdf_path}")
    output_dir = _new_run_directory(output_root, "validate")
    result = {
        "ok": False, "command": "validate", "skillVersion": BUILDER_VERSION,
        "stage": "validation", "state": "initialized", "pdf": _json_path(pdf_path),
        "validationDir": _json_path(output_dir), "workDir": _json_path(output_dir),
        "reportPath": _json_path(output_dir / "report.json"),
        "source": {}, "validation": {}, "failures": [], "advisories": [], "errors": [],
    }
    try:
        report = _validate_pdf(
            pdf_path=pdf_path, output_dir=output_dir, dpi=args.dpi,
            expected_pages=args.expected_pages, allow_empty_text=args.allow_empty_text,
            cleanup_warnings=result["validation"].setdefault("cleanupWarnings", []),
            source_manifest=_absolute(args.source_manifest) if getattr(args, "source_manifest", None) else None,
            render_pages=getattr(args, "render_pages", "issues"),
        )
        result.update(report)
        result["validation"] = report
        if report["ok"]:
            result.update({"state": "validated", "stage": "complete"})
        else:
            _phase_failure(result, "VALIDATION_FAILED", "validation", "PDF 质量门禁未通过",
                           "检查本轮验证报告；内容质量错误才需要修改源 HTML，不发布失败候选")
    except Exception as exc:
        _phase_failure(result, "VALIDATION_FAILED", "validation", exc,
                       "检查 PDF 和宿主读写权限；不清理历史页图，不盲目重建 PDF")
    return _finish_report(result)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf_builder.py",
        description="从本地 HTML 构建并验证新的 PDF",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor = subparsers.add_parser("doctor", help="检查 Python、PDFium/Pillow 和宿主 IAB 连接；按需检查字体")
    doctor.add_argument("--output", default="", help="可选的 JSON 预检报告路径")
    doctor.add_argument("--check-fonts", action="store_true", help="按需检测平台候选中文字体 400/700，并推荐可用字体")
    doctor.add_argument("--font", action="append", default=[], help="精确预检必需字体 Family:weight，可重复；覆盖默认候选")

    build = subparsers.add_parser("build", help="审计 HTML、生成 PDF 并渲染验证页")
    build.add_argument("--html", required=True, help="HTML 真源路径")
    build.add_argument("--pdf", required=True, help="最终 PDF 路径")
    build.add_argument(
        "--validate-dir",
        default="",
        help="验证目录；默认是 HTML 同目录下的 validate/",
    )
    build.add_argument("--page-selector", default=".page", help="逻辑页 CSS 选择器")
    build.add_argument(
        "--font",
        action="append",
        default=[],
        help="关键字体，格式 Family:weight，可重复",
    )
    build.add_argument("--dpi", type=int, default=DEFAULT_DPI, help="验证 PNG DPI")
    build.add_argument("--timeout", type=float, default=30.0, help="页面加载超时秒数")
    build.add_argument(
        "--allow-empty-text",
        action="store_true",
        help="允许输出不含可选择文本的纯图片 PDF",
    )

    for command in (doctor, build):
        command.add_argument("--backend", choices=("auto", "iab"), default="iab",
                             help="仅支持 IAB；auto 是 iab 的兼容别名，缺少宿主上下文时失败")

    validate = subparsers.add_parser("validate", help="复验 PDF 并渲染所有页面")
    validate.add_argument("pdf", help="待验证 PDF")
    validate.add_argument("--output", required=True, help="验证输出目录")
    validate.add_argument("--dpi", type=int, default=DEFAULT_DPI, help="验证 PNG DPI")
    validate.add_argument("--expected-pages", type=int, default=None, help="预期页数")
    validate.add_argument("--source-manifest", default="", help="与 PDF 哈希匹配的源清单，用于完整离线复验")
    for command in (build, validate):
        command.add_argument("--render-pages", choices=("issues", "all"), default="issues",
                             help="所有页本地检查，默认只保存异常页 PNG；all 保存全量页图")
    validate.add_argument(
        "--allow-empty-text",
        action="store_true",
        help="允许 PDF 不含可选择文本",
    )

    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()
    try:
        if args.command == "build":
            report = _build(args)
        elif args.command == "doctor":
            report = _doctor(args)
        else:
            report = _validate(args)
    except BuildError as exc:
        report = {
            "ok": False,
            "command": args.command,
            "error": str(exc),
            "errorType": type(exc).__name__,
        }
        if isinstance(exc, EnvironmentError):
            report.update({"errorCode": exc.code, "details": exc.details})
    except Exception as exc:
        report = {
            "ok": False,
            "command": args.command,
            "error": f"未预期错误: {exc}",
            "errorType": type(exc).__name__,
        }
    _emit(report)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
