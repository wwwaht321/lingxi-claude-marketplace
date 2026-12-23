"""Restartable multipart uploads, one bounded chunk in memory at a time."""
import hashlib
import mimetypes
import os
import uuid
from .safety import public

MAX_TENDER_MB = 50
MAX_BID_MB = 1024
MAX_DUP_TOTAL_MB = 2048
CHUNK = 128 * 1024


def is_url(value):
    return value.lower().startswith(("http://", "https://"))


def check_size(path, max_mb, label):
    if not os.path.isfile(path) or not os.access(path, os.R_OK):
        raise SystemExit(f"{label}不存在或不可读。")
    if os.path.splitext(path)[1].lower() not in (".doc", ".docx", ".pdf"):
        raise SystemExit(f"{label}仅支持 DOC、DOCX、PDF。")
    size = os.path.getsize(path)
    if not 0 < size <= max_mb * 1024 ** 2:
        raise SystemExit(f"{label}为空或超过 {max_mb} MB，请检查文件。")


def check_total_size(paths, max_mb, label):
    if sum(os.path.getsize(p) for p in paths) > max_mb * 1024 ** 2:
        raise SystemExit(f"{label}总大小超过 {max_mb} MB，请压缩或减少文件。")


class Multipart:
    def __init__(self, fields, files):
        self.boundary = "----zcm" + uuid.uuid4().hex
        self.parts = []
        self.identity = [fields]
        self.length = 0
        for name, value in (fields or {}).items():
            self._header(name, "", str(value).encode())
        names = set()
        for field, source in files:
            path = os.path.abspath(source)
            name = os.path.basename(path).translate(str.maketrans({c: "_" for c in '"\\\r\n'}))
            stem, ext = os.path.splitext(name)
            n = 1
            while name.casefold() in names:
                n += 1
                name = f"{stem}_{n}{ext}"
            names.add(name.casefold())
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            self._header(field, f'; filename="{name}"\r\nContent-Type: {mime}', None)
            stat = os.stat(path)
            self.parts.append((path, stat.st_size, stat.st_mtime_ns))
            self.length += stat.st_size
            self._add(b"\r\n")
            digest = hashlib.sha256()
            with open(path, "rb") as stream:
                for chunk in iter(lambda: stream.read(CHUNK), b""):
                    digest.update(chunk)
            self.identity.append((field, name, digest.hexdigest()))
        self._add(f"--{self.boundary}--\r\n".encode())

    def _header(self, name, extra, value):
        self._add(f'--{self.boundary}\r\nContent-Disposition: form-data; name="{name}"{extra}\r\n\r\n'.encode())
        if value is not None:
            self._add(value + b"\r\n")

    def _add(self, data):
        self.parts.append(data)
        self.length += len(data)

    def __iter__(self):
        for part in self.parts:
            if isinstance(part, bytes):
                yield part
                continue
            path, size, stamp = part
            with open(path, "rb") as f:
                stat = os.fstat(f.fileno())
                if (stat.st_size, stat.st_mtime_ns) != (size, stamp):
                    raise OSError("待上传文件已变化，请重新选择。")
                while size:
                    chunk = f.read(min(size, CHUNK))
                    if not chunk:
                        raise OSError("文件读取不完整。")
                    yield chunk
                    size -= len(chunk)


def encode_multipart(fields, files):
    body = Multipart(fields, files)
    return body, "multipart/form-data; boundary=" + body.boundary


# Remote intake
def download_to_local(url, max_mb=None):
    import http.client
    import tempfile
    import urllib.request
    import urllib.parse
    from .storage import output_dir

    folder = os.path.join(output_dir(), "_downloads")
    os.makedirs(folder, exist_ok=True)
    limit = (max_mb or MAX_BID_MB) * 1024 ** 2
    local = None
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            name = resp.headers.get_filename() or urllib.parse.unquote(urllib.parse.urlsplit(url).path)
            name = os.path.basename(name.replace("\\", "/")).strip()
            if not name or name in (".", "..") or any(ord(c) < 32 for c in name):
                raise ValueError()
            if int(resp.headers.get("Content-Length") or 0) > limit:
                raise ValueError()
            directory = tempfile.mkdtemp(dir=folder, prefix="file-")
            local = os.path.join(directory, name)
            with open(local, "xb") as f:
                while True:
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    if f.tell() + len(chunk) > limit:
                        raise ValueError()
                    f.write(chunk)
                if resp.headers.get("Content-Length") and f.tell() != int(resp.headers["Content-Length"]):
                    raise ValueError()
            return local
    except (ValueError, OSError, http.client.HTTPException):
        if local and os.path.isfile(local):
            os.unlink(local)
        raise SystemExit(public(f"云端文件下载失败，请核对文件名、链接有效期和大小限制（{max_mb} MB）。")) from None
