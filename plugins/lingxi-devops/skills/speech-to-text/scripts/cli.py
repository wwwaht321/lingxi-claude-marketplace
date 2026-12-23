#!/usr/bin/env python3
"""speech-to-text CLI — 录音/视频音轨转文本（任务式 ASR 接口）。

用法（SKILL_PATH_BASH 由宿主注入，值为包含 speech-to-text 子目录的技能根目录）：

    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --file meeting.wav
    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --file talk.mp4 --speaker --timestamp
    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --file talk.mp4 --no-speaker --no-timestamp
    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --file talk.mkv --audio-track 1
    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --url https://example.com/a.m4a
    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --file meeting.wav --no-wait
    python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" query --task-id 11837663019532317

本地文件先走预处理管线：读取时长（>5 小时直接拒绝）；超过大小上限或格式
不受支持时转码为 m4a（AAC 64k/16kHz/单声道，不覆盖原文件）；视频用 ffprobe
校验时长并抽取音轨，多音轨必须带 --audio-track <index> 指定（未指定时报
MultiAudioTrack 错误，stderr 输出 audio_tracks 清单）。

**音频时长上报**：提交时必带 `audio_duration_ms`（毫秒）表单字段，供服务端预校验/
预分配。本地文件由预处理管线保证读出时长：读不出的格式（无头/流式容器等）先转成
m4a（码率 min(64 kbps, 原码率)）再读；公网 URL 则用 ffprobe 直接读容器头。
两类都读不出时**直接报错**，不猜测、不发 0。裸音频（.raw/.pcm）明确不支持。

**产物落盘（工程化输出）**：transcribe/query 到达 succeeded 终态时，完整
结果 JSON 与 Markdown 转写稿直接落盘（目录优先级：--output-dir >
环境变量 WORKSPACE_DIR > 当前工作目录），
命名：<源文件名>_转写结果.json / <源文件名>_转写.md（重名追加 -2/-3，不覆盖）。
**源文件名主干 = 原始音视频文件名**，优先级：--name > --file/--url 文件名主干
> 任务索引（transcribe 会把 task_id → 主干记到输出目录的隐藏索引文件，
供后续 query 恢复原名）> task_id > asr_result。
**分段转写**（长音视频切成多个音频分别提交）用 --name <原文件名> --segment <n>，
产物为 <原文件名>_转写_分段<n>.md / <原文件名>_转写结果_分段<n>.json；
多个分段不要用 part1/chunk2 这类临时名，也不要让产物名退化成任务号。
stdout 只回**精简摘要**（task_id/status/时长/语种/字数/说话人数/文本预览 +
转写稿路径），不回传 text 全文与 segments —— 避免长转写文本进入模型上下文
（token 成本高且易出错），模型基于摘要与转写稿路径继续工作。
完整 JSON 也同时落盘（存档/后续处理用），但其路径不回传，模型对 JSON 的
存储位置无感知。

**分句合并（可读性）**：上游按语义/整句分句，会话录音会产出大量「嗯。」「不是。」
这类碎句，逐句一行可读性差。渲染时按「同说话人 + 停顿 < --merge-gap（缺省 2000ms）」
把连续分句合并成段落（只在分句边界切分，不会截断半句；单段上限 400 字）；
`--merge-gap 0` 可关闭，保留上游逐句。合并只影响 Markdown 呈现，原始 segments
仍完整落盘 JSON。

**说话人区分（--speaker / --no-speaker）**：缺省自适应——≥2 人渲染「说话人 N」前缀，
单人录音不渲染（标「说话人 1」无意义）。`--no-speaker` 强制不输出说话人标记
（多说话人时不区分；此时按停顿合并，说话人切换不再切段）；`--speaker` 强制渲染。
**时间戳（--timestamp / --no-timestamp）**：缺省有 segments 就渲染 `[hh:mm:ss]`，
`--no-timestamp` 关闭（默认不关闭）；`--timestamp` 强制渲染。
**两者都只是 Markdown 呈现开关**：提交参数与落盘 JSON 均不受影响。

**空行分段（渲染正确性）**：段落之间空一行（`PARAGRAPH_SEP`）。Markdown 的换行是
「软换行」——只有单换行时相邻行会被并进同一个段落，渲染出来糊成一整块没有分段感；
必须用空行才能分成真正的段落。

**会议纪要**：不在本 CLI 内生成。需要会议纪要时，由模型读取落盘的转写稿
（`<源文件名>_转写.md`）后自行整理输出。

输出为单行 JSON：{"ok": true, "data": {...}, "summary": {...}, "outputs": {"transcript_md": "..."}} 或
{"ok": false, "error": "...", "status_code": n, "result": "...", "retryable": bool}。
transcribe 成功时另附 duration_seconds / converted（视频另有 audio_tracks）。
退出码：0 成功（含 status=failed 的业务终态），1 调用失败。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from typing import Optional

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asr_client  # noqa: E402


def _emit(ok: bool, **fields) -> int:
    payload = {"ok": ok}
    payload.update(fields)
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if ok else 1


def _fail(exc: Exception) -> int:
    """把异常归一为单行 JSON 错误。

    - ASRError：透传 status_code / result / hint / retryable，有 task_id 时单独输出
      （模型可直接拿它调 query，不必从中文文案里抠数字）。
    - requests 网络异常：**可重试**（连接中断/读超时/代理抖动的典型场景），
      不能用兵底分支的 retryable=False。
    """
    if isinstance(exc, asr_client.ASRError):
        fields = {
            "error": str(exc),
            "status_code": exc.status_code,
            "result": exc.result,
            "hint": exc.hint,
            "retryable": exc.retryable,
        }
        if exc.task_id:
            fields["task_id"] = exc.task_id
        return _emit(False, **fields)
    if isinstance(exc, requests.RequestException):
        return _emit(
            False,
            error=f"{type(exc).__name__}: {exc}",
            hint="网络异常属可重试；可稍后重试，或确认代理与服务地址可达",
            retryable=True,
        )
    return _emit(False, error=f"{type(exc).__name__}: {exc}", retryable=False)


def _event(payload: dict) -> None:
    """把结构化事件写到 stderr（stdout 留给单行 JSON 契约）。"""
    print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)


def _report_ffmpeg() -> None:
    """确保 ffmpeg/ffprobe 可用，并把路径汇报到 stderr。

    ffmpeg 是本技能的前置依赖（探时长 / 抽音轨 / 转码）。本地没有时会先从 CDN
    下载，此时先输出「下载开始」「下载成功/失败」两条事件（不报进度），再输出最终
    路径；路径一并给出，便于后续步骤直接复用同一个 ffmpeg。
    """
    ffmpeg, ffprobe, source = asr_client.resolve_ffmpeg(on_event=_event)
    _event({"event": "ffmpeg_path", "ffmpeg": ffmpeg, "ffprobe": ffprobe, "source": source})


def _resolve_input(args):
    """把 --file / --url 归一为 (submit 参数, cleanup, meta)。

    本地文件走 asr_client.prepare_audio 预处理管线（时长>5h 拒绝；时长读不出、
    超大小或不支持格式则转 m4a（码率 min(64kbps, 原码率)）后再读；视频抽音轨，
    多音轨必须 --audio-track 指定，未指定报 MultiAudioTrack）；URL 直接用 ffprobe 读容器头取
    时长（audio_duration_ms 必填，读不出即报错）。cleanup 用于删除临时产物。
    """
    if args.url:
        duration = asr_client.probe_remote_duration(args.url)
        if duration is None:
            raise asr_client.ASRError(
                f"无法读取远端音频时长：{args.url}",
                hint=(
                    "audio_duration_ms 为提交必填字段；请确认该 URL 可公网访问，"
                    "或改用 --file 提交本地文件（本地会先转码再读时长）"
                ),
            )
        return (
            {"audio_url": args.url, "format": args.format or ""},
            None,
            {"duration_seconds": duration},
        )

    prepared = asr_client.prepare_audio(
        args.file,
        format=args.format or "",
        audio_track=getattr(args, "audio_track", None),
        on_event=_event,
    )
    params = {"audio_path": prepared["audio_path"], "format": prepared["format"]}
    return params, prepared.get("cleanup"), prepared


def _duration_ms(meta) -> "int | None":
    """把预处理/远端探测得到的 duration_seconds 换算成毫秒。

    正常情况下不会返回 None：prepare_audio 保证本地文件时长可读，URL 路径在
    probe_remote_duration 失败时已先行报错。仍返回 None 时由 submit_task 拦截
    （audio_duration_ms 必填）。
    """
    seconds = (meta or {}).get("duration_seconds")
    if seconds is None:
        return None
    try:
        ms = int(round(float(seconds) * 1000))
    except (TypeError, ValueError):
        return None
    return ms if ms > 0 else None


# 上游按「语义/整句」分句，会话录音夹带大量「嗯。」「不是。」这类碎句，逐句一行可读性差。
# 合并规则：同说话人 + 停顿短 → 并成一段；只在分句边界切分，不会把句子拦腰截断。
MERGE_GAP_MS = 2000    # 同说话人且停顿小于该毫秒数 → 合并（0 表示不合并，保留上游逐句）
MERGE_MAX_CHARS = 400  # 合并后单段字数上限，避免长独白变成一大块
# 段落分隔符：Markdown 里必须空行分段。单换行是「软换行」，相邻非空行会被渲染器
# 合并进同一个段落（转写稿就此糊成一大坨），空行才是真正的段落切分。
PARAGRAPH_SEP = "\n\n"


def _needs_space(left: str, right: str) -> bool:
    """判断合并两段文本时是否需要补一个空格。

    中文之间直接拼；拉丁文/数字相邻时补空格，否则合并会得到
    “Hello world”→“Helloworld”。只在 ASCII 字母数字与 ASCII 字母数字之间、
    以及 CJK↔拉丁 边界处理（只对 ASCII 判断，不引入额外依赖）。
    """
    if not left or not right:
        return False
    a, b = left[-1], right[0]
    if a.isspace() or b.isspace():
        return False
    ascii_a = a.isascii() and (a.isalnum() or a in ".,;:!?)]}'\"")
    ascii_b = b.isascii() and (b.isalnum() or b in "([{'\"")
    return ascii_a and ascii_b


def _merge_segments(
    segments,
    *,
    gap_ms: int = MERGE_GAP_MS,
    max_chars: int = MERGE_MAX_CHARS,
) -> list[dict]:
    """把「同一说话人 + 停顿较短」的连续分句合并为段落。

    gap_ms <= 0 时不合并；合并只发生在分句边界（上游每个分句都是完整句子，
    所以不会截断半句）。原始 segments 不变，仍完整落盘 JSON 供追溯。
    相邻文本两侧都是 ASCII 字母数字时补空格，避免拉丁文粘连。
    """
    merged: list[dict] = []
    cur = None
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        try:
            start = int(seg.get("start_time_ms") or 0)
        except (TypeError, ValueError):
            start = 0
        try:
            end = int(seg.get("end_time_ms") or start)
        except (TypeError, ValueError):
            end = start
        speaker_id = str(seg.get("speaker_id", ""))
        # 时间轴回退/重叠时（start < 上一段 end）差值可能为负，不能被当成「停顿短」
        # 无条件合并；先把间隔归一为非负。
        gap = max(0, start - cur["end_time_ms"]) if cur is not None else 0
        if (
            cur is not None
            and gap_ms > 0
            and cur["speaker_id"] == speaker_id
            and gap < gap_ms
            and len(cur["text"]) + len(text) <= max_chars
        ):
            if _needs_space(cur["text"], text):
                cur["text"] += " "
            cur["text"] += text
            # end 只向前推进，防止乱序数据把终点拉回去
            cur["end_time_ms"] = max(cur["end_time_ms"], end)
            continue
        cur = {
            "speaker_id": speaker_id,
            "start_time_ms": start,
            "end_time_ms": end,
            "text": text,
        }
        merged.append(cur)
    return merged


def _render_segments(data, *, speaker: bool, timestamp: bool, merge_gap_ms: int = MERGE_GAP_MS) -> str:
    """按 segments 渲染可读文本：`说话人 N [hh:mm:ss] 文本`（先合并碎段，再逐段一段）。

    段落之间用空行分隔（PARAGRAPH_SEP）：Markdown 只认空行分段，单换行会被渲染器
    当作软换行合并成一个段落，转写稿在渲染后会糊成一整块。

    speaker=False（--no-speaker）时抹掉说话人字段再合并：否则说话人切换仍会把段落
    切断，而切分点在输出里又看不见，读起来会莫名其妙地断行。
    """
    raw = data.get("segments") or []
    if not speaker:
        raw = [dict(seg, speaker_id="") for seg in raw]
    segments = _merge_segments(raw, gap_ms=merge_gap_ms)
    paragraphs = []
    for seg in segments:
        parts = []
        if speaker and str(seg.get("speaker_id", "")) != "":
            parts.append(f"说话人 {seg['speaker_id']}")
        if timestamp:
            try:
                start = float(seg.get("start_time_ms") or 0.0) / 1000.0
                parts.append(f"[{asr_client.format_timestamp(start)}]")
            except (TypeError, ValueError):
                pass
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        parts.append(text)
        paragraphs.append(" ".join(parts) if len(parts) > 1 else text)
    return PARAGRAPH_SEP.join(paragraphs)


# ── 产物落盘（工程化输出，不经模型转写）─────────────────────────────

PREVIEW_CHARS = 80  # stdout 摘要里的文本预览长度

# transcribe 会把 task_id → 产物名主干记到输出目录的隐藏索引文件，
# 供后续 query（只有 task_id、没有源文件名）恢复出「原文件名_转写.md」的命名。
TASK_INDEX_NAME = ".speech-to-text-tasks.json"

# 分段转写：编号追加在 _转写 之后（<原文件名>_转写_分段1.md）
SEGMENT_INFIX = "_分段"


def _sanitize_stem(name: str) -> str:
    """把文件名主干清洗为安全字符集（去除路径分隔符与非法字符）。"""
    return re.sub(r'[\\/:*?"<>|\s]+', "_", (name or "").strip()).strip("._")


def _task_index_path(args) -> str:
    """任务索引文件路径（与产物同目录，便于同一会话跨轮次复用）。"""
    return os.path.join(_output_dir(args), TASK_INDEX_NAME)


def _record_task(args, task_id: str, stem: str, segment) -> None:
    """记录 task_id → (主干, 分段号)，供后续 query 恢复产物命名。

    索引只影响「文件名好不好看」，读写失败一律静默忽略，不影响主流程。
    """
    task_id = str(task_id or "").strip()
    if not task_id or not stem:
        return
    path = _task_index_path(args)
    try:
        with open(path, encoding="utf-8") as fh:
            index = json.load(fh)
        if not isinstance(index, dict):
            index = {}
    except (OSError, ValueError):
        index = {}
    index[task_id] = {
        "stem": stem,
        "segment": segment,
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(index, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _lookup_task(args, task_id: str) -> tuple[str, Optional[int]]:
    """按 task_id 查回 (主干, 分段号)；查不到返回 ("", None)。"""
    task_id = str(task_id or "").strip()
    if not task_id:
        return "", None
    try:
        with open(_task_index_path(args), encoding="utf-8") as fh:
            index = json.load(fh)
        entry = index.get(task_id) if isinstance(index, dict) else None
    except (OSError, ValueError):
        return "", None
    if not isinstance(entry, dict):
        return "", None
    stem = _sanitize_stem(str(entry.get("stem") or ""))
    segment = entry.get("segment")
    return stem, (int(segment) if isinstance(segment, int) and segment > 0 else None)


def _source_stem(args) -> str:
    """产物文件名主干（不含扩展名、不含分段编号）。

    优先级：--name > 源文件名（--file/--url 去扩展名）> 任务索引（按 task_id 恢复
    原文件名）> task_id > asr_result。分段编号由 _segment 另行拼接。
    """
    name = _sanitize_stem(getattr(args, "name", "") or "")
    if name:
        return name
    if getattr(args, "file", None):
        stem = os.path.splitext(os.path.basename(args.file))[0]
    elif getattr(args, "url", None):
        import urllib.parse

        stem = os.path.splitext(os.path.basename(urllib.parse.urlparse(args.url).path))[0]
    else:
        stem = ""
    stem = _sanitize_stem(stem)
    if stem:
        return stem
    # query 只有 task_id、拿不到源文件名时，从 transcribe 的记账里恢复原名
    recorded, _segment = _lookup_task(args, getattr(args, "task_id", ""))
    return recorded or getattr(args, "task_id", "") or "asr_result"


def _segment(args) -> Optional[int]:
    """分段序号：显式 --segment 优先，否则沿用任务索引里记录的值。"""
    seg = getattr(args, "segment", None)
    if seg is not None:
        if int(seg) < 1:
            raise asr_client.ASRError("--segment 必须为正整数（从 1 开始）")
        return int(seg)
    _stem, recorded = _lookup_task(args, getattr(args, "task_id", ""))
    return recorded


def _segment_tag(segment: Optional[int]) -> str:
    """分段编号后缀：<原文件名>_转写_分段1.md 里的 `_分段1`。"""
    return f"{SEGMENT_INFIX}{segment}" if segment else ""


def _output_dir(args) -> str:
    """产物落盘目录：--output-dir > 环境变量 WORKSPACE_DIR > 当前工作目录。

    不跟随源文件位置；WORKSPACE_DIR 由宿主注入，指向用户工作区。
    """
    out = (
        getattr(args, "output_dir", None)
        or os.environ.get("WORKSPACE_DIR", "").strip()
        or os.getcwd()
    )
    os.makedirs(out, exist_ok=True)
    return out


def _unique_path(path: str) -> str:
    """重名时追加 -2/-3 序号，不覆盖已有文件。"""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    for n in range(2, 100):
        candidate = f"{stem}-{n}{ext}"
        if not os.path.exists(candidate):
            return candidate
    return f"{stem}-{int(datetime.datetime.now().timestamp())}{ext}"


def _render_transcript_md(
    data: dict,
    stem: str,
    *,
    segment: Optional[int] = None,
    speaker: bool = False,
    no_speaker: bool = False,
    timestamp: bool = False,
    no_timestamp: bool = False,
    merge_gap_ms: int = MERGE_GAP_MS,
) -> str:
    """工程化渲染「转写结果」Markdown 转写稿。

    缺省自适应：**只有 2 人及以上才渲染说话人前缀**（单人录音标「说话人 1」无意义，
    直接给时间戳即可）；有 segments 就渲染时间戳；speaker/timestamp 参数可强制开启
    （无对应数据时自然忽略）；**no_speaker / no_timestamp 强制关闭对应项**，
    优先级高于 speaker/timestamp 与自适应。
    以上开关只影响 Markdown 呈现，落盘 JSON / 提交参数均不受影响。
    """
    segments = data.get("segments") or []
    speakers = sorted({str(s.get("speaker_id")) for s in segments if str(s.get("speaker_id", "")) != ""})
    has_segments = bool(segments)
    render_speaker = (speaker or len(speakers) >= 2) and not no_speaker
    render_timestamp = (timestamp or has_segments) and not no_timestamp
    duration = data.get("duration_seconds")
    duration_str = (
        asr_client.format_timestamp(float(duration)) if isinstance(duration, (int, float)) else "未知"
    )
    now = datetime.datetime.now().strftime("%Y/%m/%d %H:%M")
    speaker_str = f"开启（{len(speakers)} 人）" if render_speaker else "关闭"
    subtitle = (
        f"> 音频时长：{duration_str} ｜ 转写时间：{now} ｜ "
        f"说话人区分：{speaker_str} ｜ "
        f"时间戳：{'保留' if render_timestamp else '不保留'}"
    )
    body = _render_segments(
        data, speaker=render_speaker, timestamp=render_timestamp, merge_gap_ms=merge_gap_ms
    )
    if not body.strip():
        # 无 segments（旧服务端）时回落全篇 text，保证产物可用
        body = (str(data.get("text") or "").strip() or "_本录音无有效语音内容（静音或纯音乐）。_")
    title = f"# 《{stem}》转写结果" + (f"（分段 {segment}）" if segment else "")
    return f"{title}\n\n{subtitle}\n\n{body}\n"


def _finalize_summary(data: dict) -> dict:
    """stdout 摘要：字数/分段数/说话人数/文本预览（未 succeeded 时不含预览）。"""
    text = str(data.get("text") or "")
    segments = data.get("segments") or []
    speakers = sorted({str(s.get("speaker_id")) for s in segments if str(s.get("speaker_id", "")) != ""})
    summary = {
        "char_count": len(text),
        "segment_count": len(segments),
        "speaker_count": len(speakers),
        "text_preview": text[:PREVIEW_CHARS] + ("…" if len(text) > PREVIEW_CHARS else ""),
    }
    if str(data.get("status")) != "succeeded":
        summary.pop("text_preview", None)
    return summary


def _finalize_outputs(
    data: dict,
    args,
    source_stem: str,
    *,
    segment: Optional[int] = None,
    speaker: bool,
    no_speaker: bool = False,
    timestamp: bool,
    no_timestamp: bool = False,
) -> tuple[dict, dict]:
    """succeeded 终态：完整结果落盘 JSON + Markdown 转写稿。

    命名：<原文件名>_转写.md / <原文件名>_转写结果.json；分段转写时编号追加在
    主干之后（<原文件名>_转写_分段1.md），保证多段产物同名同序、可拼接辨认。
    返回 (summary, outputs)；非 succeeded 终态返回 (轻摘要, {})。
    stdout 不回传 text/segments 全文，避免长文本进入模型上下文。
    """
    summary = _finalize_summary(data)
    if str(data.get("status")) != "succeeded":
        return summary, {}
    tag = _segment_tag(segment)
    out_dir = _output_dir(args)
    json_path = _unique_path(os.path.join(out_dir, f"{source_stem}_转写结果{tag}.json"))
    md_path = _unique_path(os.path.join(out_dir, f"{source_stem}_转写{tag}.md"))
    # 显式 newline="\n"：Windows 上 open(..., "w") 默认会把 \n 转成 CRLF，
    # 而模型编辑产物时用 LF 做多行匹配，行尾不一致会导致「未找到」。
    with open(json_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    md_text = _render_transcript_md(
        data,
        source_stem,
        segment=segment,
        speaker=speaker,
        no_speaker=no_speaker,
        timestamp=timestamp,
        no_timestamp=no_timestamp,
        merge_gap_ms=getattr(args, "merge_gap", MERGE_GAP_MS),
    )
    with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(md_text)
    # 只回传转写稿路径：JSON 仅作为存档落盘，模型对其位置无感知
    return summary, {"transcript_md": md_path}


def _slim_data(data: dict) -> dict:
    """stdout 回传的瘦身 data：剔除 text/segments 全文（已落盘）。"""
    slim = {k: v for k, v in data.items() if k not in ("text", "segments")}
    return slim


def _cmd_transcribe(args) -> int:
    _report_ffmpeg()
    # 提前解析产物命名（--name 优先级最高；--segment 非法则立刻报错，不发请求）
    stem, segment = _source_stem(args), _segment(args)
    params, cleanup, meta = _resolve_input(args)

    def progress(status, remaining):
        _event(
            {
                "event": "poll",
                "status": status,
                "remaining_seconds": round(remaining, 1),
            }
        )

    def submitted(task_id):
        # 提交成功就立刻把任务号写到 stderr：后续步骤（如轮询）若因宿主
        # 超时被杀，调用方仍能拿着它调 query 继续取结果。
        _event({"event": "submitted", "task_id": task_id})

    try:
        data = asr_client.transcribe(
            audio_path=params.get("audio_path"),
            audio_url=params.get("audio_url"),
            format=params["format"],
            audio_duration_ms=_duration_ms(meta),
            poll_interval=args.interval,
            timeout=args.timeout,
            on_progress=progress if not args.quiet else None,
            on_submitted=submitted,
            wait=not getattr(args, "no_wait", False),
        )
    finally:
        if cleanup:
            cleanup()

    extra = {}
    if meta:
        extra["duration_seconds"] = meta.get("duration_seconds")
        extra["converted"] = meta.get("converted", False)
        if "audio_tracks" in meta:
            extra["audio_tracks"] = meta["audio_tracks"]
        # 预处理管线量得的时长写入 data，供 Markdown 副标题与落盘 JSON 使用
        if meta.get("duration_seconds") is not None:
            data.setdefault("duration_seconds", meta["duration_seconds"])
    # 完整结果落盘（JSON + Markdown 转写稿），stdout 只回摘要，不进长文本
    summary, outputs = _finalize_outputs(
        data, args, stem, segment=segment,
        speaker=getattr(args, "speaker", False),
        no_speaker=getattr(args, "no_speaker", False),
        timestamp=getattr(args, "timestamp", False),
        no_timestamp=getattr(args, "no_timestamp", False),
    )
    # 记下 task_id → 产物主干，供后续 query（只有 task_id）恢复「原文件名_转写.md」
    _record_task(args, data.get("task_id"), stem, segment)
    return _emit(True, data=_slim_data(data), summary=summary, outputs=outputs, **extra)


def _cmd_query(args) -> int:
    def progress(status, remaining):
        _event(
            {
                "event": "poll",
                "status": status,
                "remaining_seconds": round(remaining, 1),
            }
        )

    # 与 transcribe **统一**的等待语义：默认轮询到终态，--no-wait 才只取一次快照。
    # 两步式流程因此只需 transcribe --no-wait → 稍后 query（自动等完），
    # 调用方不必自己写轮询循环。
    if getattr(args, "no_wait", False):
        data = asr_client.query_task(args.task_id)
    else:
        data = asr_client.wait_for_task(
            args.task_id,
            poll_interval=getattr(args, "interval", asr_client.POLL_INTERVAL),
            timeout=getattr(args, "timeout", asr_client.DEFAULT_TIMEOUT),
            on_progress=None if getattr(args, "quiet", False) else progress,
        )
    # query 同样落盘产物（长任务两步式流程的产物出口）
    summary, outputs = _finalize_outputs(
        data,
        args,
        _source_stem(args),
        segment=_segment(args),
        speaker=getattr(args, "speaker", False),
        no_speaker=getattr(args, "no_speaker", False),
        timestamp=getattr(args, "timestamp", False),
        no_timestamp=getattr(args, "no_timestamp", False),
    )
    return _emit(True, data=_slim_data(data), summary=summary, outputs=outputs)


def _add_wait_flags(parser) -> None:
    """注册等待语义相关参数（transcribe/query 共用）。

    统一规则：**默认等到终态**，加 --no-wait 才立即返回（transcribe 只提交、
    query 只取一次当前状态）。两条命令共用同一套声明，避免 help 文案与行为漂移。
    """
    parser.add_argument("--no-wait", action="store_true", dest="no_wait",
                        help="不等待结果：只提交（立即给出 task_id）或只取一次当前状态，后续再查询取结果")
    parser.add_argument("--interval", type=float, default=asr_client.POLL_INTERVAL,
                        help="轮询间隔秒（>=3）")
    parser.add_argument("--timeout", type=float, default=asr_client.DEFAULT_TIMEOUT,
                        help="总预算秒（>=600）")
    parser.add_argument("--quiet", action="store_true",
                        help="不向 stderr 输出轮询进度")


def _add_output_flags(parser) -> None:
    """注册产物命名与渲染相关的参数（transcribe/query 共用）。

    query 不能直接复用 common（它不需要 --file/--url/--format/--audio-track），
    但这些输出参数两边必须一致，否则 help 文案会漂移。
    """
    parser.add_argument("--output-dir", default="", dest="output_dir",
                        help="产物（转写结果 JSON/Markdown）落盘目录；缺省环境变量 WORKSPACE_DIR，未设时用当前工作目录")
    parser.add_argument("--name", default="",
                        help="产物名主干（**原音视频文件名**）；分段转写时传原文件名，缺省取 --file/--url 的文件名")
    parser.add_argument("--segment", type=int, default=None,
                        help="分段序号（从 1 开始）：产物为 <原文件名>_转写_分段<n>.md；缺省沿用 transcribe 时记录的值")
    _add_render_flags(parser)
    parser.add_argument("--merge-gap", type=int, default=MERGE_GAP_MS, dest="merge_gap",
                        help=f"同说话人且停顿小于该毫秒数时合并为一段（缺省 {MERGE_GAP_MS}）；0 表示不合并")


def _add_render_flags(parser) -> None:
    """注册只影响 Markdown 呈现的开关（说话人 / 时间戳），两组各自互斥。

    提交参数与落盘 JSON 均不受影响；transcribe 与 query 共用同一套语义。
    """
    speaker_group = parser.add_mutually_exclusive_group()
    speaker_group.add_argument("--speaker", action="store_true",
                               help="Markdown 转写稿强制渲染说话人前缀（缺省≥2 人自动渲染）")
    speaker_group.add_argument("--no-speaker", action="store_true", dest="no_speaker",
                               help="Markdown 转写稿不输出说话人标记（默认会区分说话人）；只影响转写稿呈现")
    timestamp_group = parser.add_mutually_exclusive_group()
    timestamp_group.add_argument("--timestamp", action="store_true",
                                 help="Markdown 转写稿强制渲染 [hh:mm:ss] 时间戳（缺省有 segments 即自动渲染）")
    timestamp_group.add_argument("--no-timestamp", action="store_true", dest="no_timestamp",
                                 help="Markdown 转写稿不输出 [hh:mm:ss] 时间戳（默认保留）；只影响转写稿呈现")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="speech-to-text", description="录音/视频音轨转文本（任务式 ASR）")
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--format", default="", help="音频格式 mp3/wav/m4a/aac/amr/ogg/spx；缺省按扩展名推断")
    common.add_argument("--audio-track", type=int, default=None, dest="audio_track",
                        help="视频多音轨时选择音轨流序号（见 stderr audio_tracks 清单）；多音轨时必填")
    # 产物命名 + 渲染开关：与 query 共用同一套声明，避免改一处漏一处
    _add_output_flags(common)

    source = common.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", help="本地音频/视频文件路径")
    source.add_argument("--url", help="公网可访问的 http(s) 音频地址")

    p_transcribe = sub.add_parser("transcribe", parents=[common], help="提交并轮询到终态，输出转写结果")
    _add_wait_flags(p_transcribe)
    p_transcribe.set_defaults(func=_cmd_transcribe)

    p_query = sub.add_parser("query", help="凭 task_id 查询状态与结果（默认等到终态，succeeded 时同样落盘产物）")
    p_query.add_argument("--task-id", required=True, help="提交接口返回的灵犀任务号")
    _add_wait_flags(p_query)
    _add_output_flags(p_query)
    p_query.set_defaults(func=_cmd_query)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001 — CLI 边界统一转 JSON 错误
        return _fail(exc)


if __name__ == "__main__":
    raise SystemExit(main())
