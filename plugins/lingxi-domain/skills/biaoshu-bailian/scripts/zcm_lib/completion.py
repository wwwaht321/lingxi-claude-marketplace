"""Whole-document completion, independent of per-attempt template progress."""

MATERIALS = (("templates", "制式模板"), ("attachments", "附件说明"))
COUNT_KEYS = tuple(prefix + kind for kind, _ in MATERIALS for prefix in ("pending_", "total_"))
BALANCE_REASONS = ("insufficient_balance", "insufficient_points", "words_exhausted")


def count(value):
    return value if type(value) is int and value >= 0 else None


def body_counts(data):
    info = data.get("completion")
    if not isinstance(info, dict):
        return None, None, None
    done, total, missing = (count(info.get(k)) for k in ("generated", "total", "missing"))
    if total is not None and done is not None and done <= total:
        missing = max(missing or 0, total - done)
    elif total is not None and missing is not None and missing <= total:
        done = total - missing
    return done, total, missing


def tracks_descriptions(data):
    # Older exports report only manual proof documents in pending_attachments.
    return (count(data.get("pending_templates")) is not None
            or count(data.get("total_attachments")) is not None
            or (data.get("continue_available") is True and data.get("partial") is not False
                and not body_counts(data)[2]))


def unfinished(data):
    parts = []
    if body_counts(data)[2]:
        parts.append("正文")
    for kind, label in MATERIALS:
        if count(data.get("pending_" + kind)) and (kind == "templates" or tracks_descriptions(data)):
            parts.append(label)
    return parts


def is_partial(data):
    return data.get("partial") is True or bool(unfinished(data))


def material_lines(data):
    lines = []
    for kind, label in MATERIALS:
        pending = count(data.get("pending_" + kind))
        total = count(data.get("total_" + kind))
        if pending is None:
            continue
        if kind == "attachments" and not tracks_descriptions(data):
            if pending:
                lines.append(f"另有 {pending} 项附件待核对，请搜索“附件待提供”并核实适用材料")
        elif total and pending <= total:
            line = f"{label}已完成 {total-pending}/{total} 项"
            lines.append(line + (f"，还剩 {pending} 项" if pending else ""))
        elif pending:
            lines.append(f"还有 {pending} 项{label}未完成")
    return lines


def completion_lines(data):
    done, total, missing = body_counts(data)
    lines = []
    if total and done is not None and done <= total and done + missing == total:
        line = f"正文已生成 {done}/{total} 节" if missing else f"正文已完成 {done}/{total} 节"
        lines.append(line + (f"，缺少 {missing} 节" if missing else ""))
    elif missing:
        lines.append(f"正文缺少 {missing} 节")
    lines.extend(material_lines(data))
    return lines


def batch_lines(summary):
    if not isinstance(summary, dict):
        return
    for kind, label in MATERIALS:
        part = summary if kind == "templates" else summary.get(kind)
        if not isinstance(part, dict):
            continue
        done, total = count(part.get("filled")), count(part.get("total"))
        if total and done is not None and done <= total:
            verb = "已填入" if kind == "templates" else "已完成"
            remaining = f"，还剩 {total-done} 项" if done < total else ""
            yield kind, f"本批{label}{verb} {done}/{total} 项{remaining}。"


def delivery_fields(data):
    fields = {k: data[k] for k in COUNT_KEYS if count(data.get(k)) is not None}
    if isinstance(data.get("completion"), dict):
        fields["completion"] = data["completion"]
    if isinstance(data.get("continue_available"), bool):
        fields["continue_available"] = data["continue_available"]
    if data.get("stop_reason") and is_partial(data):
        fields["stop_reason"] = data["stop_reason"]
    fields["partial"] = is_partial(data)
    return fields


def with_status_counts(data, status):
    """Fill omitted display fields from the same completed job, never grant permission."""
    for key in ("project_id", "outline_id"):
        if status.get(key) is not None and data.get(key) is not None and str(status[key]) != str(data[key]):
            raise SystemExit("下载结果与原项目或目录不符，请核对原任务。")
    if status.get("status") != "succeeded":
        return data
    if data.get("partial") is False and is_partial(status):
        return data
    fallback = delivery_fields(status)
    fallback.pop("continue_available", None)
    if "partial" not in data and "pending_templates" in data and "pending_attachments" in data:
        fallback.pop("partial", None)
    merged = {**fallback, **data}
    if not is_partial(merged):
        merged.pop("stop_reason", None)
    return merged
