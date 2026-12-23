"""百炼标书客户端。凭证、任务和成果以当前安装及当前账号为准。"""


import hashlib
import json
import re
import os
import sys
import argparse
from pathlib import Path
import time

from zcm_lib.safety import checked_base, public
from zcm_lib.artifacts import available, local_link
from zcm_lib.history import History, signature
from zcm_lib.roles import confirm_inputs, verify_upload
from zcm_lib.review import prepare as prepare_review, save_plan, forget_plan, resume_upload
from zcm_lib.http_client import TemporaryError
from zcm_lib.preview import Preview, preview_filename
from zcm_lib.jobs import deliver_word, is_partial

from zcm_lib.parser import build_parser as build_cli_parser
from zcm_lib.http_client import (
    handle_http_error as _handle_http_error_impl,
    request_json as _request_json_impl,
)
from zcm_lib.jobs import (
    cmd_cancel as _cmd_cancel_impl,
    cmd_download_url as _cmd_download_url_impl,
    cmd_job as _cmd_job_impl,
    download_result as _download_result_impl,
    get_download_url as _get_download_url_impl,
    poll_job as _poll_job_impl,
    print_download_link as _print_download_link_impl,
    progress_stream as _progress_stream_impl,
)
from zcm_lib.reporting import (
    cmd_report as _cmd_report_impl,
    maybe_report as _maybe_report_impl,
    platform_reminder as _platform_reminder_impl,
    zh_risk,
)
from zcm_lib.completion import completion_lines, delivery_fields, with_status_counts
from zcm_lib.progress import (
    format_bytes as _format_bytes,
    format_progress_line,
    format_seconds as _format_seconds,
)
from zcm_lib.files import (
    MAX_BID_MB,
    MAX_TENDER_MB,
    check_size as _check_size,
    download_to_local,
    encode_multipart,
    is_url,
)
from zcm_lib.billing import (
    generation_max_pages as _generation_max_pages,
    generation_pages as _generation_pages,
    shortage_detail as _shortage_detail,
)
from zcm_lib.storage import (
    creds_path,
    load_creds_file,
    output_dir,
    recall_tender,
    remember_tender,
    save_creds_file,
)
from zcm_lib.versioning import configured_key, maybe_check_update

DEFAULT_BASE = "https://biaoshu.zhiliaobiaoxun.com/api/open/v1"

# skill 版本（单一事实来源）。适配的后端 API 版本与契约快照见 references/api.md 顶部。
SKILL_VERSION = "4.0.0"
API_TARGET = "/api/open/v1"
CONTRACT_SNAPSHOT = "2026-12-14"

# SkillHub 基板渠道码留空；免费试用、注册和版本检查请求使用同一渠道。
# 非空时：免费试用/注册请求体带 channel（后端落库标记来源），官网链接追加 ?ch=。
CHANNEL = "s666"
SIGNUP_URL = "https://biaoshu.zhiliaobiaoxun.com/skill-access" + (f"?ch={CHANNEL}" if CHANNEL else "")

# 文档第 6 节错误码 → 友好提示
ERROR_HINTS = {
    "missing_credentials": f"请从平台接入配置当前技能。{SIGNUP_URL}",
    "invalid_credentials": f"凭证无效。请在平台接入重新配置并验证当前账号。{SIGNUP_URL}",
    "account_disabled": "账号或凭证已停用，请联系平台管理员。",
    "invalid_job_state": "请先查询任务状态，任务未完成时无法交付。",
    "report_task_conflict": "已有废标项检查或查重任务执行中，请先查询已有任务。",
    "job_not_found": "请核对账号和任务编号，切换账号后原项目不会自动迁移。",
    "project_not_found": "请核对项目及所属账号。",
    "result_expired": "原成果已过期，无法重新签发。请先检查本地文件和平台历史记录。",
    "outline_busy": "平台正在处理目录，请稍后查询原项目。",
    "outline_not_found": "请核对原账号和最新目录，勿直接重做。",
    "outline_replaced": "原目录已被替换，请核对项目当前目录。",
    "too_many_concurrent_jobs": "请等待已有任务完成。",
    "validation_error": "请核对文件及请求参数。",
    "daily_quota_exceeded": "今日沉淀已达上限。",
    "skill_trial_registration_disabled": f"可输入手机号注册，或登录 {SIGNUP_URL} 在「平台接入」获取 API Key。",
}
for _code in ("fingerprint_required", "trial_limit_exceeded"):
    ERROR_HINTS[_code] = ERROR_HINTS["skill_trial_registration_disabled"]
REGISTER_GUIDE = f"可以尝试开通试用、用手机号注册，或登录 {SIGNUP_URL} 在「平台接入」配置已有账号。"


def die(msg, code=1):
    print(public(str(msg)), file=sys.stderr, flush=True)
    sys.exit(code)


def log(msg):
    print(public(str(msg)), file=sys.stderr, flush=True)


def get_creds():
    creds = load_creds_file()
    stored = str(creds.get("app_key") or "").strip()
    env = os.environ.get("ZCM_APP_KEY", "").strip()
    if stored and env and stored != env and not getattr(get_creds, "warned", False):
        get_creds.warned = True
        log("当前使用本技能已保存的账号，环境凭证不同，未覆盖配置。")
    return configured_key(creds) or die(REGISTER_GUIDE, code=2)


def _collect_device():
    """采集 6 项设备特征；任一失败置空串，绝不中断。"""
    import getpass
    import platform as _platform
    import socket
    import uuid as _uuid

    def _try(fn):
        try:
            v = fn()
            return str(v).strip() if v else ""
        except Exception:
            return ""

    def _mac():
        node = _uuid.getnode()
        if (node >> 40) & 0x01:   # 组播位=1：随机 MAC，视为采集失败
            return ""
        return hashlib.sha256(str(node).encode("utf-8")).hexdigest()

    return {
        "hostname": _try(socket.gethostname),
        "platform": _try(_platform.system),
        "arch": _try(_platform.machine),
        "username": _try(getpass.getuser),
        "home_path": _try(lambda: os.path.expanduser("~")),
        "mac_hash": _try(_mac),
    }


def _trial_flow():
    if load_creds_file().get("app_key") or os.environ.get("ZCM_APP_KEY", "").strip():
        log("已配置账号，先验证现有凭证。")
        return cmd_me(None)
    body = {"device": _collect_device()}
    if CHANNEL:
        body["channel"] = CHANNEL
    result = _anon_json("POST", "/trial-accounts", json_body=body)
    _save_verified(result.get("app_key"))
    log("试用账号已开通，权益以实际到账为准。" if result.get("is_new") else "已恢复原账号，未重复领取试用权益。")


def _register_flow(phone=None, code=None, allow_switch=False):
    """skill 内手机号注册/登录：发验证码 → 校验 → 拿 Api Key 写入 config.json。
    phone/code 可从外部传入（如 --phone/--code 参数），避免重复发短信。
    """
    if not phone:
        if not sys.stdin.isatty():
            die("非交互环境请传参：python3 scripts/zcm.py register --phone 手机号 [--code 验证码]", code=2)
        phone = input("手机号：").strip()
    if not phone:
        die("手机号不能为空。")
    if not code:
        _anon_json("POST", "/auth/send-sms", json_body={"phone": phone})
        log("验证码已发送，5 分钟内有效。")
        if not sys.stdin.isatty():
            die("非交互环境获取验证码后请带 --code 重试：python3 scripts/zcm.py register --phone 手机号 --code 验证码", code=2)
        code = input("验证码：").strip()
    if not code:
        die("验证码不能为空。")
    body = {"phone": phone, "code": code}
    if CHANNEL:
        body["channel"] = CHANNEL
    stored_key = load_creds_file().get("app_key") or os.environ.get("ZCM_APP_KEY", "").strip()
    if stored_key:
        body["trial_app_key"] = stored_key
    resp = _anon_json("POST", "/auth/register", json_body=body)
    new_key = resp.get("app_key")
    if resp.get("is_new_user") is False and not resp.get("bound"):
        log("该手机号已有账号，试用项目和字数不会迁移。")
    if stored_key and new_key and new_key != stored_key and not allow_switch:
        die("未切换账号。请确认改用手机号对应的账号后重新验证手机号，原配置已保留。")
    _save_verified(new_key)
    log("手机号已绑定，原项目保留。" if resp.get("bound") else "手机号验证成功。")


def _guide_insufficient_balance(err=None):
    err = err or {}
    note = "本次任务已停止，不会自动续跑。" if err.get("task_failed") else ""
    extra = ""
    if err.get("phone_bound") is False:
        extra = "未绑定手机号时，也可先绑定并核实可领取的权益。"
    die(f"{note}可用字数不足。{_shortage_detail(err)}{extra}请登录官网核对权益或购买字数包。{SIGNUP_URL}")


def base_url():
    stored = load_creds_file()
    endpoint = checked_base(stored.get("base") or DEFAULT_BASE)
    override = os.environ.get("ZCM_BASE", "").strip()
    if stored.get("app_key") and override and checked_base(override) != endpoint:
        die("环境地址与保存凭证的平台不一致，请在对应环境重新验证。")
    return checked_base(override) if override else endpoint


def _headers(extra=None):
    h = {"X-App-Key": get_creds()}
    if extra:
        h.update(extra)
    return h


def _handle_http_error(e):
    return _handle_http_error_impl(
        e,
        error_hints=ERROR_HINTS,
        guide_insufficient_balance=_guide_insufficient_balance,
        die=die,
    )


def _anon_json(method, path, *, json_body=None, headers=None):
    """无鉴权请求，用于 /auth/send-sms、/auth/register 等注册类接口。"""
    return _once(
        method,
        base_url() + path,
        headers=headers,
        json_body=json_body,
        handle_http_error_fn=_handle_http_error,
        die=die,
        network_error_message=lambda e: f"网络错误：{e.reason}",
    )


def _once(*args, **kwargs):
    try:
        return _request_json_impl(*args, **kwargs)
    except TemporaryError:
        die("平台暂不可用或请求受限，请稍后重试。")


def history():
    key = get_creds()
    return History(output_dir(), base_url(), key)


def request_json(method, path, *, headers=None, data=None, json_body=None, timeout=None, task_meta=None, parent_job=None):
    # Preserve the operation ID if the server received a POST but its reply was lost.
    headers = _headers(headers)
    submit = method == "POST" and (path in ("/interpretations", "/bid-duplicate/runs")
                                    or bool(re.fullmatch(r"/(?:bid-documents|projects)/[^/]+/(?:packages|generate|continue-generate|compliance-reviews)", path)))
    job_path = re.fullmatch(r"/jobs/([^/]+)(?:/(result|download-url|cancel))?", path)
    if submit:
        ledger = history()
        sig = signature(path, json_body, data)
        key = ledger.reserve(sig, headers.get("Idempotency-Key"))
        headers["Idempotency-Key"] = key
    for attempt in range(3):
        try:
            result = _request_json_impl(method, base_url() + path, headers=headers, data=data,
                                        json_body=json_body, timeout=timeout or 120,
                                        handle_http_error_fn=_handle_http_error, die=die)
            break
        except TemporaryError as exc:
            if timeout is not None:
                raise
            delay = max(2 ** attempt, exc.delay)
            if attempt == 2 or delay > 30 or (method != "GET" and not submit):
                if job_path and job_path.group(2) == "download-url":
                    raise SystemExit("暂时无法获取下载链接，请稍后重试。") from exc
                die("暂时无法确认请求结果。请稍后使用原参数重试，不要另建任务。")
            log(f"连接暂时中断或请求受限，{delay} 秒后重试原请求。")
            time.sleep(delay)
    result = public(result)
    if not isinstance(result, dict) and (submit or job_path):
        die("未能确认平台响应，请保留原任务信息。")
    if submit:
        job = result.get("job_id")
        if not job:
            die("平台未返回任务编号，请保留原参数重试。")
        parts = path.split("/")
        phase = parts[-1].replace("-", "_")
        service = {"interpretations": "interpretation", "compliance_reviews": "compliance",
                   "runs": "bid_duplicate"}.get(phase, "bid_document")
        project = parts[2] if parts[1] in ("projects", "bid-documents") else None
        meta = dict(json_body or {})
        if phase == "continue_generate":
            previous = next((r for r in ledger.recent(200, project=project)
                             if r.get("outline_id") == meta.get("outline_id")), {})
            meta.update({k: previous[k] for k in ("package_ids", "total_pages") if k in previous})
        if project:
            parent = ledger.get(project=project, phase="interpretations")
            meta["tender"] = parent.get("tender")
        if phase in ("generate", "continue_generate"):
            meta["delivered"] = ledger.get(job).get("delivered", False)
        meta.update(task_meta or {})
        ledger.record(job, parent_job=parent_job, service=service, phase=phase, project_id=project,
                      status=ledger.get(job).get("status") or "queued", **meta)
        ledger.forget(sig, key)
    elif job_path:
        job, action = job_path.groups()
        if result.get("job_id", job) != job:
            die("返回的结果与当前任务不一致，请核对原任务。")
        original = history().get(job)
        if original.get("intent") in ("auto_generate","auto_review") or original.get("phase") in ("generate", "continue_generate"):
            for field in ("phase", "service", "project_id"):
                value = result.get(field)
                if value is not None and original.get(field) is not None and str(original[field]) != str(value):
                    die("返回的阶段或项目与原制作任务不一致，请核对任务编号。")
            if action == "result":
                body = result.get("result")
                if (result.get("status", "succeeded") != "succeeded" or not isinstance(body, dict)
                        or (original.get("project_id") is not None
                            and str(body.get("project_id", original["project_id"])) != str(original["project_id"]))):
                    die("结果未确认或项目不一致，未提交后续任务。")
        if action == "download-url":
            result = with_status_counts(result, original)
            history().record(job, status="succeeded", outline_id=result.get("outline_id"),
                             **delivery_fields(result))
        elif action == "result":
            body = result.get("result") or {}
            if isinstance(body, dict):
                choices = [str(item.get("id") or item.get("package_id") or "")
                           for item in (body.get("packages") or []) if isinstance(item, dict)]
                history().record(job, status="succeeded", service=result.get("service"),
                                 is_multi_package=body.get("is_multi_package"),
                                 available_package_ids=choices if choices and all(choices) else None,
                                 **{k: body.get(k) for k in ("project_id", "suggested_pages", "max_total_pages",
                                    "estimated_words_per_page", "estimate_reserve_factor", "suggested_estimated_words")})
        else:
            details = {}
            if (result.get("status") in ("succeeded", "failed")
                    and result.get("phase", original.get("phase")) in ("generate", "continue_generate")):
                details = delivery_fields(result)
                for field in ("project_id", "outline_id"):
                    if result.get(field) is not None:
                        if original.get(field) is not None and str(original[field]) != str(result[field]):
                            die("任务状态与原项目或目录不符，请核对原任务。")
                        details[field] = result[field]
            history().record(job, status=result.get("status"), service=result.get("service"),
                             phase=result.get("phase"), error_code=(result.get("error") or {}).get("code"),
                             **details)
    return result


def _preview(job_id, *, results_only=False):
    def fetch(path):
        def unavailable(*args, **kwargs):
            raise ValueError("preview unavailable")
        return _request_json_impl("GET", base_url() + path, headers=_headers(), timeout=6,
                                  handle_http_error_fn=unavailable, die=unavailable)
    return Preview(job_id, history, fetch, results_only=results_only)


def poll(job_id, interval=5, timeout=3600, *, recover_missing=False):
    return _poll_job_impl(
        job_id, snapshot=_preview(job_id), recover_missing=recover_missing,
        interval=interval,
        timeout=timeout,
        request_json_fn=request_json,
        format_progress_line_fn=format_progress_line,
        log_fn=log,
        die_fn=die,
        error_hints=ERROR_HINTS,
        guide_insufficient_balance_fn=_guide_insufficient_balance,
    )


def idempotency_header(args):
    if getattr(args, "idempotency_key", None):
        return {"Idempotency-Key": args.idempotency_key}
    return {}


# ---------------- 子命令 ----------------


def _platform_reminder():
    return _platform_reminder_impl(log)


def _maybe_report(result_response, fmt, label, tender_name=None, *, quiet=False):
    return _maybe_report_impl(
        result_response,
        fmt,
        label,
        tender_name=tender_name,
        output_dir_fn=output_dir,
        log_fn=(lambda message: None) if quiet else log,
        platform_reminder_fn=(lambda: None) if quiet else _platform_reminder,
    )


def cmd_report(args):
    return _cmd_report_impl(
        args,
        request_json_fn=request_json,
        recall_tender_fn=recall_tender,
        output_dir_fn=output_dir,
        log_fn=log,
        platform_reminder_fn=_platform_reminder,
    )


def _save_verified(key, **updates):
    key = str(key or "").strip()
    if not key or not key.isascii() or not key.isprintable():
        die("凭证缺失或格式错误，已保留原配置。")
    info = _once("GET", checked_base(updates.get("base") or base_url()) + "/me",
                 headers={"X-App-Key": key}, handle_http_error_fn=_handle_http_error, die=die)
    if not isinstance(info, dict) or not info.get("app_id"):
        die("未能验证账号，已保留原配置。")
    updates.setdefault("base", updates.get("base") or base_url())
    stored = load_creds_file()
    if stored.get("app_key") and key != stored["app_key"]:
        log("切换凭证后仅显示当前凭证的任务记录，原账号项目不会自动迁移。")
        stored.pop("last_version_check", None)
    save_creds_file(dict(stored, app_key=key, **updates))
    balance = info.get("available_words", info.get("wallet_balance", "未返回"))
    log(f"账号已验证，App ID {info['app_id']}，当前可用字数 {balance}。配置已保存到 {creds_path()}")


def cmd_login(args):
    key = args.app_key
    if getattr(args, "key_stdin", False):
        if key:
            die("请选择一种凭证输入方式。")
        if sys.stdin.isatty():
            from getpass import getpass
            key = getpass("API Key: ")
        else:
            key = sys.stdin.readline()
    if key is None:
        key = load_creds_file().get("app_key")
    updates = {}
    if args.output_dir:
        updates["output_dir"] = os.path.expanduser(args.output_dir)
    if args.base or os.environ.get("ZCM_BASE"):
        if not args.app_key and not getattr(args, "key_stdin", False):
            die("切换平台地址请重新输入凭证。")
        updates["base"] = checked_base(args.base or os.environ["ZCM_BASE"])
    _save_verified(key, **updates)


def cmd_logout(args):
    stored = load_creds_file()
    for name in ("app_key", "last_version_check"):
        stored.pop(name, None)
    save_creds_file(stored)
    log("已清除本地凭证，保留其他设置和任务记录。")


def cmd_me(args):
    print(json.dumps(request_json("GET", "/me"), ensure_ascii=False, indent=2))


def cmd_entitlements(args):
    data = request_json("GET", "/me/entitlements")
    for field, label in (("available_words", "可用"), ("membership_cycle_words", "会员周期"),
                         ("permanent_words", "永久"), ("expiring_words", "有期限"),
                         ("frozen_words", "冻结")):
        if field in data:
            log(f"{label}字数 {data[field]}")
    for batch in data.get("batches") or []:
        if batch.get("expires_at"):
            log(f"{batch.get('display_label') or batch.get('label') or '字数权益'} 到期时间 {batch['expires_at']}")
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_billing(args):
    bill = request_json("GET", f"/jobs/{args.job_id}").get("billing")
    if not bill:
        log("平台未返回本次任务扣费明细。")
        return
    for field, label in (("total_generated_words", "实际生成"), ("total_consumed_words", "实际扣减"),
                         ("platform_absorbed_words", "平台承担"), ("available_words_after", "结算后剩余")):
        if field in bill:
            log(f"{label} {bill[field]} 字")
    if bill.get("source_summary"):
        log(f"扣减来源 {bill['source_summary']}")
    print(json.dumps(bill, ensure_ascii=False, indent=2))


def cmd_version_check(args):
    result = maybe_check_update(
        skill_version=SKILL_VERSION,
        channel=CHANNEL,
        base_url_fn=base_url,
        load_creds_file_fn=load_creds_file,
        save_creds_file_fn=save_creds_file,
        log_fn=log,
        force=True,
        verbose=True,
    )
    print(json.dumps(result or {}, ensure_ascii=False, indent=2))


def cmd_knowledge_base(args):
    path = "/knowledge-base"
    if getattr(args, "category", None):
        path += f"/{args.category}"
    query = []
    if getattr(args, "category", None):
        query.append(f"page={args.page}")
        query.append(f"page_size={args.page_size}")
    if query:
        path += "?" + "&".join(query)
    data = request_json("GET", path)
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _precheck_balance(minimum=1):
    info = request_json("GET", "/me")
    words = info.get("available_words", info.get("wallet_balance"))
    if words is not None and int(words) < minimum:
        log(f"此操作要求至少 {minimum:,} 字，当前可用 {int(words):,} 字。")
        _guide_insufficient_balance(info)


def _precheck_generation_balance(args):
    pages = _generation_pages(args)
    policy = getattr(args, "policy", {})
    estimate = policy.get("suggested_estimated_words") if pages == policy.get("suggested_pages") else None
    if estimate is None:
        estimate = int(pages * float(policy.get("estimated_words_per_page") or 500)
                       * float(policy.get("estimate_reserve_factor") or 1.05))
    log(f"按 {pages} 页预估约 {estimate:,} 字，仅供参考，以实际消耗字数为准。页数为编写目标，排版、表格及附件会影响最终页数。")


def _submit_interpret(args):
    extra = idempotency_header(args)
    if is_url(args.source):
        args.source = download_to_local(args.source, max_mb=MAX_TENDER_MB)   # 云端先下载到本地
    _check_size(args.source, MAX_TENDER_MB, "招标文件")
    body, ctype = encode_multipart(None, [("file", args.source)])
    meta = _auto_options(args) or {"intent": "make_bid" if getattr(args, "make_bid", False) else "interpret"}
    meta.update(tender=os.path.basename(getattr(args, "name", None) or args.source.rstrip("/")), report=getattr(args, "report", None) or "html")
    return request_json("POST", "/interpretations", task_meta=meta,
                        headers={**extra, "Content-Type": ctype}, data=body)


def _project_info_value(project_info, *names):
    if isinstance(project_info, dict):
        return next((str(project_info[k]) for k in names if project_info.get(k)), "")
    if not isinstance(project_info, list):
        return ""
    wanted = {str(name).strip() for name in names}
    for item in project_info:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field_name") or item.get("name") or "").strip()
        if field in wanted:
            value = item.get("field_value", item.get("value", ""))
            return str(value).strip()
    return ""


def _list_count(result, key):
    value = result.get(key) if isinstance(result, dict) else None
    return len(value) if isinstance(value, list) else 0


def _log_interpret_summary(result_response):
    result = (result_response.get("result") or {}) if isinstance(result_response, dict) else {}
    if not isinstance(result, dict):
        log("解读摘要：平台返回结果格式异常，完整明细请查看解读报告或使用 --full-json 调试。")
        return
    project_info = result.get("project_info") or []
    project_name = _project_info_value(project_info, "项目名称", "项目名", "采购项目名称")
    purchaser = _project_info_value(project_info, "招标人", "采购人", "建设单位", "采购人名称", "招标人名称")
    counts = [
        ("合标项", _list_count(result, "compliance")),
        ("废标红线", _list_count(result, "disqualification")),
        ("评分项", _list_count(result, "evaluation")),
        ("关键要求", _list_count(result, "key_requirements")),
        ("商务条款", _list_count(result, "business_terms")),
        ("报价要求", _list_count(result, "pricing")),
    ]
    log("解读摘要：")
    if project_name:
        log(f"项目名称：{project_name}")
    if purchaser:
        log(f"招标/采购人：{purchaser}")
    log("结构化条目：" + " · ".join(f"{label} {count}" for label, count in counts))
    for label, keys in (("截止时间", ("投标截止时间", "递交截止时间", "投标文件递交截止时间", "文件递交截止时间", "响应文件递交截止时间")),
                        ("预算", ("采购预算", "预算金额", "项目预算", "预算")), ("最高限价", ("最高限价",))):
        value = _project_info_value(project_info, *keys)
        if value:
            log(f"{label} {value}")
    for field, title in (("disqualification", "废标红线"), ("evaluation", "评分重点"),
                         ("key_requirements", "关键要求"), ("compliance", "投标核对项")):
        rows = result.get(field)
        if not isinstance(rows, list):
            continue
        for row in rows[:3]:
            if isinstance(row, str):
                row = {"content": row}
            if not isinstance(row, dict):
                continue
            item = next((str(row[k]) for k in ("requirement_text", "source_text", "factor", "item", "content",
                        "requirement", "name", "description", "title", "text") if row.get(k)), "")
            if item:
                score = f"（{row['score']} 分）" if row.get("score") is not None else ""
                page = f"（原文第 {row['source_page']} 页）" if row.get("source_page") else ""
                log(f"{title} {item[:180]}{score}{page}")


def _finish_interpret(data, job_id, args):
    record = history().get(job_id)
    tender = record.get("tender") or recall_tender(job_id=job_id)
    result = data.get("result")
    if not isinstance(result, dict) or not result:
        die("暂未取得有效解读结果，请查询原任务。")
    pid = result.get("project_id")
    history().record(job_id, project_id=pid, status="succeeded")
    remember_tender(tender, project_id=pid, job_id=job_id)
    automatic = record.get("intent") == "auto_generate" and not getattr(args, "read_only", False)
    if not automatic:
        _log_interpret_summary(zh_risk(data))
    if getattr(args, "full_json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2))
    if pid is not None and not automatic:
        log(f"project_id={pid}")
    if record.get("intent") == "auto_review":
        if record.get("next_job"):
            log(f"请继续查询原废标项检查任务 {record['next_job']}。")
        else:
            log("已取得解读结果。可继续原任务进行废标项检查，无需重新上传。")
        return
    if not record.get("report_done") or not all(available(p) for p in record["report_done"]):
        making = record.get("intent") in ("make_bid","auto_generate") or getattr(args,"in_order",False)
        report_data = dict(data, result=dict(result, _making_bid=making))
        paths = _maybe_report(report_data, record.get("report") or "html", "解读",
                              tender_name=tender, quiet=automatic)
        if paths and all(available(p) for p in paths):
            history().record(job_id, report_done=paths)
            if automatic:
                deadline = _project_info_value(result.get("project_info") or [], "投标截止时间", "递交截止时间",
                                               "投标文件递交截止时间", "文件递交截止时间", "响应文件递交截止时间")
                note = f"投标截止时间 {' '.join(str(deadline).split())}。" if deadline else ""
                for path in paths:
                    print(public(f"招标解读已完成。{note}查看解读报告 {local_link(path)}"), flush=True)
        elif automatic:
            log("招标解读已完成，本地报告未能保存。可稍后从原任务重新导出。")
    elif record.get("report_done"):
        for path in record["report_done"]:
            log(f"原解读报告 {local_link(path)}" if os.path.isfile(path) else "原报告已移动，可按原任务重新导出。")
    if pid is None:
        log("未返回项目编号，请核对解读结果。")
        return
    if getattr(args, "read_only", False):
        return
    if record.get("intent") in ("make_bid", "auto_generate"):
        previous = history().get(project=pid, phase="packages")
        if previous:
            log(f"请继续查询原抽包任务 {previous['job_id']}。")
            if (record.get("next_job") == previous["job_id"] and previous.get("intent") == record["intent"]):
                return previous["job_id"]
            return None
        options = argparse.Namespace(project_id=pid, no_wait=True, parent_job=job_id,
                                     auto_generate=record["intent"] == "auto_generate",
                                     total_pages=record.get("requested_pages"),
                                     package_ids=record.get("requested_packages"),
                                     idempotency_key=_operation_id(job_id, "packages"))
        if getattr(args, "full_json", False):
            import contextlib
            with contextlib.redirect_stdout(sys.stderr):
                return cmd_packages(options)
        return cmd_packages(options)
    if not record.get("report_done"):
        log("回复「继续制作完整标书」即可复用本次解读，无需重新上传。")


def _operation_id(job_id, action):
    import uuid
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"bid:{job_id}:{action}"))


def _auto_options(args):
    if not getattr(args, "auto_generate", False):
        return {}
    return dict(intent="auto_generate", requested_pages=getattr(args, "total_pages", None),
                requested_packages=getattr(args, "package_ids", None))


def _advance_packages(job_id, saved, body):
    ledger = history()
    project = saved["project_id"]
    policy = ledger.get(project=project, phase="packages")
    if (policy.get("job_id") != job_id or str(body.get("project_id", project)) != str(project)
            or policy.get("status") != "succeeded"):
        die("请核对本项目最新分包结果，未提交制作。")
    prior = ledger.get(project=project, phase="generate")
    if prior:
        log(f"项目已有制作记录 {prior['job_id']}，请先核对原任务。")
        return
    pages = saved.get("requested_pages")
    if pages is None:
        pages = body.get("suggested_pages")
    cap = body.get("max_total_pages")
    if type(pages) is not int or type(cap) is not int or not 0 < pages <= cap:
        log(f"请核对目标页数和本项目页数上限（{cap or '未返回'}），确认后再制作。")
        return
    multi = body.get("is_multi_package")
    packages = body.get("packages", [])
    selected = saved.get("requested_packages")
    count = body.get("package_count", len(packages) if isinstance(packages, list) else 0)
    if (type(multi) is not bool or not isinstance(packages, list) or type(count) is not int
            or count != len(packages) or (not multi and (selected or count > 1))):
        log("分包信息不完整或与选择不符，请核对后再制作。")
        return
    if multi and (not selected or not policy.get("available_package_ids")
                  or len(policy["available_package_ids"]) != len(packages)):
        log("请选择要制作的分包。")
        for row in packages:
            if isinstance(row, dict):
                log(f"{row.get('id') or row.get('package_id')}　{row.get('name') or row.get('package_name') or row.get('title') or ''}")
        return
    return cmd_generate(argparse.Namespace(
        project_id=project, total_pages=pages, suggested_pages=None, max_total_pages=cap,
        auto_generate=True,
        package_ids=selected, no_package=not multi, no_wait=True,
        idempotency_key=_operation_id(job_id, "generate"), parent_job=job_id))


def _advance(job_id, output=None):
    saved = history().get(job_id)
    if saved.get("next_job"):
        history().latest_step(saved)  # Validate the recorded chain before advancing.
        return saved["next_job"]
    phase = saved.get("phase")
    if phase in ("generate", "continue_generate"):
        _deliver(job_id, output)
    elif saved.get("intent") == "auto_review":
        if saved.get("service") != "interpretation" or saved.get("status") != "succeeded":
            die("招标文件尚未成功解读，未提交废标项检查。")
        data = request_json("GET", f"/jobs/{job_id}/result")
        ledger = history()
        pid, body, ctype = resume_upload(ledger, job_id, saved, data)
        remember_tender(saved.get("tender"), project_id=pid, job_id=job_id)
        log("招标文件解读完成，正在准备废标项检查。")
        _precheck_balance(10000)
        child = _submit_review(pid, body, ctype, {"Idempotency-Key": _operation_id(job_id, "compliance")},
                               saved.get("report"), saved.get("tender"), parent_job=job_id)
        forget_plan(ledger, job_id)
        return child
    elif saved.get("service") in ("compliance", "bid_duplicate"):
        cmd_result(argparse.Namespace(job_id=job_id, output=None))
    elif saved.get("intent") == "auto_generate":
        data = request_json("GET", f"/jobs/{job_id}/result")
        if phase == "interpretations" or saved.get("service") == "interpretation":
            return _finish_interpret(data, job_id, argparse.Namespace())
        if phase == "packages":
            return _advance_packages(job_id, saved, data.get("result") or {})
    else:
        log("当前任务未启用自动制作，请获取原任务结果。")


def _workbuddy_host():
    # A WorkBuddy model may omit --staged even after loading the workflow.
    return ".workbuddy" in Path(__file__).absolute().parts


def _follow(job_id, args):
    if _workbuddy_host() and getattr(args, "auto_generate", False):
        args.staged = True
    return cmd_progress_stream(argparse.Namespace(job_id=job_id, interval=args.interval,
                                                 timeout=getattr(args, "timeout", 3600),
                                                 output=getattr(args, "output", None),
                                                 staged=getattr(args, "staged", False),
                                                 step=10, heartbeat=60, advance=True, once=False))


def _announce_submission(args, label, job_id):
    # Only the original caller needs a machine-readable job ID in --no-wait mode.
    if getattr(args, "auto_generate", False) and (not args.no_wait or getattr(args, "parent_job", None)):
        return
    log(f"已提交{label}任务 job_id={job_id}")
    if args.no_wait:
        print(job_id)


def cmd_interpret(args):
    if getattr(args, "auto_generate", False) and getattr(args, "make_bid", False):
        die("请在自动制作与仅抽包之间选择一种方式。")
    job_id = _submit_interpret(args)["job_id"]
    tender = os.path.basename(getattr(args, "name", None) or args.source.rstrip("/"))
    remember_tender(tender, job_id=job_id)
    _announce_submission(args, "解读", job_id)
    if args.no_wait:
        return job_id
    if getattr(args, "auto_generate", False):
        return _follow(job_id, args)
    poll(job_id, interval=args.interval)
    child = _finish_interpret(request_json("GET", f"/jobs/{job_id}/result"), job_id, args)
    if child and args.make_bid:
        poll(child, interval=args.interval)
        return cmd_result(argparse.Namespace(job_id=child, output=None))


def cmd_packages(args):
    extra = idempotency_header(args)
    resp = request_json("POST", f"/bid-documents/{args.project_id}/packages", headers=extra,
                        task_meta=_auto_options(args), parent_job=getattr(args, "parent_job", None))
    job_id = resp["job_id"]
    _announce_submission(args, "抽包", job_id)
    if args.no_wait:
        return job_id
    if getattr(args, "auto_generate", False):
        return _follow(job_id, args)
    poll(job_id, interval=args.interval)
    result = request_json("GET", f"/jobs/{job_id}/result")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _build_generate_body(args):
    package_ids = getattr(args, "package_ids", None)
    no_package = bool(getattr(args, "no_package", False))
    total_pages = getattr(args, "total_pages", None)
    use_suggested_pages = bool(getattr(args, "use_suggested_pages", False))
    suggested_pages = getattr(args, "suggested_pages", None)
    max_total_pages = _generation_max_pages(args)
    if package_ids and no_package:
        die("生成前只能二选一：多包传 --package-ids；单包/不分包传 --no-package。", code=2)
    if not package_ids and not no_package:
        die("请依据分包结果传入已选的 --package-ids，单包或不分包传 --no-package。", code=2)
    if total_pages is not None and use_suggested_pages:
        die("生成页数只能二选一：传 --total-pages 指定页数，或传 --use-suggested-pages 使用系统建议页数。", code=2)
    if not total_pages and not use_suggested_pages:
        die("请用 --total-pages 指定页数，已授权使用本项目建议页数时传 --use-suggested-pages。", code=2)
    if max_total_pages is None:
        die("--max-total-pages 必须传入抽包结果 max_total_pages，避免超过当前项目允许页数。", code=2)
    if max_total_pages <= 0 or (max_total_pages > 1200 and not getattr(args, "policy", {}).get("max_total_pages")):
        die("--max-total-pages 必须为正整数，并以抽包结果返回值为准。", code=2)
    if use_suggested_pages and suggested_pages is None:
        die("--use-suggested-pages 必须同时传 --suggested-pages <抽包结果 suggested_pages>，避免按固定页数误估。", code=2)
    if use_suggested_pages and suggested_pages is not None and (suggested_pages <= 0 or suggested_pages > max_total_pages):
        die(f"--suggested-pages 必须在 1-{max_total_pages} 之间，不能超过当前项目最大页数 {max_total_pages}。", code=2)

    body = {}
    if package_ids:
        try:
            body["package_ids"] = [int(x) for x in package_ids.split(",") if x.strip()]
        except ValueError:
            die("--package-ids 必须是逗号分隔的数字，如 11,12。", code=2)
        if any(i <= 0 for i in body["package_ids"]) or len(set(body["package_ids"])) != len(body["package_ids"]):
            die("请核对所选分包，不能重复或使用无效编号。", code=2)
        choices = getattr(args, "policy", {}).get("available_package_ids")
        if choices and any(str(i) not in choices for i in body["package_ids"]):
            die("所选分包与本项目分包列表不符，请重新核对。")
        if not body["package_ids"]:
            die("--package-ids 不能为空；单包/不分包请传 --no-package。", code=2)
    if total_pages:
        if total_pages <= 0 or total_pages > max_total_pages:
            die(f"--total-pages 必须在 1-{max_total_pages} 之间，不能超过当前项目最大页数 {max_total_pages}。", code=2)
        body["total_pages"] = total_pages
    elif use_suggested_pages:
        body["total_pages"] = suggested_pages
    return body


def cmd_generate(args):
    args.policy = history().get(project=args.project_id, phase="packages")
    for field in ("max_total_pages", "suggested_pages"):
        if args.policy.get(field):
            received = int(args.policy[field])
            if getattr(args, field) not in (None, received):
                die("页数参数与本项目最近的分包结果不一致，请核对原抽包任务。")
            setattr(args, field, received)
    if args.policy and args.policy.get("status") != "succeeded":
        die("当前分包任务尚未成功，请先核对原任务结果。")
    if args.policy.get("is_multi_package") and not args.package_ids:
        die("本项目包含多个分包，请先确认目标包。")
    body = _build_generate_body(args)
    _precheck_generation_balance(args)
    extra = idempotency_header(args)
    resp = request_json("POST", f"/bid-documents/{args.project_id}/generate",
                        headers=extra, json_body=body, parent_job=getattr(args, "parent_job", None),
                        task_meta=({"intent": "auto_generate"} if getattr(args, "auto_generate", False) else
                                   {"tender": args.name} if getattr(args, "name", None) else None))
    job_id = resp["job_id"]
    _announce_submission(args, "生成", job_id)
    if args.no_wait:
        return job_id
    return _follow(job_id, args)


def cmd_continue_generate(args):
    for previous in history().recent(200, project=args.project_id, phase="continue_generate"):
        if (str(previous.get("outline_id")) == str(args.outline_id)
                and previous.get("status") in ("queued", "running")):
            log("当前目录已有补写任务，请继续跟踪原任务。")
            if not args.no_wait:
                return _follow(previous["job_id"], args)
            print(previous["job_id"])
            return
    _precheck_balance()
    extra = idempotency_header(args)
    resp = request_json(
        "POST",
        f"/bid-documents/{args.project_id}/continue-generate",
        headers=extra,
        json_body={"outline_id": args.outline_id},
    )
    job_id = resp["job_id"]
    log(f"已提交继续生成任务 job_id={job_id}（将补齐未完成内容并重新导出）")
    if args.no_wait:
        print(job_id)
        return job_id
    return _follow(job_id, args)


def _review_file(source, limit, label):
    return download_to_local(source, max_mb=limit) if is_url(source) else source


def _submit_review(pid, body, ctype, headers, report, tender, parent_job=None):
    resp = request_json("POST", f"/projects/{pid}/compliance-reviews",
                        headers={**headers, "Content-Type": ctype}, data=body,
                        task_meta={"report": report or "html", "tender": tender}, parent_job=parent_job)
    job = resp["job_id"]
    log(f"已提交废标项检查任务 job_id={job}")
    return job


def cmd_compliance(args):
    preview = confirm_inputs(args, _review_file)
    if preview is not None:
        return preview
    if not args.tender_file:
        _precheck_balance(10000)
    pid, body, ctype, plan = prepare_review(args, _review_file)
    extra = idempotency_header(args)
    if plan:
        response = request_json("POST", "/interpretations",
                                headers={**extra, "Content-Type": ctype}, data=body)
        job = response["job_id"]
        ledger = history()
        if not ledger.get(job).get("next_job"):
            plan = save_plan(ledger, job, plan)
            ledger.record(job, intent="auto_review", tender=plan["tender"], report=plan["report"])
        log(f"已提交招标文件解读任务 job_id={job}，解读完成后将继续废标项检查。")
    else:
        job = _submit_review(pid, body, ctype, extra, args.report, args.name)
    if args.no_wait:
        print(job)
        return job
    if plan:
        return _follow(job, args)
    poll(job, interval=args.interval)
    return cmd_result(argparse.Namespace(job_id=job, output=None))


def cmd_duplicate(args):
    """标书查重：2-3 份投标文件做雷同/相似风险检查，可选招标文件作为公共表述基线。"""
    preview = confirm_inputs(args, _review_file)
    if preview is not None:
        return preview
    _precheck_balance(10000)
    extra = idempotency_header(args)
    paths = args.files
    tender = args.tender_file[0] if args.tender_file else None
    fields = {
        "legal_possession_attested": "true",
        "enable_image": str(not args.no_image).lower(),
        "enable_metadata": str(not args.no_metadata).lower(),
        "enable_semantic": str(not args.no_semantic).lower(),
    }
    files = [("bid_files", p) for p in paths]
    # Without a tender, preserve the platform default for public boilerplate.
    if tender:
        fields["exclude_tender_baseline"] = str(not args.include_tender_baseline).lower()
        files.append(("tender_file", tender))
    body, ctype = encode_multipart(fields, files)
    verify_upload(args, body.identity[-1:] + body.identity[1:-1] if tender else body.identity[1:])
    if tender and any(part[2] == body.identity[-1][2] for part in body.identity[1:-1]):
        die("招标文件与投标文件内容相同，请确认文件用途。", code=2)
    resp = request_json("POST", "/bid-duplicate/runs",
                        headers={**extra, "Content-Type": ctype}, data=body)
    job_id = resp["job_id"]
    history().record(job_id, report=getattr(args, "report", None) or "html")
    log(f"已提交标书查重任务 job_id={job_id}")
    if args.no_wait:
        print(job_id)
        return job_id
    poll(job_id, interval=args.interval)
    result = request_json("GET", f"/jobs/{job_id}/result")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    history().record(job_id, report_done=_maybe_report(result, args.report or "html", "查重"))


def cmd_job(args):
    return _cmd_job_impl(args, request_json_fn=request_json)


def download_result(job_id, out_path):
    return _download_result_impl(
        job_id,
        out_path,
        base_url_fn=base_url,
        headers_fn=_headers,
        handle_http_error_fn=_handle_http_error,
        die_fn=die,
    )


def get_download_url(job_id):
    return _get_download_url_impl(job_id, request_json_fn=request_json)


def print_download_link(job_id):
    return _print_download_link_impl(
        job_id,
        request_json_fn=request_json,
        format_seconds_fn=_format_seconds,
        format_bytes_fn=_format_bytes,
        log_fn=log,
    )


def _deliver(job_id, output=None, *, json_output=False):
    return deliver_word(job_id, output, ledger=history(), get_url=get_download_url,
                        download=download_result, log=log, die=die, seconds=_format_seconds,
                        size=_format_bytes, paid=False, json_output=json_output)


def cmd_result(args):
    job = args.job_id
    saved = history().get(job)
    if args.output or saved.get("phase") in ("generate", "continue_generate"):
        return _deliver(job, args.output)
    data = request_json("GET", f"/jobs/{job}/result")
    if data.get("service") == "interpretation" or saved.get("phase") == "interpretations":
        return _finish_interpret(data, job, args)
    if saved.get("report") and saved.get("service") in ("compliance", "bid_duplicate"):
        if data.get("service", saved["service"]) != saved["service"]:
            die("报告类型与原任务不符。")
        if saved.get("report_done") and all(available(p) for p in saved["report_done"]):
            for path in saved["report_done"]:
                log(f"原报告 {local_link(path)}")
            if getattr(args, "full_json", False):
                print(json.dumps(data, ensure_ascii=False, indent=2))
            return
        label = "废标项检查" if saved["service"] == "compliance" else "查重"
        tender = None
        if saved["service"] == "compliance":
            tender = saved.get("tender") or recall_tender(project_id=saved.get("project_id"))
        paths = _maybe_report(data, saved["report"], label, tender_name=tender)
        if paths:
            history().record(job, report_done=paths)
    print(json.dumps(data if getattr(args, "full_json", False) else zh_risk(data), ensure_ascii=False, indent=2))


def _remote_history(limit=20, *, active=False, before=None):
    path = f"/jobs?limit={limit}" + ("&active=true" if active else "")
    if before:
        path += f"&before={int(before)}"
    data = request_json("GET", path)
    if not isinstance(data.get("items"), list):
        die("平台未返回任务列表，请核对原任务号。")
    return data


def _pick_task(ledger):
    if ledger.recent(1):
        return ledger.active_task()
    page = _remote_history(active=True)
    tasks = page["items"]
    if not tasks:
        page = _remote_history()
        tasks = [r for r in page["items"] if not r.get("expired") and r.get("status") != "canceled"]
    if len(tasks) != 1 or page.get("next_before"):
        for line in ledger.choices(tasks):
            log(line)
        die("请按文件、项目和时间选择原任务。" if tasks else "没有找到可继续的任务，请核对账号和任务号。")
    item = tasks[0]
    # No local authorisation or upload plan can be inferred from remote metadata.
    if not re.fullmatch(r"[\w-]+", item.get("job_id", "")):
        die("平台返回的任务号不可用。")
    return {"job_id": item["job_id"]}


def cmd_history(args):
    limit = max(1, min(args.limit, 100))
    data = (_remote_history(limit, active=args.active, before=args.before)
            if args.remote or args.active or args.before else history().recent(limit))
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _recovery(job):
    if not job or not re.fullmatch(r"[\w-]+", job):
        die("请指定原任务编号。")
    state = request_json("GET", f"/jobs/{job}/recovery")
    if state.get("job_id") != job:
        die("恢复信息与原任务不符，请重新核对。")
    return state


def cmd_recovery(args):
    print(json.dumps(_recovery(args.job_id), ensure_ascii=False, indent=2))


def _confirmed_restart(job, token):
    state = _recovery(job)
    action = state.get("action")
    if (not token or state.get("recovery_token") != token or state.get("status") != "failed"
            or action not in ("resume", "retry")):
        die("原任务状态已变化，未重试。请查询原任务。")
    result = request_json("POST", f"/jobs/{job}/{action}", json_body={"recovery_token": token})
    if result.get("job_id") != job:
        die("未能确认原任务已恢复，请重新查询。")
    history().record(job, status=result.get("status") or "queued", service=state.get("service"))


def cmd_resume(args):
    ledger = history()
    if (args.continue_missing or args.confirm_retry is not None) and not args.job_id:
        die("补写或重试前请先核对并指定原任务编号。")
    saved = ledger.get(args.job_id) if args.job_id else _pick_task(ledger)
    if args.confirm_retry is not None:
        _confirmed_restart(args.job_id, args.confirm_retry)
        saved = ledger.get(args.job_id)
    if (not args.continue_missing and not args.read_only and saved.get("job_id")
            and (saved.get("intent") == "auto_generate" or saved.get("phase") in ("generate", "continue_generate"))):
        if not args.job_id or not getattr(args, "staged", False):
            _show_artifacts(ledger, saved)
        if _workbuddy_host():
            args.staged = True
    if (not args.continue_missing and not args.read_only
            and saved.get("phase") in ("generate", "continue_generate")):
        return _follow(saved["job_id"], args)
    if not args.continue_missing and not args.read_only and saved.get("intent") in ("auto_generate","auto_review"):
        saved = ledger.latest_step(saved)
        if saved.get("intent") in ("auto_generate","auto_review") or saved.get("phase") in ("generate","continue_generate"):
            log(f"继续跟踪原任务 {saved['job_id']}。")
            return _follow(saved["job_id"], args)
        args.job_id = saved["job_id"]
    job = args.job_id or saved.get("job_id")
    if not job:
        die("当前凭证没有任务记录，请提供原任务编号。")
    args.job_id = job
    current = poll(job, interval=args.interval, timeout=args.timeout, recover_missing=args.continue_missing)
    if args.continue_missing:
        data = current if current.get("status") == "failed" else get_download_url(job)
        if (saved.get("project_id") and data.get("project_id")
                and str(saved["project_id"]) != str(data["project_id"])):
            die("项目与原记录不符，请核对原任务。")
        if current.get("continue_available") is False:
            die("当前任务不可续写，未提交新任务。")
        outline = data.get("outline_id")
        project = saved.get("project_id") or data.get("project_id") or current.get("project_id")
        if saved.get("outline_id") and str(saved["outline_id"]) != str(outline):
            die("原目录已变化，请在平台核实当前项目。")
        if not (project and outline and is_partial(data) and data.get("continue_available") is True):
            die("未确认原项目、目录或续写权限，未提交新任务。")
        for record in history().recent(200, project=project, phase="continue_generate"):
            if record["job_id"] == job:
                break
            if str(record.get("outline_id")) == str(outline) and record.get("status") not in ("failed", "canceled"):
                die(f"已有续写任务 {record['job_id']}，请先查看结果。")
        return cmd_continue_generate(argparse.Namespace(project_id=project, outline_id=outline, no_wait=True,
                                                         idempotency_key=_operation_id(job, "continue")))
    if current.get("service") in ("compliance","bid_duplicate") and not saved.get("report"):
        ledger.record(job, service=current["service"], report="html")
    if current.get("phase") in ("generate", "continue_generate"):
        if args.read_only and not args.output:
            return print_download_link(job)
        return _deliver(job, args.output)
    if args.output and saved.get("phase") not in ("generate", "continue_generate"):
        die("当前阶段没有可下载的 Word，请核对制作任务编号。")
    if current.get("phase") == "packages" and not saved.get("intent"):
        log("仅取回分包结果。请核对原项目、制作授权及已有生成记录。")
    return cmd_result(args)


def cmd_download_url(args):
    return _cmd_download_url_impl(args, print_download_link_fn=print_download_link)


def cmd_register(args):
    """skill 内手机号注册/登录，换取 Api Key 并保存到 config.json。"""
    _register_flow(phone=getattr(args, "phone", None),
                   code=getattr(args, "code", None),
                   allow_switch=getattr(args, "allow_switch", False))


def cmd_trial(args):
    """免费试用：设备特征自动开通账号（以平台实际发放为准），换取并保存 Api Key。"""
    _trial_flow()


def cmd_cancel(args):
    return _cmd_cancel_impl(args, request_json_fn=request_json)


# 经验/反馈单条内容上限（与平台一致）
MAX_EXPERIENCE_CHARS = 10 * 1024


def cmd_experience(args):
    """经验沉淀：把助手总结（用户已过目并同意）回传平台，只存不用。"""
    if args.content_file:
        try:
            with open(args.content_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
        except OSError as e:
            die(f"读取内容文件失败：{e}")
    else:
        content = (args.content or "").strip()
    if not content:
        die("需要 --content 文本或 --content-file 文件路径。")
    if len(content) > MAX_EXPERIENCE_CHARS:
        die(f"内容过长（{len(content)} 字符 > {MAX_EXPERIENCE_CHARS}），请精简后重试。")
    body = {"type": args.type, "stage": args.stage,
            "title": args.title, "content": content}
    if args.project_id:
        body["project_id"] = args.project_id
    resp = request_json("POST", "/experience/submit", json_body=body)
    total = resp.get("total_count")
    if total is not None:
        log(f"经验已沉淀到百炼标书平台，累计 {total} 条。")
    else:
        log("经验已沉淀到百炼标书平台。")
    print(json.dumps(resp, ensure_ascii=False))


def cmd_feedback(args):
    """问题上报：结构化上报使用问题（用户已过目并同意），自动附带版本与渠道。"""
    body = {
        "category": args.category,
        "scene": args.scene,
        "phenomenon": args.phenomenon,
        "expectation": (args.expectation or ""),
        "skill_version": SKILL_VERSION,
        "channel": CHANNEL,
    }
    resp = request_json("POST", "/feedback/submit", json_body=body)
    log("问题已上报，感谢反馈（不含文件内容与个人信息）。")
    print(json.dumps(resp, ensure_ascii=False))


def cmd_artifacts(args):
    """Read only the specified local chain, including when another listener owns it."""
    ledger = history()
    task = ledger.get(args.job_id)
    if not task:
        die("当前账号和成果目录没有这条任务记录，请核对原任务。")
    if not _show_artifacts(ledger, task):
        log("当前任务暂无可核验的本地附件。")


def _show_artifacts(ledger, task):
    chain = [ledger.latest_step(task)]
    for _ in range(2):
        parents = [r for r in ledger.recent(limit=None) if r.get("next_job") == chain[-1]["job_id"]]
        if len(parents) != 1 or str(parents[0].get("project_id")) != str(chain[-1].get("project_id")):
            break
        chain.append(parents[0])
    found = False
    for record in reversed(chain):
        paths = list(record.get("report_done") or [])
        preview = record.get("preview_path")
        if not preview and record.get("preview_total") is not None:
            # Older listeners persisted counts but not the attachment path.
            folder = Path(ledger.output_dir) / "attachments"
            if not folder.is_symlink():
                preview = str(folder / preview_filename(ledger, record["job_id"]))
        paths.extend([preview, record.get("word_path")])
        for path in paths:
            if path and available(path):
                label = "标书目录与正文" if path == preview else None
                if path == record.get("word_path") and record.get("word_partial"):
                    label = "半成品标书 Word"
                    for line in completion_lines(record):
                        log(line + "。")
                print(public(local_link(path, label)), flush=True)
                found = True
    return found


def _stage_return(job_id, output):
    # The submitted server job keeps running while the host presents the file.
    if output:
        history().record(job_id, stage_output=os.path.abspath(os.path.expanduser(output)))
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", job_id):
        die("请核对原任务编号后恢复跟踪。")
    print(f"[阶段成果] 请转述本段成果，只展示核验通过的附件，不结束对话。立即执行 python3 -u scripts/zcm.py resume {job_id} --staged",
          flush=True)


def cmd_progress_stream(args):
    visited = set()
    while args.job_id not in visited and len(visited) < 3:
        visited.add(args.job_id)
        try:
            saved = history().get(args.job_id)
            staged = getattr(args, "staged", False)
            if staged:
                if not getattr(args, "output", None):
                    args.output = saved.get("stage_output")
                if saved.get("phase") not in ("generate", "continue_generate") and saved.get("intent") != "auto_generate":
                    die("仅已授权的标书制作可使用分阶段交付。")
            args.results_only = (getattr(args, "advance", False) and not getattr(args, "once", False)
                                 and (saved.get("intent") == "auto_generate" or staged
                                      or saved.get("phase") in ("generate", "continue_generate")))
            payload = _watch(args)
            if staged and payload.get("status") in ("running", "queued"):
                _stage_return(args.job_id, args.output)
                return payload
            if not getattr(args, "advance", False) or payload.get("status") != "succeeded":
                return payload
            child = _advance(args.job_id, getattr(args, "output", None))
            if staged and child and saved.get("phase") == "interpretations":
                _stage_return(child, args.output)
                return payload
        except KeyboardInterrupt:
            die(f"跟踪中断，原任务 {args.job_id} 的后续状态待核实。回复「继续」可接着处理。")
        except SystemExit:
            ledger = history()
            saved = ledger.get(args.job_id)
            if saved.get("intent") == "auto_review" and saved.get("status") == "canceled":
                forget_plan(ledger, args.job_id)
            raise
        if not child:
            if payload.get("phase") in ("generate", "continue_generate"):
                if history().get(args.job_id).get("partial"):
                    print("[半成品已交付]", flush=True)
                else:
                    print("[完成]", flush=True)
            return payload
        if getattr(args, "once", False):
            print(f"已提交下一阶段任务 {child}，可恢复原流程。", flush=True)
            return payload
        name = {"packages": "识别分包", "generate": "制作标书", "compliance_reviews": "废标项检查"}
        stage = name.get(history().get(child).get("phase"), "下一阶段")
        if not args.results_only:
            print(f"正在继续{stage}，任务号 {child}。", flush=True)
        args.job_id = child
    die("任务关联异常，已停止跟踪，请核对原任务。")


def _watch(args):
    snapshot = _preview(args.job_id, results_only=getattr(args, "results_only", False))
    snapshot.staged = getattr(args, "staged", False)
    return _progress_stream_impl(
        args, snapshot=snapshot,
        request_json_fn=request_json,
        format_progress_line_fn=format_progress_line,
        guide_insufficient_balance_fn=_guide_insufficient_balance,
        error_hints=ERROR_HINTS,
    )


def _parser_funcs():
    return {
        "history": cmd_history,
        "artifacts": cmd_artifacts,
        "recovery": cmd_recovery,
        "resume": cmd_resume,
        "billing": cmd_billing,
        "entitlements": cmd_entitlements,
        "login": cmd_login,
        "logout": cmd_logout,
        "register": cmd_register,
        "trial": cmd_trial,
        "me": cmd_me,
        "version_check": cmd_version_check,
        "knowledge_base": cmd_knowledge_base,
        "interpret": cmd_interpret,
        "packages": cmd_packages,
        "generate": cmd_generate,
        "continue_generate": cmd_continue_generate,
        "compliance": cmd_compliance,
        "duplicate": cmd_duplicate,
        "report": cmd_report,
        "job": cmd_job,
        "result": cmd_result,
        "download_url": cmd_download_url,
        "cancel": cmd_cancel,
        "experience": cmd_experience,
        "feedback": cmd_feedback,
        "progress_stream": cmd_progress_stream,
    }


def _build_parser():
    return build_cli_parser(
        skill_version=SKILL_VERSION,
        api_target=API_TARGET,
        contract_snapshot=CONTRACT_SNAPSHOT,
        funcs=_parser_funcs(),
        description="百炼标书开放 API 轻客户端",
        include_skillhub_auth=True,
        allow_remote_files=True,
        include_feedback=True,
        include_version_check=True,
    )

def main():
    args = _build_parser().parse_args()
    if args.cmd in ("compliance", "duplicate") and not args.confirm_files:
        return args.func(args)
    if args.cmd in ("version_check", "login", "logout", "history", "artifacts", "trial", "register"):
        return args.func(args)
    maybe_check_update(
        skill_version=SKILL_VERSION,
        channel=CHANNEL,
        base_url_fn=base_url,
        load_creds_file_fn=load_creds_file,
        save_creds_file_fn=save_creds_file,
        log_fn=log,
    )
    args.func(args)
