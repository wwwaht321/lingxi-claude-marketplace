#!/usr/bin/env python3
"""把生图产物安全下载/复制到 workspace，支持 http(s)、data URL 与本地路径。"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import shutil
from urllib.parse import unquote_to_bytes, urlparse


DEFAULT_MAX_BYTES = 30 * 1024 * 1024


def _safe_output(workspace: Path, output: Path) -> Path:
    root = workspace.expanduser().resolve()
    target = output.expanduser()
    if not target.is_absolute():
        target = root / target
    target = target.resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError("输出必须位于 workspace 内") from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _data_url_bytes(source: str) -> tuple[bytes, str | None]:
    header, separator, payload = source.partition(",")
    if not separator or not header.startswith("data:"):
        raise ValueError("data URL 格式无效")
    meta = header[5:].split(";")
    content_type = meta[0] or None
    try:
        data = base64.b64decode(payload, validate=True) if "base64" in meta[1:] else unquote_to_bytes(payload)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("data URL 内容无法解码") from exc
    return data, content_type


def _http_download(source: str, part: Path, max_bytes: int, timeout: float) -> tuple[int, str | None]:
    try:
        import requests
    except ModuleNotFoundError as exc:
        raise RuntimeError("缺少 requests；请先准备 lingxi-pet video profile") from exc
    total = 0
    with requests.get(source, stream=True, timeout=(10, timeout)) as response:
        response.raise_for_status()
        declared = int(response.headers.get("Content-Length") or 0)
        if declared > max_bytes:
            raise ValueError(f"下载文件超过上限 {max_bytes} bytes")
        with part.open("wb") as stream:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"下载文件超过上限 {max_bytes} bytes")
                stream.write(chunk)
        return total, response.headers.get("Content-Type")


def download_asset(
    source: str,
    *,
    workspace: Path,
    output: Path,
    max_bytes: int = DEFAULT_MAX_BYTES,
    timeout: float = 60.0,
    expected_sha256: str | None = None,
) -> dict:
    if max_bytes <= 0:
        raise ValueError("max_bytes 必须大于 0")
    target = _safe_output(workspace, output)
    part = target.with_name(target.name + ".part")
    content_type: str | None = None
    try:
        parsed = urlparse(source)
        if source.startswith("data:"):
            data, content_type = _data_url_bytes(source)
            if not data or len(data) > max_bytes:
                raise ValueError("data URL 为空或超过大小上限")
            part.write_bytes(data)
        elif parsed.scheme in ("http", "https"):
            _size, content_type = _http_download(source, part, max_bytes, timeout)
        else:
            local = Path(source).expanduser().resolve(strict=True)
            if not local.is_file():
                raise ValueError("本地来源不是普通文件")
            size = local.stat().st_size
            if size <= 0 or size > max_bytes:
                raise ValueError("本地来源为空或超过大小上限")
            content_type = mimetypes.guess_type(local.name)[0]
            shutil.copyfile(local, part)

        digest = hashlib.sha256(part.read_bytes()).hexdigest()
        if expected_sha256 and digest.lower() != expected_sha256.strip().lower():
            raise ValueError("SHA-256 校验失败")
        size = part.stat().st_size
        os.replace(part, target)
        return {
            "ok": True,
            "output": str(target),
            "bytes": size,
            "sha256": digest,
            "contentType": content_type,
        }
    finally:
        # Keep an incomplete .part for diagnosis/retry instead of letting a
        # restricted host turn cleanup into a false failure.
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="http(s) URL、data URL 或本地路径")
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="workspace 内的输出路径")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--sha256", dest="expected_sha256")
    args = parser.parse_args()
    try:
        report = download_asset(
            args.source,
            workspace=args.workspace,
            output=args.output,
            max_bytes=args.max_bytes,
            timeout=args.timeout,
            expected_sha256=args.expected_sha256,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
