"""One poller for foreground and assistant-driven jobs."""
import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from .artifacts import check_word, local_link, safe_word_url, save_word

from .http_client import TemporaryError
from .progress import Milestones
from .completion import (BALANCE_REASONS, batch_lines, completion_lines, delivery_fields,
                            is_partial, unfinished)
from .preview import restore_outline
from .safety import open_api, public


def poll_job(job_id, *, interval=5, timeout=3600, request_json_fn,
             format_progress_line_fn, log_fn, die_fn, error_hints,
             guide_insufficient_balance_fn, heartbeat=60, step=10, snapshot=None, once=False, recover_missing=False, paid=False):
    deadline = time.monotonic() + timeout
    milestones = Milestones(heartbeat, step)
    results_only = getattr(snapshot, "results_only", False) is True and not once
    reported_batches = set()
    reported_enterprise = False
    failures = 0
    while time.monotonic() < deadline:
        try:
            payload = request_json_fn("GET", f"/jobs/{job_id}",
                                      timeout=max(.01, min(30, deadline-time.monotonic())))
        except TemporaryError as exc:
            failures += 1
            delay = max(exc.delay, min(30, 2 ** failures))
            if failures >= 6 or time.monotonic() + delay >= deadline:
                break
            log_fn(f"暂时无法查询进度，{delay} 秒后查询原任务。")
            time.sleep(delay)
            continue
        failures = 0
        status = payload.get("status")
        previews = []
        counts = snapshot(payload, log_fn if results_only else previews.append) if snapshot else None
        progress = payload.get("progress") or {}
        announce = not results_only and milestones.due(status, progress, time.monotonic(), previews, log_fn)
        if status in ("failed", "canceled"):
            if status == "canceled":
                die_fn("任务已取消。")
            error = public(payload.get("error") or {})
            code = error.get("code", "")
            if is_partial(payload):
                for line in completion_lines(payload):
                    log_fn(line + "。")
                if paid:
                    log_fn("请核对原订单，确认后通过原订单恢复制作。")
                elif payload.get("continue_available") is True:
                    if recover_missing:
                        return payload
                    targets = "、".join(unfinished(payload)) or "未完成内容"
                    log_fn(f"暂无可下载的 Word。保留原任务，确认后可从原目录补齐{targets}。")
                if payload.get("stop_reason") in BALANCE_REASONS and code not in BALANCE_REASONS:
                    log_fn("因可用字数不足暂停制作。")
            if code in BALANCE_REASONS:
                log_fn("任务失败：可用字数不足，任务已停止。请保留原任务编号，核实是否已有导出文件。")
                guide_insufficient_balance_fn(dict(error, task_failed=True))
            die_fn(f"任务失败：{error.get('message') or code or '未返回原因'} {error_hints.get(code, '')}".strip())
        if status not in ("queued", "running", "succeeded"):
            die_fn("任务状态暂不可识别，请稍后查询原任务。")
        # The status request precedes the preview request. Never replay a stale
        # completed count or infer running/pending numbers from a newer snapshot.
        if counts and progress.get("stage") == "content":
            saved, total = counts
            completed = progress.get("completed_count")
            if (isinstance(saved, int) and isinstance(total, int) and isinstance(completed, int)
                    and total == progress.get("total_steps") and completed < saved <= total):
                progress = dict(progress, completed_count=saved, preview_ahead=True)
        if progress.get("stage") == "export":
            summary = progress.get("templates_summary") or {}
            count = progress.get("enterprise_filled")
            for kind, message in batch_lines(summary):
                if kind not in reported_batches:
                    log_fn(message)
                    reported_batches.add(kind)
            if not reported_enterprise and isinstance(count, int) and (count or not results_only):
                log_fn(f"企业资料已填入 {count} 项，请核对未填字段。" if count else "本次未自动填入新企业资料，请核对待填项。")
                reported_enterprise = True
        if announce:
            if status == "succeeded" and is_partial(payload):
                log_fn("本次任务结束，仍有内容未完成，正在核对半成品。")
            else:
                line = format_progress_line_fn(progress, status=status,
                                               service=payload.get("service"), phase=payload.get("phase"))
                log_fn(public(line.replace("。我会继续跟踪进度。", "。") if once else line))
        if (status == "succeeded" or once or
                (getattr(snapshot, "staged", False) is True and snapshot.has_delivery)):
            return payload
        time.sleep(max(0, min(deadline-time.monotonic(), max(1, interval))))
    die_fn(f"监听超时或暂时无法连接。任务 {job_id} 状态未确认，回复「继续」可恢复跟踪，请勿重复提交。")


def progress_stream(args, **kwargs):
    def emit(message):
        print(public(message), flush=True)

    def stop(message):
        emit(message)
        raise SystemExit(1)

    if not getattr(args, "once", False) and not getattr(args, "advance", False):
        emit("已开始监听任务进度。")
    payload = poll_job(args.job_id, interval=args.interval, timeout=args.timeout,
                       once=getattr(args, "once", False), heartbeat=args.heartbeat, step=args.step, log_fn=emit, die_fn=stop, **kwargs)
    if payload["status"] != "succeeded":
        if not getattr(args, "staged", False):
            emit(f"进度快照，原任务 {args.job_id} 尚未结束。")
        return payload
    if getattr(args, "advance", False):
        return payload
    if is_partial(payload):
        for line in completion_lines(payload):
            emit(line + "。")
    emit("请继续获取原任务结果并核对交付内容。")
    emit("[半成品待核对]" if is_partial(payload) else "[完成]")
    return payload


def cmd_job(args, *, request_json_fn):
    data = request_json_fn("GET", f"/jobs/{args.job_id}")
    print(json.dumps(public(data), ensure_ascii=False, indent=2))


def download_result(job_id, out_path, *, base_url_fn, headers_fn, handle_http_error_fn, die_fn):
    import http.client
    req = urllib.request.Request(base_url_fn() + f"/jobs/{job_id}/result", headers=headers_fn())
    temp = None
    try:
        with open_api(req, timeout=120) as resp:
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(os.path.abspath(out_path)),
                                             delete=False) as f:
                temp = f.name
                while chunk := resp.read(128 * 1024):
                    f.write(chunk)
                size = resp.headers.get("Content-Length")
                if size and int(size) != f.tell():
                    raise ValueError()
        check_word(temp)
        os.replace(temp, out_path)
    except urllib.error.HTTPError as exc:
        handle_http_error_fn(exc)
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        die_fn("Word 下载或完整性校验失败，原文件已保留，请重试下载。")
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def get_download_url(job_id, *, request_json_fn):
    return request_json_fn("GET", f"/jobs/{job_id}/download-url")


def describe_export(data, log_fn, *, paid=False):
    sections = data.get("review_sections") or []
    if sections:
        titles = "、".join(str(public(x))[:60] for x in sections[:8])
        log_fn(f"以下章节的量化要求仍需对照原文核实，请勿直接提交。共 {len(sections)} 节，包括{titles}。")
    for line in completion_lines(data):
        log_fn(line + "。")
    if is_partial(data):
        log_fn("已导出半成品标书，请核对未完成内容。")
        reason = data.get("stop_reason") or (data.get("error") or {}).get("code")
        if reason:
            label = {"chapter_failed": "部分内容生成失败", "partial_export_failed": "半成品导出失败",
                     "template_failed": "制式模板处理失败", "attachment_failed": "附件说明生成失败"}
            message = "可用字数不足" if reason in BALANCE_REASONS else label.get(str(reason), public(reason))
            log_fn(f"停止原因：{message}")
        if paid:
            log_fn("请在原订单中恢复制作，无需重新下单。")
        elif data.get("continue_available") is True and data.get("outline_id"):
            prefix = "补充可用字数后，" if reason in BALANCE_REASONS else ""
            targets = "、".join(unfinished(data)) or "未完成内容"
            log_fn(f"{prefix}回复「继续生成」可按原目录补齐{targets}并重新导出。")
        else:
            log_fn("当前未确认可续写，请保留原文件，核对项目状态。")
    else:
        log_fn("标书文件可下载，提交前请核对企业资料、报价和待填项。")
    if data.get("total_attachments") or data.get("pending_attachments"):
        log_fn("附件说明仅描述所需材料，实际证书、截图等仍需自行核对并提供。")


def print_download_link(job_id, *, request_json_fn, format_seconds_fn, format_bytes_fn, log_fn, paid=False):
    data = get_download_url(job_id, request_json_fn=request_json_fn)
    if not safe_word_url(data.get("download_url")):
        raise SystemExit("未取得安全下载链接，请改为直接下载到本地。")
    _show_link(data, format_seconds_fn, format_bytes_fn, log_fn)
    describe_export(data, log_fn, paid=paid)
    return data


def _show_link(data, format_seconds_fn, format_bytes_fn, log_fn, *, log_url=False):
    label = "半成品标书" if is_partial(data) else "标书"
    url = data["download_url"]
    if log_url:
        target = f"<{url}>" if "(" in url or ")" in url else url
        log_fn(f"[{label} Word 下载链接]({target})")
    else:
        # stdout is the raw URL for callers piping this command.
        log_fn(f"{label} Word 下载链接")
        print(url, flush=True)
    expires = format_seconds_fn(data.get("expires_in")) or "平台指定期限"
    size = format_bytes_fn(data["size_bytes"]) if data.get("size_bytes") is not None else ""
    filename = data.get("filename") or "标书.docx"
    log_fn(f"{filename}" + (f"，{size}" if size else "") + f"，链接 {expires} 内有效。")


def deliver_word(job, output, *, ledger, get_url, download, log, die, seconds, size,
                 paid=False, json_output=False):
    # Keep stdout compatible: URL by default, path for -o, one JSON object for pay.py.
    try:
        data = dict(get_url(job))
    except SystemExit as exc:
        # Only a transport failure may fall back to a confirmed, owned export.
        # Never suppress authorization, identity or project mismatches.
        saved = ledger.get(job)
        if not isinstance(exc.__cause__, TemporaryError) or saved.get("status") != "succeeded" or (
                saved.get("phase") not in ("generate", "continue_generate")):
            raise
        data = delivery_fields(saved)
        data.pop("continue_available", None)
    data["partial"] = is_partial(data)
    if safe_word_url(data.get("download_url")):
        if not json_output:
            _show_link(data, seconds, size, log, log_url=bool(output))
    else:
        data.pop("download_url", None)
        log("暂未取得可用的在线下载链接，可稍后从原任务重新获取。")
    describe_export(data, log, paid=paid)
    try:
        path = save_word(job, ledger, download, output, partial=data["partial"])
    except (OSError, ValueError, SystemExit) as exc:
        if json_output and data.get("download_url"):
            _show_link(data, seconds, size, log, log_url=True)
        if isinstance(exc, FileExistsError):
            die("目标文件已存在，请换一个保存文件名，原文件已保留。")
        if isinstance(exc, SystemExit):
            log("本地 Word 未保存，请从原任务重新下载，无需重新制作。")
            raise
        die("Word 本地下载或校验失败。请从原任务重新下载，无需重新制作。")
    attachment = local_link(path)
    log(("已保存半成品标书。" if data["partial"] else "已保存标书文件。") + attachment)
    if not json_output:
        if output or not data.get("download_url"):
            print(path, flush=True)
        else:
            log(f"保存位置 {path}")
    preview = restore_outline(ledger, job, path, log)
    return {**data, "output": str(path), "attachment": attachment, **preview}


def cmd_download_url(args, *, print_download_link_fn):
    return print_download_link_fn(args.job_id)


def cmd_cancel(args, *, request_json_fn):
    data = request_json_fn("POST", f"/jobs/{args.job_id}/cancel")
    print(json.dumps(public(data), ensure_ascii=False, indent=2))
