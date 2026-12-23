from datetime import datetime
import json
import os
import re
from urllib.parse import quote, unquote, urlencode

import lingxi_artifacts
from lingxi_http import CLIError, api_base, json_object, json_output, request, session_cookie


SUMMARY = "session_id title session_type project_id status create_time update_time group_length is_pinned execution_status terminal_status"
DETAIL = "session_id session_title session_type status create_time update_time project_id execution_status terminal_status"
EVENT = "event group_id message_id comment_status data create_time"
PROJECT_SESSION_TYPES = (
    "cowork_client_project",
    "cowork_web_project",
)
LINX_SESSION_TYPES = (
    "cowork_mobile_assistant",
)
DEFAULT_SESSION_TYPES = (
    "cowork_client",
    "cowork_client_project",
    "cowork_web",
    "cowork_web_project",
    "cowork_cloud",
    "cowork_mobile",
    "cowork_mobile_remote",
    "cowork_mobile_assistant",
    "cowork_kdocs_web",
    "cowork_kdocs_miniprogram",
    "aioffice",
    "chat",
    "plugin",
)
SESSION_TYPE_LABELS = {
    "cowork_client": "本地",
    "cowork_client_project": "本地项目",
    "cowork_web": "云端",
    "cowork_cloud": "云端",
    "cowork_web_project": "云端项目",
    "cowork_mobile": "移动端",
    "cowork_mobile_assistant": "Linx助理",
    "cowork_mobile_assistant_subagent": "Linx子任务",
    "cowork_mobile_remote": "手机遥控",
    "cowork_device_task": "设备任务",
    "cowork_kdocs_web": "金山文档",
    "cowork_kdocs_miniprogram": "金山文档",
    "aioffice": "普通对话",
    "chat": "普通对话",
    "plugin": "普通对话",
}
LINX_UI_COMPONENT_TYPES = frozenset({
    "c_ui_text", "c_ui_widget", "c_ui_image",
})
SKIP_COMPONENT_TYPES = frozenset({
    "c_text", "c_ui_text", "c_ui_widget", "c_ui_image", "c_ui_emoji",
    "c_widget_reply", "c_external_user_input", "c_reasoning", "c_token_usage",
    "c_recommend", "c_custom", "c_context_snip", "c_todo", "c_present_files",
})
MESSAGE_BREAK_RE = re.compile(r"\s*<message_break\s*/?>\s*", re.IGNORECASE)
HATCH_WIDGET_RE = re.compile(r"\[\[hatch_widget:([^\]\s]+)\]\]")
LABELS = {
    "user": "[用户]",
    "steer": "[用户追问]",
    "assistant": "[助手]",
    "delivery": "[交付文件]",
    "error": "[异常]",
    "tool_error": "[异常]",
}


def fields(value, names):
    return {key: value[key] for key in names.split() if key in value}


def register(commands):
    parser = commands.add_parser("session", help="查询当前用户的灵犀会话")
    actions = parser.add_subparsers(dest="action")
    parser.set_defaults(run=run, group_help=parser.print_help)
    download = actions.add_parser("artifacts", help="按下载 ID 取回会话文件")
    download.add_argument("--session-id", "--session_id", required=True)
    download.add_argument("--id", required=True, help="session read --artifacts 返回的下载 ID")
    download.add_argument("--download", action="store_true", required=True)
    download.add_argument("--json", action="store_true")
    download.set_defaults(run=lingxi_artifacts.download)
    for name in ("list", "messages", "read", "search", "tasks"):
        action = actions.add_parser(name)
        if name == "list":
            action.add_argument("--title", default="")
            action.add_argument("--since", default="", help="按更新时间筛选起始时间，如 2026-11-30 或 2026-11-30 09:00:00")
            action.add_argument("--until", default="", help="按更新时间筛选截止时间，如 2026-12-02")
            action.add_argument("--projects", action="store_true", help="仅列出项目会话（本地项目与云端项目）")
            action.add_argument("--linx", action="store_true", help="仅列出移动端 Linx 助理（PA）会话")
        else:
            action.add_argument("session_id")
        if name == "search":
            action.add_argument("--query", required=True)
        if name in ("messages", "read"):
            action.add_argument("--brief", action="store_true", help="精简概览模式：每轮截断长正文，便于快速浏览多轮会话")
            action.add_argument("--errors", action="store_true", help="同时显示正常完成轮次中的中间工具重试报错")
            action.add_argument("--raw", action="store_true", help="输出原始事件流，默认仅输出对话正文与异常摘要")
        if name == "read":
            action.add_argument("--artifacts", action="store_true", help="附上本次读取轮次的交付记录")
        if name == "tasks":
            action.add_argument("--task-id", default="", help="指定任务 ID 查看该任务的步骤详情")
            action.add_argument("--offset", type=int, default=0, help="分页偏移量，默认 0")
            action.add_argument("--limit", type=int, default=20, help="返回条数，默认 20，范围 1..100")
        else:
            action.add_argument("--limit", type=int, default=20 if name == "list" else 10)
            action.add_argument("--cursor", default="")
        action.add_argument("--json", action="store_true")


def fetch(path, **params):
    url = api_base() + "/api/public/v1/" + path
    query = [(k, v) for k, v in params.items() if v not in ("", None, (), [])]
    if query:
        url += "?" + urlencode(query, doseq=True)
    headers = {"X-Client-Type": "lingxi_claw", "Cookie": session_cookie()}
    response = json_object(request(url, headers=headers))
    if (response.get("v7code") or response.get("code", 0)) != 0 or response.get("result", "") not in ("", "ok"):
        raise CLIError(5, response.get("msg") or response.get("hint") or "会话查询失败")
    if not isinstance(response.get("data"), dict):
        raise CLIError(5, "会话响应缺少 data")
    return response["data"]


def _clip(text, limit=300):
    compact = " ".join(str(text).split())
    return compact if len(compact) <= limit else compact[:limit - 3] + "..."


def _basename(path):
    raw = str(path or "").split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if not raw:
        return ""
    name = raw.rsplit("/", 1)[-1]
    try:
        return unquote(name)
    except Exception:
        return name


def _is_emoji_only_input(agent, data):
    ref = agent.get("reference_message") if isinstance(agent, dict) else None
    if not isinstance(ref, dict):
        ref = data.get("reference_message")
    return isinstance(ref, dict) and isinstance(ref.get("with_emoji"), str)


def _widget_reply_text(replies):
    if not isinstance(replies, list):
        return ""
    parts = []
    for entry in replies:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        result = entry.get("result")
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                result = None
        if not isinstance(result, dict):
            continue
        if kind == "ask_question":
            if result.get("skipped") is True:
                parts.append("跳过提问")
                continue
            answers = []
            for q in result.get("questions") or ():
                if not isinstance(q, dict):
                    continue
                selected = [str(s).strip() for s in (q.get("selected") or ()) if str(s).strip()]
                if selected and selected != ["跳过"]:
                    answers.append("、".join(selected))
            if answers:
                parts.append("；".join(answers))
        elif kind == "connector_recommend":
            name = result.get("display_name") or result.get("name") or ""
            connected = result.get("connected")
            if isinstance(connected, bool):
                action = "已连接" if connected else "未连接"
                parts.append(f"{action} {name}".strip())
        elif kind == "bash_approval":
            granted = result.get("granted")
            if isinstance(granted, bool):
                parts.append("允许执行" if granted else "拒绝执行")
    return "；".join(parts)


def _user_text(data):
    if data.get("_host_environment_context") is not None:
        return ""
    agent = data.get("agent_input") or data.get("AgentInput")
    if not isinstance(agent, dict):
        full = data.get("full_content")
        agent = full if isinstance(full, dict) else {}
    text = (
        (agent.get("text") if isinstance(agent, dict) else "")
        or data.get("text")
        or data.get("agent_text")
        or ""
    )
    text = text.strip() if isinstance(text, str) else ""
    names = []
    for key in ("files", "refs"):
        raw_items = (agent.get(key) if isinstance(agent, dict) else None) or data.get(key) or []
        if not isinstance(raw_items, list):
            continue
        for item in raw_items:
            if isinstance(item, dict):
                name = (
                    item.get("name")
                    or item.get("file_name")
                    or _basename(item.get("storage_path"))
                    or item.get("path")
                    or item.get("link_id")
                    or ""
                )
            else:
                name = _basename(item) or str(item)
            if isinstance(name, str) and name.strip() and name.strip() not in names:
                names.append(name.strip())
    if not text and not names:
        replies = (agent.get("widget_replies") if isinstance(agent, dict) else None) or data.get("widget_replies")
        reply_text = _widget_reply_text(replies)
        if reply_text:
            return f"[卡片回复] {reply_text}"
        if _is_emoji_only_input(agent, data):
            return ""
        return ""
    if names:
        attach = f"[附件: {', '.join(names)}]"
        text = f"{text}\n{attach}" if text else attach
    return text


def _component_text(raw):
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if isinstance(raw, dict):
        for key in ("text", "content"):
            val = raw.get(key)
            if isinstance(val, str):
                return val
        return ""
    return json.dumps(raw, ensure_ascii=False, separators=(",", ":"))


def _image_summary(images):
    if not isinstance(images, list) or not images:
        return ""
    titles = []
    count = 0
    for img in images:
        if not isinstance(img, dict):
            continue
        if not (img.get("url") or img.get("thumbnail_url") or img.get("thumb_url")):
            continue
        count += 1
        title = str(img.get("title") or img.get("name") or "").strip()
        if title:
            titles.append(_clip(title, 40))
    if not count:
        return ""
    if titles:
        shown = ", ".join(titles[:3])
        if count > 3:
            shown += f" 等共 {count} 张"
        return f"[图片: {shown}]"
    return f"[图片 ×{count}]" if count > 1 else "[图片]"


def _format_widget(full, *, delivery_name_only=False):
    if not isinstance(full, dict) or full.get("err"):
        return ""
    kind = full.get("kind") or ""
    widget = full.get("widget") if isinstance(full.get("widget"), dict) else full
    if kind == "file_preview":
        name = str(widget.get("name") or "").strip() or _basename(widget.get("path"))
        if not name:
            return ""
        return name if delivery_name_only else f"[文件: {name}]"
    if kind == "image":
        return _image_summary(widget.get("images"))
    if kind == "ask_question":
        header = str(widget.get("header") or "").strip()
        questions = [
            _clip(q.get("question"), 60)
            for q in (widget.get("questions") or ())
            if isinstance(q, dict) and str(q.get("question") or "").strip()
        ]
        summary = "；".join(questions[:3])
        if header and summary:
            return f"[提问卡片: {header} - {summary}]"
        return f"[提问卡片: {header or summary}]" if (header or summary) else "[提问卡片]"
    if kind == "connector_recommend":
        name = str(widget.get("display_name") or widget.get("name") or "").strip()
        usage = _clip(widget.get("usage") or "", 80)
        if name and usage:
            return f"[推荐连接器: {name}（{usage}）]"
        return f"[推荐连接器: {name}]" if name else "[推荐连接器]"
    if kind == "bash_approval":
        brief = _clip(widget.get("brief") or widget.get("command") or "", 100)
        return f"[授权请求: {brief}]" if brief else "[授权请求]"
    if kind == "scheduled_task":
        name = str(widget.get("name") or "").strip()
        schedule = str(widget.get("schedule_summary") or "").strip()
        if name and schedule:
            return f"[定时任务: {name}（{schedule}）]"
        return f"[定时任务: {name}]" if name else "[定时任务]"
    return ""


def _clean_assistant_text(text, widgets):
    cleaned = MESSAGE_BREAK_RE.sub("\n\n", text)

    def _replace_widget(match):
        token = match.group(1)
        rendered = _format_widget(widgets.get(token))
        return rendered or "[卡片]"

    return HATCH_WIDGET_RE.sub(_replace_widget, cleaned).strip()


def _error_summary(data):
    parts = []
    for key in ("message", "msg", "error", "err", "reason", "detail"):
        val = data.get(key)
        if isinstance(val, (str, int, float)) and str(val).strip():
            piece = _clip(val)
            if piece not in parts:
                parts.append(piece)
    code = data.get("error_code") or data.get("code")
    if isinstance(code, (str, int)) and str(code).strip():
        code_str = str(code).strip()
        if all(code_str not in p for p in parts):
            parts.append(f"code={code_str}")
    if not parts:
        skip = {"group_id", "run_id", "id", "parent_id", "type"}
        for key, val in data.items():
            if key not in skip and isinstance(val, (str, int, float, bool)) and str(val).strip():
                parts.append(f"{key}={_clip(val, 80)}")
                if len(parts) >= 4:
                    break
    return _clip("; ".join(parts))


def _tool_failure(ctype, full):
    if not isinstance(full, dict):
        return ""
    if ctype == "c_bash":
        code = full.get("exit_code")
        if code not in (None, 0):
            detail = _clip(full.get("error") or full.get("output") or full.get("tool_response") or "")
            return f"exit_code={code}: {detail}" if detail else f"exit_code={code}"
        return ""
    err = full.get("error") or full.get("err")
    if isinstance(err, str) and err.strip():
        return _clip(err)
    if full.get("ok") is False or full.get("success") is False:
        return _clip(full.get("message") or full.get("detail") or full.get("output") or "执行失败")
    results = full.get("results")
    if isinstance(results, list):
        failed = []
        for row in results:
            if not isinstance(row, dict):
                continue
            if row.get("status") == "failed" or row.get("success") is False or row.get("error"):
                label = row.get("name") or row.get("url") or row.get("action") or ""
                reason = row.get("error") or row.get("err") or row.get("status") or "failed"
                failed.append(f"{label}: {reason}" if label else str(reason))
        if failed:
            summary = "; ".join(failed[:3])
            if len(failed) > 3:
                summary += f" 等共 {len(failed)} 项失败"
            return _clip(summary)
    return ""


def _collect_group_widgets(events):
    widgets = {}
    has_ui = False
    for event in events:
        name, data = event.get("event", ""), event.get("data")
        if not isinstance(data, dict):
            continue
        ctype = data.get("type")
        if name in ("component.end", "component.content") and ctype in LINX_UI_COMPONENT_TYPES:
            has_ui = True
        if name == "component.end" and ctype in ("c_create_widget", "c_ui_widget"):
            full = data.get("full_content")
            if isinstance(full, dict):
                token = str(full.get("token") or "").strip()
                if token and (ctype == "c_create_widget" or full.get("kind") or full.get("err")):
                    previous = widgets.get(token)
                    if (ctype == "c_ui_widget" and previous and not full.get("widget")
                            and full.keys() <= {"token", "kind", "err", "widget"}):
                        # A display reference can carry status without repeating the widget payload.
                        full = {**previous, **{key: full[key] for key in ("kind", "err") if key in full}}
                    widgets[token] = full
    return widgets, has_ui


def extract_group_items(group, *, include_tool_errors=False):
    events = group.get("events") or ()
    widgets, has_ui = _collect_group_widgets(events)
    items = []
    assistants = {}
    for idx, event in enumerate(events):
        name, data = event.get("event", ""), event.get("data")
        if not isinstance(data, dict):
            continue
        ctype = data.get("type")
        if name in ("user.input", "steer.accepted", "c_external_user_input") or (
            name == "component.end" and ctype == "c_external_user_input"
        ):
            text = _user_text(data)
            if text:
                items.append({
                    "kind": "user" if name == "user.input" else "steer",
                    "event": name,
                    "text": text,
                    "create_time": event.get("create_time"),
                })
        elif name in ("component.end", "component.content") and ctype in ("c_text", "c_ui_text"):
            if ctype == "c_text" and has_ui:
                continue
            part_key = (ctype, data.get("id") or f"__anon_{idx}")
            raw_text = data.get("full_content") if name == "component.end" else data.get("delta")
            if raw_text is None:
                raw_text = data.get("full_content") if name == "component.end" else (data.get("delta") or data.get("full_content"))
            text_piece = _component_text(raw_text)
            existing = assistants.get(part_key)
            if existing is None:
                existing = {
                    "kind": "assistant",
                    "event": name,
                    "text": "",
                    "create_time": event.get("create_time"),
                    "_final": False,
                }
                assistants[part_key] = existing
                items.append(existing)
            if name == "component.end":
                if text_piece or not existing["text"]:
                    existing["text"] = text_piece
                existing["event"] = name
                existing["_final"] = True
            elif text_piece and not existing["_final"]:
                existing["text"] += text_piece
        elif name == "component.end" and ctype == "c_ui_widget":
            full = data.get("full_content")
            if isinstance(full, dict):
                token = str(full.get("token") or "").strip()
                definition = widgets.get(token) or full
                if definition.get("kind") == "file_preview" and not definition.get("err"):
                    fname = _format_widget(definition, delivery_name_only=True)
                    if fname:
                        items.append({"kind": "delivery", "event": name, "text": fname})
                else:
                    rendered = _format_widget(definition)
                    if rendered:
                        items.append({
                            "kind": "assistant",
                            "event": name,
                            "text": rendered,
                            "create_time": event.get("create_time"),
                        })
        elif name == "component.end" and ctype == "c_ui_image":
            full = data.get("full_content")
            if isinstance(full, dict):
                rendered = _image_summary(full.get("images"))
                if rendered:
                    items.append({
                        "kind": "assistant",
                        "event": name,
                        "text": rendered,
                        "create_time": event.get("create_time"),
                    })
        elif name == "component.end" and ctype == "c_present_files":
            full = data.get("full_content")
            if isinstance(full, dict) and isinstance(full.get("items"), list):
                names = [
                    str(it.get("name") or it.get("path") or it.get("ref")).strip()
                    for it in full["items"]
                    if isinstance(it, dict) and (it.get("name") or it.get("path") or it.get("ref"))
                ]
                if names:
                    items.append({"kind": "delivery", "event": name, "text": ", ".join(names)})
        elif name == "force.stop":
            summary = _error_summary(data)
            items.append({"kind": "error", "event": name, "text": f"force.stop: {summary}" if summary else "force.stop"})
        elif "failed" in name or "error" in name:
            summary = _error_summary(data)
            items.append({"kind": "error", "event": name, "text": f"{name}: {summary}" if summary else name})
        elif name == "component.start" and ctype == "c_retry":
            payload = data.get("payload")
            if isinstance(payload, dict) and isinstance(payload.get("text"), str) and payload["text"].strip():
                items.append({"kind": "tool_error", "event": name, "text": f"重试: {_clip(payload['text'])}"})
        elif name == "component.end":
            if ctype and ctype not in SKIP_COMPONENT_TYPES:
                failure = _tool_failure(ctype, data.get("full_content"))
                if failure:
                    items.append({"kind": "tool_error", "event": name, "text": f"工具失败({ctype}): {failure}"})
    cleaned = []
    for item in items:
        text = item["text"]
        if item["kind"] == "assistant":
            text = _clean_assistant_text(text, widgets)
        else:
            text = text.strip()
        if not text:
            continue
        item["text"] = text
        item.pop("_final", None)
        cleaned.append(item)
    # 本轮正常给出了助手答复且无终态异常时，默认隐藏中间工具重试报错，避免把试错插曲当成轮次失败。
    if not include_tool_errors:
        has_assistant = any(item["kind"] == "assistant" for item in cleaned)
        has_terminal_error = any(item["kind"] == "error" for item in cleaned)
        if has_assistant and not has_terminal_error:
            cleaned = [item for item in cleaned if item["kind"] != "tool_error"]
    return cleaned


def group_matches(group, needle):
    for item in extract_group_items(group):
        if item["kind"] not in ("user", "steer", "assistant"):
            continue
        if needle not in item["text"].casefold():
            continue
        match = {
            "group_id": group["group_id"],
            "event": item["event"],
            "role": "assistant" if item["kind"] == "assistant" else "user",
            "text": item["text"],
        }
        if item.get("create_time"):
            match["create_time"] = item["create_time"]
        yield match


def _project_kind(session_type):
    return "cloud" if session_type == "cowork_web_project" else "local"


def resolve_project_names(rows):
    targets = {}
    for row in rows:
        pid = str(row.get("project_id") or "").strip()
        if pid:
            targets.setdefault(_project_kind(row.get("session_type")), set()).add(pid)
    if not targets:
        return {}
    names = {}
    for ptype, pids in targets.items():
        try:
            data = fetch("projects", project_type=ptype, page_size=100)
            for proj in data.get("projects") or ():
                if isinstance(proj, dict) and proj.get("project_id") and proj.get("name"):
                    names[str(proj["project_id"])] = str(proj["name"]).strip()
        except CLIError:
            pass
        missing = sorted(pids - names.keys())[:5]
        for pid in missing:
            try:
                proj = fetch("projects/" + quote(pid, safe=""), project_type=ptype)
                if proj.get("name"):
                    names[pid] = str(proj["name"]).strip()
            except CLIError:
                pass
    return names


def duplicate_project_names(rows, project_names):
    seen = {}
    dups = set()
    for row in rows:
        pid = str(row.get("project_id") or "").strip()
        name = project_names.get(pid, "")
        if not pid or not name:
            continue
        prev = seen.get(name)
        if prev is not None and prev != pid:
            dups.add(name)
        else:
            seen[name] = pid
    return dups


def format_session_tag(row, project_names, dup_names=()):
    stype = row.get("session_type") or ""
    label = SESSION_TYPE_LABELS.get(stype, stype)
    pid = str(row.get("project_id") or "").strip()
    if pid:
        pname = project_names.get(pid, "")
        prefix = label or "项目"
        if pname:
            suffix = f"{pname} ({pid})" if pname in dup_names else pname
        else:
            suffix = pid
        return f"[{prefix}: {suffix}]"
    return f"[{label}]" if label else ""


def parse_timestamp(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        if num <= 0:
            return None
        return num / 1000.0 if num >= 1e11 else num
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        num = float(text)
        if num <= 0:
            return None
        return num / 1000.0 if num >= 1e11 else num
    normalized = text.replace("/", "-").replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(normalized, fmt).timestamp()
        except ValueError:
            continue
    return None


def parse_bound(value, *, end_of_day=False):
    text = (value or "").strip()
    if not text:
        return None
    normalized = text.replace("/", "-").replace("T", " ")
    for fmt, date_only in (("%Y-%m-%d %H:%M:%S", False), ("%Y-%m-%d %H:%M", False), ("%Y-%m-%d", True)):
        try:
            dt = datetime.strptime(normalized, fmt)
            if date_only and end_of_day:
                dt = dt.replace(hour=23, minute=59, second=59)
            return dt.timestamp()
        except ValueError:
            continue
    raise CLIError(2, f"时间格式无效: {value}（请使用 YYYY-MM-DD 或 YYYY-MM-DD HH:MM:SS）")


def format_ts(value):
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ""
        if not text.isdigit():
            return text
        ts = parse_timestamp(text)
    else:
        ts = parse_timestamp(value)
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def fetch_linx_main_session():
    url = api_base() + "/api/aioffice/v1/cowork/sessions/assistant"
    headers = {"X-Client-Type": "lingxi_claw", "Cookie": session_cookie()}
    try:
        response = json_object(request(url, headers=headers))
    except CLIError:
        return None
    if (response.get("v7code") or response.get("code", 0)) != 0 or response.get("result", "") not in ("", "ok"):
        return None
    payload = response.get("data") if isinstance(response.get("data"), dict) else response
    sid = str(payload.get("session_id") or "").strip()
    if not sid or payload.get("created") is True:
        return None
    try:
        detail = fetch("sessions/" + quote(sid, safe=""))
    except CLIError:
        return {"session_id": sid, "title": "", "session_type": "cowork_mobile_assistant"}
    row = fields(detail, SUMMARY)
    row["session_id"] = str(detail.get("session_id") or sid)
    if not row.get("title") and detail.get("session_title"):
        row["title"] = detail["session_title"]
    row.setdefault("session_type", "cowork_mobile_assistant")
    return row


def group_time(group):
    fallback = ""
    for event in group.get("events") or ():
        ts = format_ts(event.get("create_time"))
        if not ts:
            continue
        if event.get("event") in ("user.input", "c_external_user_input"):
            data = event.get("data")
            if not isinstance(data, dict) or data.get("_host_environment_context") is None:
                return ts
        if not fallback:
            fallback = ts
    return fallback


def _brief_text(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n...（本段共 {len(text)} 字，已省略余下内容，需完整正文请去掉 --brief）"


def print_groups_clean(groups, *, brief=False, include_tool_errors=False, show_delivery=True):
    if not groups:
        print("没有查询到消息。")
        return
    for idx, group in enumerate(groups):
        if idx:
            print()
        ts = group_time(group)
        when = f"  {ts}" if ts else ""
        print(f"--- 第 {idx + 1} 轮{when} (group_id={group['group_id']}) ---")
        items = extract_group_items(group, include_tool_errors=include_tool_errors)
        if not show_delivery and group.get("artifacts"):
            items = [item for item in items if item["kind"] != "delivery"]
        if not items:
            print(f"(无对话正文，共 {len(group.get('events') or ())} 条原始事件，可用 --raw 查看)")
            continue
        for item in items:
            label = LABELS[item["kind"]]
            text = item["text"]
            if item["kind"] in ("delivery", "error", "tool_error"):
                print(f"{label} {text}")
            else:
                if brief:
                    text = _brief_text(text, 400 if item["kind"] == "assistant" else 240)
                print(f"{label}\n{text}")


def print_groups_raw(groups):
    if not groups:
        print("没有查询到消息。")
        return
    for group in groups:
        for event in group.get("events") or ():
            gid = str(event.get("group_id") or group["group_id"])
            text = json.dumps(event.get("data"), ensure_ascii=False, separators=(",", ":"))
            print(f"{gid}  {event['event']}  {text}")


def history(path, limit, cursor):
    data = fetch(path + "/messages/groups", view="history", page_size=limit, cursor=cursor)
    page = fields(data, "total_groups next_cursor has_more")
    page["groups"] = [{"group_id": str(g["group_id"]), "events": [fields(e, EVENT) for e in g["events"] or []]}
                      for g in data.get("groups") or []]
    return page


def search(args, path):
    needle = args.query.strip().casefold()
    if not needle:
        raise CLIError(2, "请输入搜索词")
    out = {"session_id": args.session_id, "query": args.query, "matches": [], "scanned_groups": 0}
    cursor = args.cursor
    for _ in range(10):
        page = history(path, args.limit, cursor)
        out["scanned_groups"] += len(page["groups"])
        for group in page["groups"]:
            out["matches"].extend(group_matches(group, needle))
        cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor:
            break
    else:
        out["has_more"] = True
    if args.json:
        json_output(out)
        return
    for row in out["matches"]:
        print(f"{row['role']}  {row['group_id']}  {row['text']}")
    print(f"scanned_groups={out['scanned_groups']}  matches={len(out['matches'])}")
    if out.get("has_more"):
        print("has_more=true（达到 10 页扫描上限）")


def _session_display_title(row, key="title"):
    title = str(row.get(key) or "").strip()
    if title:
        return title
    if row.get("session_type") == "cowork_mobile_assistant":
        return "Linx 助理主对话"
    return "(无标题)"


def _format_task_action_detail(action):
    detail = str(action.get("detail") or "").strip()
    if not detail:
        return ""
    if action.get("detail_type") == "search":
        try:
            payload = json.loads(detail)
        except ValueError:
            payload = None
        if isinstance(payload, dict) and isinstance(payload.get("sources"), list):
            sources = []
            for row in payload["sources"]:
                if not isinstance(row, dict):
                    continue
                title = str(row.get("title") or "").strip()
                url = str(row.get("url") or "").strip()
                if title and url:
                    sources.append(f"{title} ({url})")
                elif title or url:
                    sources.append(title or url)
            if sources:
                shown = "；".join(sources[:5])
                if len(sources) > 5:
                    shown += f" 等共 {len(sources)} 条来源"
                return f"来源: {shown}"
    return _clip(detail, 240)


def query_tasks(args, path):
    if args.offset < 0:
        raise CLIError(2, "--offset 不能小于 0")
    task_id = (args.task_id or "").strip()
    if task_id:
        if task_id in (".", ".."):
            raise CLIError(2, "需要有效的 task-id")
        out = fetch(path + "/tasks/" + quote(task_id, safe=""), offset=args.offset, limit=args.limit)
        if args.json:
            json_output(out)
            return
        task = out.get("task") or {}
        parts = [
            f"任务: {task.get('title') or '(无标题)'}",
            f"ID: {task.get('task_id') or task_id}",
        ]
        if task.get("status"):
            parts.append(f"状态: {task['status']}")
        if task.get("action_count") is not None:
            parts.append(f"步骤数: {task['action_count']}")
        started = format_ts(task.get("start_time"))
        if started:
            parts.append(f"开始: {started}")
        updated = format_ts(task.get("update_time"))
        if updated:
            parts.append(f"更新: {updated}")
        print("  ".join(parts))
        actions = out.get("actions") or []
        if not actions:
            print("没有查询到任务步骤。")
        for idx, action in enumerate(actions, start=args.offset + 1):
            status = action.get("status") or ""
            tool = action.get("tool_name") or ""
            title = action.get("title") or "(无标题)"
            dur = action.get("duration_ms")
            head = [f"{idx}."]
            if status:
                head.append(f"[{status}]")
            if isinstance(dur, (int, float)) and dur > 0:
                head.append(f"({int(dur)}ms)")
            if tool:
                head.append(f"[{tool}]")
            head.append(title)
            print(" ".join(head))
            summary = _format_task_action_detail(action)
            if summary:
                print(f"   {summary}")
        if out.get("actions_has_more"):
            print(f"has_more=true  next_offset={args.offset + len(actions)}")
        return
    out = fetch(path + "/tasks", offset=args.offset, limit=args.limit)
    if args.json:
        json_output(out)
        return
    rows = out.get("list") or []
    if not rows:
        print("没有查询到任务记录。")
        return
    for row in rows:
        tid = str(row.get("task_id") or "")
        ts = format_ts(row.get("update_time") or row.get("start_time"))
        status = row.get("status") or ""
        count = row.get("action_count")
        title = row.get("title") or "(无标题)"
        parts = [tid]
        if ts:
            parts.append(ts)
        if status:
            parts.append(f"[{status}]")
        if count is not None:
            parts.append(f"{count} 步")
        parts.append(title)
        last_action = str(row.get("last_action_title") or "").strip()
        if last_action:
            parts.append(f"(当前: {last_action})")
        print("  ".join(parts))
    if out.get("has_more"):
        print(f"has_more=true  next_offset={args.offset + len(rows)}")


def _session_in_date_range(row, since_ts, until_ts):
    if since_ts is None and until_ts is None:
        return True
    row_ts = parse_timestamp(row.get("update_time") or row.get("create_time"))
    return row_ts is None or (
        (since_ts is None or row_ts >= since_ts) and (until_ts is None or row_ts <= until_ts)
    )


def list_sessions(args):
    if args.projects and args.linx:
        raise CLIError(2, "--projects 与 --linx 不能同时使用")
    if args.projects:
        session_types = PROJECT_SESSION_TYPES
    elif args.linx:
        session_types = LINX_SESSION_TYPES
    else:
        session_types = DEFAULT_SESSION_TYPES
    since_ts = parse_bound(args.since, end_of_day=False)
    until_ts = parse_bound(args.until, end_of_day=True)
    if since_ts is not None and until_ts is not None and since_ts > until_ts:
        raise CLIError(2, "--since 不能晚于 --until")
    filter_dates = since_ts is not None or until_ts is not None
    params = {
        "limit": args.limit,
        "cursor": args.cursor,
        "title": args.title,
        "session_types": session_types,
    }
    # The server cursor carries the initial create_time bound across pages.
    if until_ts is not None and not args.cursor:
        params["end_time"] = int(until_ts) + 1
    data = fetch("session_list", **params)
    out = fields(data, "next_cursor")
    rows = [fields(row, SUMMARY) for row in data.get("list") or []]
    out["list"] = [row for row in rows if _session_in_date_range(row, since_ts, until_ts)]
    for row in out["list"]:
        row["session_id"] = str(row["session_id"])
    if filter_dates and not out.get("next_cursor"):
        out.pop("next_cursor", None)
    if (args.linx and not out["list"] and not args.cursor and not args.title
            and (not filter_dates or not out.get("next_cursor"))):
        main_row = fetch_linx_main_session()
        if main_row and _session_in_date_range(main_row, since_ts, until_ts):
            out["list"] = [main_row]
    return out


def run(args):
    maximum = 100 if args.action in ("list", "tasks") else 50
    if not 1 <= args.limit <= maximum:
        raise CLIError(2, f"--limit 需要在 1..{maximum} 之间")
    if args.action == "list":
        out = list_sessions(args)
        if not args.json:
            current_session = (os.getenv("LINGXI_SESSION_ID") or "").strip()
            project_names = resolve_project_names(out["list"])
            dup_names = duplicate_project_names(out["list"], project_names)
            if not out["list"]:
                if out.get("next_cursor"):
                    print("本页没有符合条件的会话，可使用 next_cursor 继续查询。")
                else:
                    print("没有查询到会话。")
            for row in out["list"]:
                ts = format_ts(row.get("update_time") or row.get("create_time"))
                tag = format_session_tag(row, project_names, dup_names)
                marker = "  [当前会话]" if current_session and row["session_id"] == current_session else ""
                parts = [row["session_id"], ts]
                if tag:
                    parts.append(tag)
                parts.append(_session_display_title(row, "title"))
                print("  ".join(parts) + marker)
    else:
        if not args.session_id.strip() or args.session_id in (".", ".."):
            raise CLIError(2, "需要有效的 session-id")
        path = "sessions/" + quote(args.session_id, safe="")
        if args.action == "search":
            return search(args, path)
        if args.action == "tasks":
            return query_tasks(args, path)
        with_artifacts = args.action == "read" and args.artifacts
        detail = fields(fetch(path), DETAIL + (" device_id" if with_artifacts else "")) if args.action == "read" else None
        out = history(path, args.limit, args.cursor)
        if detail is not None:
            detail["session_id"] = str(detail["session_id"])
            if with_artifacts:
                device = lingxi_artifacts.device_access(detail)
                detail.pop("device_id", None)
                if device is not None:
                    detail["device_access"] = device
                lingxi_artifacts.add_deliveries(out["groups"], detail["session_id"], device)
            out["session"] = detail
            if not args.json:
                project_names = resolve_project_names([detail])
                tag = format_session_tag(detail, project_names)
                parts = [f"会话: {_session_display_title(detail, 'session_title')}", f"ID: {detail['session_id']}"]
                if tag:
                    parts.append(f"类型: {tag.strip('[]')}")
                if with_artifacts and device is not None:
                    parts.append(f"设备: {lingxi_artifacts.DEVICE_LABELS[device]}")
                for key, label in (("execution_status", "执行状态"),
                                   ("status", "状态")):
                    if detail.get(key) not in (None, ""):
                        parts.append(f"{label}: {detail[key]}")
                updated = format_ts(detail.get("update_time") or detail.get("create_time"))
                if updated:
                    parts.append(f"更新: {updated}")
                print("  ".join(parts))
                if args.raw:
                    print_groups_raw(out["groups"])
                else:
                    print_groups_clean(out["groups"], brief=args.brief, include_tool_errors=args.errors, show_delivery=not with_artifacts)
                if with_artifacts:
                    lingxi_artifacts.print_deliveries(out["groups"])
        else:
            out["session_id"] = args.session_id
            groups = out.pop("groups")
            events = []
            for group in groups:
                for event in group["events"]:
                    event["group_id"] = str(event.get("group_id") or group["group_id"])
                    events.append(event)
            out["events"] = events
            if not args.json:
                if args.raw:
                    print_groups_raw(groups)
                else:
                    print_groups_clean(groups, brief=args.brief, include_tool_errors=args.errors)
    if args.json:
        json_output(out)
    elif out.get("next_cursor"):
        print("next_cursor=" + out["next_cursor"])
