"""Validate local deliverables and provide stable, offline paths for desktop clients."""
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
import re
from shutil import copyfileobj
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .safety import public


def check_word(path):
    """Check the actual OOXML package before publishing the temporary download."""
    try:
        with ZipFile(path) as doc:
            if doc.testzip() is not None:
                raise ValueError
            types = ET.fromstring(doc.read("[Content_Types].xml"))
            rels = ET.fromstring(doc.read("_rels/.rels"))
            word = ET.fromstring(doc.read("word/document.xml"))
            if (not any(t.get("PartName") == "/word/document.xml" for t in types)
                    or not any(r.get("Type", "").endswith("/officeDocument")
                               and r.get("Target", "").lstrip("/") == "word/document.xml" for r in rels)
                    or not word.tag.endswith("}document") or word.find("{*}body") is None):
                raise ValueError
    except (BadZipFile, KeyError, ET.ParseError, RuntimeError, ValueError) as exc:
        raise ValueError("Word 文件不完整或无法读取，请从原任务重新导出。") from exc


def checked_file(path):
    file = Path(path).absolute()
    if file.is_symlink() or not file.is_file() or not file.stat().st_size:
        raise ValueError("本地附件不存在或为空。")
    if file.suffix.lower() == ".html":
        text = file.read_text(encoding="utf-8")
        if ("<title>" not in text or "<main" not in text or "</main>" not in text
                or not text.rstrip().endswith("</html>") or "\x00" in text):
            raise ValueError("HTML 附件不完整。")
    elif file.suffix.lower() == ".docx":
        check_word(file)
    else:
        raise ValueError("无法核验附件格式。")
    return file


def available(path):
    try:
        checked_file(path)
        return True
    except (OSError, ValueError):
        return False


def attachment_dir(root):
    folder = Path(root).absolute() / "attachments"
    # WorkBuddy may forward even exist_ok mkdir calls to the host broker.
    if not folder.is_dir():
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
        except OSError:
            if not folder.is_dir():
                raise
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("附件目录不可用。")
    return folder


def _digest(path):
    value = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.digest()


def attachment_path(path):
    """Keep the user's original. Avoid percent-encoded filenames in chat and HTML."""
    file = checked_file(path)
    if re.fullmatch(r"[A-Za-z0-9_.-]+", file.name):
        return file
    token = sha256(os.fsencode(file.name)).hexdigest()[:20]
    stem = "report" if file.suffix.lower() == ".html" else "word"
    try:
        folder = attachment_dir(file.parent)
    except (OSError, ValueError):
        folder = file.parent
    for directory in dict.fromkeys((folder, file.parent)):
        try:
            target = directory / f"{stem}-{token}{file.suffix.lower()}"
            if target.is_symlink():
                continue
            if not target.exists():
                try:
                    os.link(file, target)
                except OSError:
                    with file.open("rb") as src, target.open("xb") as dst:
                        copyfileobj(src, dst)
            if target.is_file() and not target.is_symlink() and (
                    file.samefile(target) or _digest(file) == _digest(target)):
                return target
        except OSError:
            continue
    return file


NATIVE_ATTACHMENTS = True


def local_link(path, label=None):
    """Give chat and the native viewer the same verified, unencoded file."""
    try:
        file = attachment_path(path)
    except (OSError, ValueError):
        return "本地附件校验失败，暂不可查看。请从原任务重新导出，无需重新提交。"
    name = re.sub(r"([\\\[\]<>*\x60])", r"\\\1", " ".join((label or Path(path).name).split()))
    raw = str(file)
    destination = file.as_posix()
    if re.search(r"[<>\r\n]", destination):
        return f"{name}（请用本地文件预览工具展示附件）\n本地文件 {raw}"
    if not re.fullmatch(r"(?:[A-Za-z]:)?[/A-Za-z0-9_.-]+", destination):
        destination = f"<{destination}>"
    link = f"[{name}]({destination})"
    if NATIVE_ATTACHMENTS:
        link += "（请保留可点击链接，并用本地文件预览工具展示附件）"
    return f"{link}\n保存位置 {Path(path).absolute()}\n本地文件 {raw}"


def safe_word_url(url):
    if (not isinstance(url, str) or not url or any(c.isspace() or ord(c) < 32 for c in url)
            or "[已隐藏]" in url or public(url) != url):
        return False
    try:
        parts = urlsplit(url)
        return bool(parts.hostname and not parts.username and not parts.password and
                    (parts.scheme == "https" or (parts.scheme == "http" and
                     parts.hostname in ("localhost", "127.0.0.1", "::1") and parts.port)))
    except ValueError:
        return False


def _publish_word(source, target):
    """Publish a verified file without replacing an existing file, even in a race."""
    try:
        os.link(source, target)
    except FileExistsError:
        raise
    except OSError:
        with source.open("rb") as src, target.open("xb") as dst:
            try:
                copyfileobj(src, dst)
                dst.flush()
                if _digest(source) != _digest(target):
                    raise OSError("Word 文件写入不完整")
            except BaseException:
                dst.close()
                target.unlink(missing_ok=True)
                raise


def save_word(job, ledger, download, output=None, *, partial=False, business=False):
    """Keep a verified local export per job. Never cache a signed URL."""
    saved = ledger.get(job)
    old = saved.get("word_path")
    if output:
        path = Path(output).expanduser().absolute()
        if path.suffix.lower() != ".docx":
            raise ValueError("请指定新的 .docx 文件路径。")
    else:
        title = Path(str(saved.get("tender") or "").replace("\\", "/")).stem
        stem = re.sub(r"[^\w.-]", "_", title).strip("._")[:48] if public(title) == title else ""
        kind = "商务标" if business else "投标文件"
        name = (stem + "_" if stem else "") + kind + ("_半成品" if partial else "")
        path = Path(ledger.output_dir) / (name + ".docx")
    if (old and (not output or str(path) == old) and saved.get("word_partial") == partial
            and available(old) and _digest(Path(old)).hex() == saved.get("word_sha256")):
        return Path(old)
    with TemporaryDirectory(prefix=".word-", dir=path.parent) as tmp:
        draft = Path(tmp) / "document.docx"
        download(job, draft)
        checked_file(draft)
        digest = _digest(draft).hex()
        candidate = path
        index = 1
        while True:
            try:
                _publish_word(draft, candidate)
                break
            except FileExistsError:
                index += 1
                candidate = path.with_name(f"{path.stem}_{index}.docx")
    ledger.record(job, word_path=str(candidate), word_sha256=digest, word_partial=partial, delivered=True)
    return candidate
