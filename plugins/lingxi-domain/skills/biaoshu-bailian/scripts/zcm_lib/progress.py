"""Progress and display formatting helpers."""


def format_seconds(value):
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        return None
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    remain = seconds % 60
    if minutes < 60:
        return f"{minutes}分{remain}秒" if remain else f"{minutes}分钟"
    hours = minutes // 60
    minutes = minutes % 60
    if hours >= 24:
        days = hours // 24
        hours = hours % 24
        return f"{days}天{hours}小时" if hours else f"{days}天"
    return f"{hours}小时{minutes}分钟" if minutes else f"{hours}小时"


def format_bytes(value):
    try:
        size = int(value)
    except (TypeError, ValueError):
        return "未知大小"
    units = ["B", "KB", "MB", "GB"]
    n = float(size)
    for unit in units:
        if n < 1024 or unit == units[-1]:
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{size}B"


def format_progress_line(prog, status=None, *, include_job_id=None, service=None, phase=None):
    """Convert an Open API progress snapshot into one WorkBuddy-friendly line."""
    prog = prog or {}
    pct = prog.get("percent")
    raw_stage = str(prog.get("stage") or "")
    raw_label = str(prog.get("stage_label") or raw_stage or "处理中")

    def _normalize_template_text(text):
        if not text:
            return text
        return (
            str(text)
            .replace("填充制式模板", "抽取制式模板")
            .replace("正在填充模板", "正在抽取制式模板")
            .replace("填充模板", "抽取制式模板")
        )

    # Older servers use several labels for this task. Keep source evidence untouched.
    def _progress_text(text):
        text = _normalize_template_text(text)
        if service == "compliance" and text:
            for legacy in ("标书合规性审查", "标书合规审查", "标书合规检查", "标书审查", "合规审查", "合规检查"):
                text = text.replace(legacy, "废标项检查")
            text = text.replace("创建合规任务", "创建废标项检查任务")
        return text

    label = {"select": "选包", "requirements": "提取需求", "outline": "生成大纲",
             "content": "生成正文", "export": "导出 Word", "finalizing": "汇总",
             "queued": "排队"}.get(raw_label, _progress_text(raw_label))
    if raw_stage in {"template", "templates"} or raw_label in {"template", "templates"}:
        label = "处理制式模板与附件说明" if "附件" in raw_label + str(prog.get("message") or "") else "抽取制式模板"
    message = _progress_text(prog.get("message") or "")
    if service == "compliance":
        if label in ("checking", "废标项检查", "废标项检查中"):
            label = "检查投标文件"
        elif label == "queuing":
            label = "排队"
        if message in ("废标项检查", "废标项检查中"):
            message = ""
    if raw_stage == "enterprise_knowledge" or ("企业资料" in message and "填" in message and "未" not in message):
        label = "填入企业资料"
    current = prog.get("current_step")
    total = prog.get("total_steps")
    unit = prog.get("unit_label") or "项"
    current_label = prog.get("current_step_label") or ""

    stage_meta = []
    if pct is not None:
        stage_meta.append(f"{pct}%")
    if raw_stage == "export" and isinstance(prog.get("sub_percent"), (float, int)):
        stage_meta.append(f"导出进度 {prog['sub_percent']}%")
    completion = prog.get("content_completion") or {}
    if prog.get("processing_step") and total and raw_stage == "templates":
        stage_meta.append(f"正在处理第 {prog['processing_step']}/{total} 项")
    elif prog.get("preview_ahead"):
        stage_meta.append(f"正文已保存 {prog['completed_count']}/{total} 节")
        if prog.get("failed_count"):
            stage_meta.append(f"失败 {prog['failed_count']} 节")
        if prog.get("blocked_count"):
            stage_meta.append(f"待补资料 {prog['blocked_count']} 节")
        current_label = message = ""
    elif raw_stage in ("template", "templates") and total is not None and current is not None:
        stage_meta.append(f"已处理 {current}/{total} 项")
    elif raw_stage in ("", "content") and prog.get("completed_count") is not None and total is not None:
        stage_meta.append(f"正文已完成 {prog['completed_count']}/{total} 节，正在写 {prog.get('running_count', 0)} 节，"
                          f"待处理 {prog.get('pending_count', 0)} 节，失败 {prog.get('failed_count', 0)} 节")
        if prog.get("blocked_count"):
            stage_meta.append(f"待补资料 {prog['blocked_count']} 节")
        message = ""
        if not prog.get("running_count") or not str(prog.get("message") or "").startswith("正在写"):
            current_label = ""
    elif current is not None and total is not None:
        stage_meta.append(f"{current}/{total} {unit}")

    stage = f"已进入「{label}」阶段"
    if stage_meta:
        stage += f"（{'，'.join(stage_meta)}）"

    task = {
        "interpretation": "招标解读", "compliance": "废标项检查", "bid_duplicate": "标书查重",
        "business_bid": "商务标制作", "bid_document": "标书制作",
    }.get(service, "任务")
    task = {"packages": "识别分包", "continue_generate": "补齐标书"}.get(phase, task)
    if status == "succeeded":
        tail = "正在核对交付内容" if service in ("business_bid", "bid_document") and phase != "packages" else "正在获取结果"
        return f"阶段完成：{task}已结束，{tail}。"
    if status in ("failed", "canceled"):
        return f"{task}已停止。"
    head = task + ("正在排队" if status == "queued" else "进行中")
    parts = [head]
    if prog:
        parts.append(stage)
    if completion.get("total") and completion.get("generated") is not None:
        parts.append(f"正文已保存 {completion['generated']}/{completion['total']} 节")
    if message and message != label:
        parts.append(str(message))
    if current_label:
        parts.append(f"当前{unit}目「{current_label}」" if unit == "项" else f"当前章节「{current_label}」")
    elapsed = format_seconds(prog.get("elapsed_seconds"))
    remaining = format_seconds(prog.get("estimated_remaining_seconds"))
    if elapsed:
        parts.append(f"已用 {elapsed}")
    stage_remaining = format_seconds(prog.get("stage_remaining_seconds"))
    making_bid = service == "bid_document" and phase in ("generate", "continue_generate")
    if stage_remaining and stage_remaining != "0s" and not prog.get("preview_ahead"):
        parts.append(f"本阶段预计还需约 {stage_remaining}")
    elif remaining and remaining != "0s" and not making_bid:
        parts.append(f"预计还需约 {remaining}")
    parts.append("我会继续跟踪进度")
    return "进度更新：" + "。".join(parts) + "。"


class Milestones:
    """Keep polling and saving previews even when chat output is throttled."""

    def __init__(self, heartbeat=60, step=10):
        self.heartbeat = max(1, heartbeat)
        self.step = max(1, step)
        self.last_time = float("-inf")
        self.last_stage = self.last_pct = None
        self.pending = {}

    def due(self, status, progress, now, previews, emit):
        stage = (status, progress.get("stage") or progress.get("stage_label"),
                 progress.get("agent_stage"), progress.get("failed_count") or 0,
                 progress.get("blocked_count") or 0)
        pct = progress.get("percent")
        if progress.get("stage") == "export" and isinstance(progress.get("sub_percent"), (int, float)):
            pct = progress["sub_percent"]
        if not isinstance(pct, (float, int)):
            done, total = progress.get("completed_count"), progress.get("total_steps")
            pct = 100 * done / total if type(done) is int and type(total) is int and total > 0 else None
        outline = False
        for line in previews:
            if line.startswith("目录已生成"):
                self.pending.clear()
                outline = True
            key = "excerpt" if line.startswith("已保存《") else "path" if "完整目录和已保存内容见" in line else "notice"
            self.pending[key] = line
        if (outline or stage != self.last_stage or now - self.last_time >= self.heartbeat
                or (pct is not None and (self.last_pct is None or pct >= self.last_pct + self.step))):
            self.last_stage, self.last_time, self.last_pct = stage, now, pct
            for line in self.pending.values():
                emit(line)
            self.pending.clear()
            return True
        return False
