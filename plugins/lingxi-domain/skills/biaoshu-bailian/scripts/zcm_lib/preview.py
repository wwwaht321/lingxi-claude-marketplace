"""Optional live preview. A preview failure must never interrupt the actual job."""
import hashlib
import os
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from .reader import render as _render
from pathlib import Path
import tempfile
import time
from urllib.parse import quote

from .safety import public
from .completion import completion_lines, material_lines
from .artifacts import attachment_dir, attachment_path, available, local_link


def preview_filename(ledger, job):
    scope = Path(ledger.path).parent.name
    token = hashlib.sha256((scope + "/" + job).encode()).hexdigest()[:24]
    return f"bid-{token}.html"


class _ReplaceDenied(OSError):
    """The host allows creating files but refuses replacing an existing file."""


def _write(path, text):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(text)
        if Path(tmp).read_text(encoding="utf-8") != text:
            raise OSError("预览写入不完整")
        try:
            os.replace(tmp, path)
        except (PermissionError, FileExistsError) as exc:
            raise _ReplaceDenied() from exc
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _preview_path(ledger, job, saved):
    """Only reuse a path previously recorded for this job, never an arbitrary ledger path."""
    root = Path(ledger.output_dir).absolute()
    name = preview_filename(ledger, job)
    previous = Path(saved.get("preview_path") or "")
    if (previous.parent in (root, root / "attachments")
            and re.fullmatch(re.escape(Path(name).stem) + r"(?:_[0-9]+)?\.html", previous.name)
            and not previous.parent.is_symlink() and previous.parent.is_dir()
            and not previous.is_symlink()):
        return previous
    try:
        return attachment_dir(root) / name
    except (OSError, ValueError):
        return root / name


def _save_preview(ledger, job, saved, path, report, items, summary, active, payload=None, *, from_word=False):
    root = Path(ledger.output_dir).absolute()
    name = Path(preview_filename(ledger, job))
    for folder in dict.fromkeys((path.parent, root)):
        try:
            if folder.is_symlink():
                raise OSError("附件目录不可用")
            html = _render(items, summary, active, payload, _report_href(report, folder / name),
                           from_word=from_word)
            if folder == path.parent and str(path) == saved.get("preview_path") and not path.is_symlink():
                try:
                    _write(path, html)
                    return path
                except _ReplaceDenied:
                    pass  # Keep the last usable version and send a new link.
            for index in range(1, 10001):
                candidate = folder / (name.name if index == 1 else f"{name.stem}_{index}.html")
                if os.path.lexists(candidate):
                    continue
                try:
                    candidate.touch(mode=0o600, exist_ok=False)
                except FileExistsError:
                    continue
                try:
                    try:
                        _write(candidate, html)
                    except _ReplaceDenied:
                        candidate.unlink()
                        with candidate.open("x", encoding="utf-8") as handle:
                            handle.write(html)
                        if candidate.read_text(encoding="utf-8") != html:
                            raise OSError("预览写入不完整")
                    if not available(candidate):
                        raise OSError("目录报告未通过校验")
                    return candidate
                except FileExistsError:
                    continue
                except Exception:
                    candidate.unlink(missing_ok=True)
                    raise
            raise FileExistsError("目录报告文件名已用尽")
        except OSError:
            if folder == root:
                raise


def _linked_report(ledger, task):
    """Match by the actual interpretation -> packages -> generation chain, even on resume."""
    project = task.get("project_id")
    if project is None or not task.get("job_id"):
        return None
    records = ledger.recent(limit=None, project=project)
    packages = {r["job_id"] for r in records if r.get("phase") == "packages"
                and r.get("next_job") == task["job_id"]}
    for record in records:
        if record.get("phase") == "interpretations" and record.get("next_job") in packages:
            for file in record.get("report_done") or ():
                path = Path(file).absolute()
                if path.suffix.lower() == ".html" and path.is_file():
                    return path
    return None


def _report_href(report, path):
    if report:
        try:
            return quote(Path(os.path.relpath(attachment_path(report), path.parent)).as_posix())
        except (OSError, ValueError):
            pass
    return None


def _attr(node, name="val"):
    if node is None:
        return ""
    return next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == name), "")


def _xml_part(package, name, limit=4):
    try:
        part = package.getinfo(name)
    except KeyError:
        return ()
    if part.file_size > limit * 1024 * 1024:
        raise ValueError("文档过大")
    return ET.fromstring(package.read(part))


def _heading_depth(para, styles):
    """Resolve localized/numeric Word styles. TOC entries are not chapter headings."""
    style = _attr(para.find("./{*}pPr/{*}pStyle"))
    level = _attr(para.find("./{*}pPr/{*}outlineLvl"))
    seen = set()
    while style not in seen:
        seen.add(style)
        node = styles.get(style)
        name = _attr(node.find("{*}name")) if node is not None else ""
        if any(re.match(r"^(?:toc|目录)", x, re.I) for x in (style, name)):
            return -1
        if not level and node is not None:
            level = _attr(node.find("./{*}pPr/{*}outlineLvl"))
        if level:
            return int(level)+1 if re.fullmatch("[0-8]", level) else 0
        for value in (style, name):
            match = re.fullmatch(r"(?:heading|标题) *([1-9])", value, re.I)
            if match:
                return int(match[1])
        if node is None:
            break
        style = _attr(node.find("{*}basedOn"))
    return 0


def _word_text(para):
    chars = {"tab": "\t", "br": "\n", "cr": "\n"}
    return "".join((n.text or "") if tag == "t" else chars.get(tag, "")
                   for n in para.iter() for tag in [n.tag.rsplit("}", 1)[-1]]).strip()


def _word_elements(body):
    for node in body:
        if node.tag.endswith("}sdt"):
            content = node.find("{*}sdtContent")
            if content is not None:
                yield from _word_elements(content)
        elif node.tag.endswith(("}p", "}tbl")):
            yield node


def word_outline(word):
    """Read document order, not the TOC cache, API IDs or deduplicated titles."""
    rows = []
    with ZipFile(word) as package:
        body = _xml_part(package, "word/document.xml", 48).find("{*}body")
        styles = {_attr(s, "styleId"): s for s in _xml_part(package, "word/styles.xml")}
        images = {r.get("Id"): "word/" + r.get("Target")
                  for r in _xml_part(package, "word/_rels/document.xml.rels")
                  if r.get("TargetMode", "Internal") == "Internal"
                  and r.get("Type", "").endswith("/image")
                  and re.fullmatch(r"media/[^/\\]+", r.get("Target", ""))}
        budget = 16 * 1024 * 1024
        for node in _word_elements(body):
            if node.tag.endswith("}p"):
                depth = _heading_depth(node, styles)
                if depth < 0:
                    continue
                text = _word_text(node)
                if depth and text:
                    rows.append(dict(id=len(rows)+1, depth=depth, title=text, kind="heading",
                                     blocks=[], lines=[]))
                    continue
                block = ("paragraph", text)
            else:
                table = [["\n".join(_word_text(p) for p in c.iterfind(".//{*}p"))
                          for c in tr.findall("{*}tc")] for tr in node.findall("{*}tr")]
                block = ("table", table)
                text = "\n".join(" │ ".join(cells) for cells in table)
            if not rows:
                continue
            row = rows[-1]
            if text:
                row["lines"].append(text)
                row["blocks"].append(block)
            # No external relationships, active SVG or unbounded data URLs.
            for image in node.iterfind(".//{*}blip"):
                target = images.get(_attr(image, "embed"))
                try:
                    part = package.getinfo(target)
                except KeyError:
                    part = None
                blob = b""
                if part and part.file_size <= min(budget, 5 * 1024 * 1024):
                    budget -= part.file_size
                    blob = package.read(part)
                row["blocks"].append(("image", blob))
    for row in rows:
        row["content"] = "\n".join(row.pop("lines"))
    return rows


def restore_outline(ledger, job, word, emit):
    """Always replace even a completed API snapshot after verifying the local export."""
    try:
        task = ledger.get(job)
        rows = word_outline(word)
        if not rows:
            message = "Word 中未识别到分级标题，未更新目录，请直接查看已保存的 Word。"
            emit(message)
            return {"preview_warning": message}
        path = _preview_path(ledger, job, task)
        try:
            report = _linked_report(ledger, task)
        except (OSError, ValueError, TypeError):
            report = None
        kind = "半成品 Word" if task.get("word_partial") else "Word"
        summary = f"从{kind}提取 {len(rows)} 个标题。点击标题查看正文，排版以 Word 为准。"
        if task.get("word_partial"):
            summary += "".join(line + "。" for line in completion_lines(task))
        # A literal Word placeholder is evidence for review only. It cannot
        # establish the server-side route, cause, or permission to regenerate.
        blanks = [row["title"] for row in rows if row["content"].strip() in
                  ("（本章内容待补充）", "(本章内容待补充)", "本章内容待补充")]
        if blanks:
            titles = "、".join(str(name)[:60] for name in blanks[:3])
            warning = f"Word 中有 {len(blanks)} 处“本章内容待补充”，请核对《{titles}》。"
            summary += warning
            emit(public(warning))
        path = _save_preview(ledger, job, task, path, report, rows, summary, False, from_word=True)
        if not available(path):
            raise ValueError("目录文件不可用")
        ledger.record(job, preview_path=str(path), preview_final=True,
                      preview_word_sha256=task.get("word_sha256"))
        link = local_link(path, "半成品标书目录与正文" if task.get("word_partial") else "标书目录与正文")
        emit(f"已按本地 {kind} 校准目录和正文，已打开的预览请刷新。\n" + link)
        return {"preview_path": str(path), "preview_attachment": link}
    except (Exception, SystemExit) as exc:
        message = f"目录未能按 Word 校准（{type(exc).__name__}），请以已保存的 Word 为准。"
        emit(message)
        return {"preview_warning": message}


def _calibrated(task):
    return (task.get("preview_word_sha256") and task["preview_word_sha256"] == task.get("word_sha256")
            and task.get("preview_path") and available(task["preview_path"]))


BATCH_SIZE = 3
BATCH_SECONDS = 60


def _body_finished(payload, counts):
    return ((counts is not None and counts[0] == counts[1])
            or payload.get("status") not in ("running", "queued")
            or (payload.get("progress") or {}).get("stage") in
            ("templates", "enterprise", "enterprise_knowledge", "export", "finalizing"))


def _body_counts(payload):
    """Only confirmed completions count. current_step can include work in flight."""
    progress = payload.get("progress") or {}
    if progress.get("stage") == "content":
        done, total = progress.get("completed_count"), progress.get("total_steps")
        if type(done) is int and type(total) is int and 0 <= done <= total and total > 0:
            return done, total
        match = re.match(r"^正文已(?:完成|生成)\s*([0-9]{1,7})\s*/\s*([0-9]{1,7})\s*[章节]",
                         str(progress.get("message") or ""))
        if match and 0 <= int(match[1]) <= int(match[2]) and int(match[2]) > 0:
            return int(match[1]), int(match[2])
    for summary in (progress.get("content_completion"), payload.get("completion")):
        if isinstance(summary, dict):
            done, total = summary.get("generated"), summary.get("total")
            if type(done) is int and type(total) is int and 0 <= done <= total and total > 0:
                return done, total


class Preview:
    def __init__(self, job, history, fetch, *, results_only=False):
        self.results_only = results_only
        self.batch = None
        self.last_notice = None
        self.last_count = 0
        self.pending_count = None
        self.warned = False
        self.report = None
        self.report_checked = False
        self.path_sent = False
        self.staged = False
        self.has_delivery = False
        self.job, self.history, self.fetch = job, history, fetch
        self.last = None
        self.next_outline = float("-inf")
        self.checked = float("-inf")
        self.items = None
        self.version = self.revision = self.counts = None

    def __call__(self, payload, emit):
        version = payload.get("preview_version")
        stage = payload.get("progress") or {}
        active = payload.get("status") in ("running", "queued")
        # Some deployments expose the read endpoints without the capability flag.
        can_probe = (self.results_only and payload.get("job_id") == self.job
                     and payload.get("phase") in ("generate", "continue_generate")
                     and payload.get("status") in ("running", "succeeded")
                     and (not active or stage.get("stage") in ("content", "templates", "enterprise", "export")))
        advertised = bool(payload.get("preview_available"))
        marker = (payload.get("status"), version, stage.get("stage"),
                  stage.get("completed_count"), stage.get("failed_count"), stage.get("running_ids"))
        now = time.monotonic()
        if ((advertised or can_probe) and
                (marker != self.last or now - self.checked >= 20) and
                (advertised or self.revision or not active or now >= self.next_outline)):
            self.checked, self.last = now, marker
            failed = False
            try:
                self._update(payload, emit)
            except (Exception, SystemExit) as exc:
                failed = True
                if advertised:
                    self._warn(emit, exc)
            # A cached preview can predate the last batch. The lightweight outline
            # also carries written flags, even if fetching the full text times out.
            fallback = (not self.revision and not self.counts) or (
                failed and _body_finished(payload, _body_counts(payload)))
            if self.results_only and fallback and (now >= self.next_outline or not active):
                self.next_outline = now + 30
                try:
                    self._update(payload, emit, outline_only=True)
                except (Exception, SystemExit) as exc:
                    self._warn(emit, exc)
        if self.results_only:
            try:
                self._flush(payload, emit)
            except (Exception, SystemExit) as exc:
                self._warn(emit, exc)
        if payload.get("preview_available") and (version is None or version == self.version):
            return self.counts

    def _warn(self, emit, exc):
        if self.results_only:
            if self.warned:
                return
            self.warned = True
            try:
                ledger = self.history()
                if ledger.get(self.job).get("preview_warned"):
                    return
                ledger.record(self.job, preview_warned=True)
            except (OSError, ValueError, SystemExit):
                pass
        emit(f"本次未能刷新预览（{type(exc).__name__}），请按原任务状态继续跟踪。")

    def _fetch_items(self, revision, active):
        endpoint = "/jobs/" + quote(self.job, safe="") + "/chapters"
        if not active or not revision:
            return public(self.fetch(endpoint))
        url = endpoint + "?since=" + quote(revision, safe="")
        can_merge = self.items is not None and revision == self.revision
        data = public(self.fetch(url + ("&delta=true" if can_merge else "")))
        if not data.get("delta"):
            return data
        rows = data.get("items")
        if (can_merge and data.get("base_revision") == revision and data.get("revision")
                and isinstance(rows, list) and rows
                and all(isinstance(i, dict) and type(i.get("id")) is int for i in rows)
                and data.get("job_id") == self.job and data.get("ready")
                and data.get("outline_id", self.version) == self.version):
            changes = {i["id"]: i for i in rows}
            if len(changes) == len(rows) and changes.keys() <= self.items.keys():
                data["items"] = list({**self.items, **changes}.values())
                return data
        return public(self.fetch(endpoint))

    def _update(self, payload, emit, *, outline_only=False):
        ledger = self.history()
        saved = ledger.get(self.job)
        if _calibrated(saved):
            return
        path = _preview_path(ledger, self.job, saved)
        new_path = str(path) != saved.get("preview_path") or not available(path)
        if self.staged and self.revision is None and not new_path:
            self.path_sent = bool(saved.get("preview_path"))
        if not self.report_checked:
            self.report_checked = True
            try:
                self.report = _linked_report(ledger, saved)
            except (OSError, ValueError, TypeError):
                self.report = None
        def save(items, summary):
            return _save_preview(ledger, self.job, saved, path, self.report, items,
                                 summary, active, public(payload))

        active = payload.get("status") in ("running", "queued")
        version = payload.get("preview_version")
        reset = version is not None and saved.get("preview_version") not in (None, version)
        revision = saved.get("preview_revision") if not new_path and not reset else None
        if reset:
            self.counts = self.items = self.batch = None
        elif revision and self.counts is None:
            self.version = saved.get("preview_version")
            self.counts = (saved.get("preview_generated"), saved.get("preview_total"))
        # A previous listener may have saved the preview before announcing its batch.
        full = self.results_only and self.revision is None
        if outline_only:
            data = public(self.fetch("/jobs/" + quote(self.job, safe="") + "/outline"))
        else:
            data = self._fetch_items(None if full else revision, active)
        # A download may have finished while this listener was waiting for the API.
        if _calibrated(ledger.get(self.job)):
            return
        if data.get("job_id") != self.job or not data.get("ready"):
            return
        if data.get("unchanged"):
            self.revision = revision
            if active and self.items and self.counts and self.revision == revision:
                updated = save(list(self.items.values()), self.summary)
                if updated != path:
                    ledger.record(self.job, preview_path=str(updated))
                    emit(local_link(updated, "查看标书目录"))
                    self.path_sent = self.has_delivery = True
            return
        if version is not None and str(data.get("outline_id", version)) != str(version):
            return
        items = data.get("items") or []
        if not items:
            return
        if (data.get("project_id") is not None and saved.get("project_id") is not None
                and str(data["project_id"]) != str(saved["project_id"])):
            return
        self.version = version if version is not None else data.get("outline_id")
        self.revision = None if outline_only else data.get("revision")
        self.items = {i["id"]: i for i in items} if data.get("delta_supported") and active else None
        self.counts = (data["generated"], data["total"])
        reset = reset or (self.version is not None and saved.get("preview_version") not in (None, self.version))
        summary = f"已保存正文 {data['generated']}/{data['total']} 节"
        for line in material_lines(data):
            summary += "，" + line
        if not active:
            summary += "。本次任务已结束，请核对最终交付状态"
        self.summary = summary
        seen = set() if reset else set(saved.get("preview_seen") or [])
        if outline_only:
            if new_path or reset:
                note = "当前仅提供目录，正文请稍后查看。" if active else "正文请查看导出的 Word。"
                path = save(items, summary + "。" + note)
                ledger.record(self.job, preview_final=False)
                emit("标书目录已生成。" + note + "\n" + local_link(path, "查看标书目录"))
                self.path_sent = self.has_delivery = True
            self._collect(items, path, saved, seen, reset, emit, new_path, outline_only=True)
            return
        path = save(items, summary)
        new_path = new_path or str(path) != saved.get("preview_path")
        ledger.record(self.job, preview_final=not active)
        if self.results_only:
            self._collect(items, path, saved, seen, reset, emit, new_path)
            return
        if not revision or reset:
            names = [str(i["title"]) for i in items if i.get("depth", 1) == 1]
            emit("目录已生成。" + "、".join(names[:8])[:300] + ("等" if len(names) > 8 else ""))
        for item in items:
            if item.get("kind") == "body" and item.get("content") and item["id"] not in seen:
                seen.add(item["id"])
                excerpt = " ".join(str(item["content"]).split())[:140]
                emit(f"已保存《{item['title']}》节选　{excerpt}")
        if not active or revision != data.get("revision") or not revision:
            emit(f"{summary}。完整目录和已保存内容见 {local_link(path, '查看标书目录')}")
        ledger.record(self.job, preview_path=str(path), preview_revision=self.revision, preview_seen=sorted(seen),
                      preview_version=self.version, preview_generated=data["generated"], preview_total=data["total"])

    def _collect(self, items, path, saved, seen, reset, emit, new_path, *, outline_only=False):
        done, total = self.counts
        if not (type(done) is int and type(total) is int and 0 <= done <= total):
            return
        if reset:
            self.last_notice = None
            self.last_count = 0
            self.batch = self.pending_count = None
            self.history().record(self.job, reported_count=0, preview_notice=0)
        if not outline_only and (reset or new_path or saved.get("preview_total") is None):
            links = [local_link(self.report)] if self.report and not self.staged else []
            links.append(local_link(path, "查看标书目录"))
            emit(f"标书目录已生成。共 {total} 节正文。\n" + "\n".join(links))
            self.path_sent = True
            self.has_delivery = True
        fresh = [row for row in items if row.get("kind") == "body" and row["id"] not in seen
                 and isinstance(row.get("title"), str) and row["title"].strip()
                 and row.get("written", bool(row.get("content"))) is True]
        self.batch = (fresh, seen, None if outline_only else path) if fresh else None
        # Save the revision, but mark chapters seen only after their names are sent.
        self.history().record(self.job, preview_path=str(path), preview_revision=self.revision, preview_seen=sorted(seen),
                              preview_version=self.version, preview_generated=done, preview_total=total)

    def _flush(self, payload, emit):
        progress = payload.get("progress") or {}
        version = payload.get("preview_version")
        current = version is None or self.version is None or str(version) == str(self.version)
        if not current:
            self.batch = self.pending_count = None
        counts = self.counts if current else None
        status_counts = _body_counts(payload)
        if status_counts and (not counts or (counts[1] == status_counts[1] and status_counts[0] > counts[0])):
            counts = status_counts
        if not counts and not self.pending_count and progress.get("stage") != "content":
            return
        now = time.monotonic()
        if self.last_notice is None:
            saved = self.history().get(self.job)
            self.last_count = saved.get("reported_count", saved.get("legacy_count", len(saved.get("preview_seen") or [])))
            stamp = saved.get("preview_notice")
            self.last_notice = now
            if stamp:
                self.last_notice -= max(0, time.time() - stamp)
            else:
                self.history().record(self.job, preview_notice=time.time())
        if counts:
            done, total = counts
            if (type(done) is int and type(total) is int and self.last_count < done <= total
                    and (not self.pending_count or done >= self.pending_count[0])):
                self.pending_count = counts
        # Counts and confirmed titles can arrive in different requests or staged
        # processes. Catch up on unseen IDs even after the final count was sent.
        titles_only = self.pending_count is None
        if titles_only and not (self.batch and counts and counts[0] == self.last_count):
            return
        done, total = self.pending_count or counts
        final = _body_finished(payload, (done, total))
        if not final and done - self.last_count < BATCH_SIZE and now - self.last_notice < BATCH_SECONDS:
            return

        note = f"已生成 {done}/{total} 节，还剩 {total-done} 节。"
        fields = {}
        if self.batch:
            fresh, seen, path = self.batch
            titles = "、".join("《" + " ".join(row["title"].split()) + "》" for row in fresh)
            if titles_only:
                emit(f"补充已完成的正文章节名 {titles}。")
            else:
                hint = ""
                if path:
                    hint = ("点击「标书目录与正文」附件中的章节名查看正文。"
                            if self.path_sent and available(path) else local_link(path, "查看正文"))
                    self.path_sent = True
                emit(f"正文新完成 {titles}。{note}{hint}")
            fields["preview_seen"] = sorted(seen.union(row["id"] for row in fresh))
        else:
            emit("正文" + note)
        self.last_count, self.last_notice = done, now
        self.batch = self.pending_count = None
        self.has_delivery = True
        self.history().record(self.job, reported_count=done, preview_notice=time.time(), **fields)
