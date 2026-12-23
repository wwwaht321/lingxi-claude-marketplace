"""1.6 图片编辑与浮动嵌入式 OLE 对象管理。"""

from __future__ import annotations

import base64
from collections import Counter
import functools
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping
import urllib.request
import uuid

from cowrite_save import _save_ssl_context

from ._transport import TransportError, _invoke_cli, _safe_message
from ._types import (
    CLIError,
    ConflictError,
    DocumentError,
    ImageInfo,
    ImageKind,
    ImageTarget,
    ImageWrap,
    InvalidArgumentError,
    NotFoundError,
    OleObjectInfo,
    TextRange,
    _IMAGE_WRAPS,
    _float,
    _int,
    _nonnegative_int,
    _number,
    _number_text,
    _text,
)

_LINGXI_API_ENV = "LINGXI_API_BASE"
_LINGXI_API = "https://lingxi.wps.cn/api/aioffice/v1"
_MAX_IMAGE_BYTES = 10 << 20
_IMAGE_TYPES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)
_LINGXI_UPLOAD_CACHE: dict[str, str] = {}
_DRIVE_UPLOAD_CACHE: dict[tuple[str, str], str] = {}
_SHAPE_TYPE_EMBEDDED_OLE = 7
_SHAPE_TYPE_PICTURE = 13


def _image_mime(raw: bytes) -> str | None:
    for magic, mime in _IMAGE_TYPES:
        if raw.startswith(magic):
            return mime
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    head = raw[:512].lstrip(b"\xef\xbb\xbf").lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in raw[:2048].lower()):
        return "image/svg+xml"
    return None


def _read_local_image(src: str) -> tuple[bytes, str, str]:
    path = Path(src).expanduser()
    if not path.is_file():
        raise InvalidArgumentError(f"找不到图片文件：{src}（相对路径以当前工作目录为准）")
    raw = path.read_bytes()
    if len(raw) > _MAX_IMAGE_BYTES:
        raise InvalidArgumentError(f"图片超过 {_MAX_IMAGE_BYTES >> 20} MB，请先压缩：{src}")
    mime = _image_mime(raw)
    if mime == "image/svg+xml":
        raise InvalidArgumentError("暂不支持 SVG，请先转成 PNG：" + src)
    if not mime:
        raise InvalidArgumentError("不是可识别的图片（支持 PNG、JPEG、GIF、BMP、WebP）：" + src)
    ext = mime.split("/")[-1]
    filename = path.name or f"image.{ext}"
    return raw, mime, filename


def _upload_via_lingxi(raw: bytes, mime: str) -> str:
    """上传至灵犀会话图片接口并返回原始 file_url（不转 short_link，避开 wps.images.insert 500002）。"""
    sid = (os.environ.get("TMP_LX_UUID") or os.environ.get("WPS_SID") or "").strip()
    if not sid:
        raise CLIError("缺少登录凭证（TMP_LX_UUID / WPS_SID）")
    digest = hashlib.sha1(raw).hexdigest()
    if digest in _LINGXI_UPLOAD_CACHE:
        return _LINGXI_UPLOAD_CACHE[digest]
    boundary = uuid.uuid4().hex
    ext = mime.split("/")[-1]
    body = (
        f'--{boundary}\r\n'
        f'Content-Disposition: form-data; name="image"; filename="image.{ext}"\r\n'
        f'Content-Type: {mime}\r\n\r\n'
    ).encode("utf-8") + raw + f"\r\n--{boundary}--\r\n".encode("utf-8")
    base = (os.environ.get(_LINGXI_API_ENV) or _LINGXI_API).rstrip("/")
    request = urllib.request.Request(
        base + "/sessions/images",
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Cookie": "wps_sid=" + sid,
        },
    )
    context = _save_ssl_context() if request.type == "https" else None
    try:
        with urllib.request.urlopen(request, timeout=30, context=context) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        raise CLIError("灵犀图片上传失败：" + _safe_message(error)) from None
    file_url = ((payload.get("data") or {}) if isinstance(payload, Mapping) else {}).get("file_url")
    if not isinstance(file_url, str) or not file_url.strip():
        raise CLIError("灵犀图片上传未返回有效 file_url")
    _LINGXI_UPLOAD_CACHE[digest] = file_url
    return file_url


def _upload_via_drive(doc_id: str, filename: str, raw: bytes, mime: str) -> str:
    """回退链路：通过 drive.upload_attachment -> drive.download_attachment 获取图片下载 URL。"""
    digest = hashlib.sha1(raw).hexdigest()
    cache_key = (doc_id, digest)
    if cache_key in _DRIVE_UPLOAD_CACHE:
        return _DRIVE_UPLOAD_CACHE[cache_key]
    try:
        uploaded = _invoke_cli(
            "drive",
            "upload_attachment",
            {
                "file_id": doc_id,
                "filename": filename,
                "content_base64": base64.b64encode(raw).decode("ascii"),
                "content_type": mime,
            },
        )
        object_id = uploaded.get("object_id")
        if not object_id:
            raise CLIError("附件上传未返回 object_id")
        downloaded = _invoke_cli(
            "drive",
            "download_attachment",
            {"file_id": doc_id, "attachment_id": str(object_id)},
        )
    except TransportError as error:
        raise CLIError("文档附件上传失败：" + str(error), error.code) from None
    download_url = downloaded.get("download_url") or downloaded.get("url")
    if not isinstance(download_url, str) or not download_url.strip():
        raise CLIError("附件下载链接获取失败")
    _DRIVE_UPLOAD_CACHE[cache_key] = download_url
    return download_url


def _resolve_image_url(doc_id: str, source: str) -> str:
    src = _text(source, "图片来源", empty=False).strip()
    if not src:
        raise InvalidArgumentError("图片来源不能为空")
    if re.match(r"^https?://", src, re.I):
        return src
    raw, mime, filename = _read_local_image(src)
    try:
        return _upload_via_lingxi(raw, mime)
    except CLIError as primary_error:
        try:
            return _upload_via_drive(doc_id, filename, raw, mime)
        except CLIError as fallback_error:
            raise CLIError(
                f"本地图片上传失败（主链路：{primary_error}；附件回退：{fallback_error}）"
            ) from None


def _parse_inline_image(item: Mapping[str, Any], fallback_idx: int) -> ImageInfo:
    cli_index = _int(item.get("index"))
    idx = (cli_index - 1) if (cli_index is not None and cli_index >= 1) else fallback_idx
    para = _int(item.get("paragraph_index"))
    begin, end = _int(item.get("begin")), _int(item.get("end"))
    span = TextRange(begin, end) if (begin is not None and end is not None and 0 <= begin < end) else None
    title = item.get("title")
    return ImageInfo(
        id=f"inline:{idx}",
        kind="inline",
        index=idx,
        paragraph_index=(para - 1) if (para is not None and para >= 1) else None,
        width_pt=_float(item.get("width")),
        height_pt=_float(item.get("height")),
        title=title if isinstance(title, str) and title else None,
        range=span,
    )


class ImagesMixin:
    """挂载到 Document 上的图片与浮动嵌入式 OLE 操作。"""

    def _shapes_for_delete(self) -> dict[str, dict]:
        """使用服务返回的 shape_item，不能从过滤后的顺序推算删除编号。"""
        data = self._request("shapes.list")
        items = data.get("items", [])
        if not isinstance(items, list) or _int(data.get("count")) != len(items):
            raise CLIError("形状列表缺失或数量不一致")
        shapes = {}
        for item in items:
            if not isinstance(item, dict) or _int(item.get("type")) is None:
                raise CLIError("形状类型无效")
            if item.get("name") is not None and not isinstance(item["name"], str):
                raise CLIError("形状名称无效")
            ref = str(item.get("shape_item", ""))
            if not re.fullmatch(r"[1-9][0-9]*", ref) or ref in shapes:
                raise CLIError("形状编号缺失、无效或重复")
            shapes[ref] = item
        return shapes

    def _ole_info(self, ref: str, item: dict) -> OleObjectInfo:
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise CLIError("浮动 OLE 对象缺少名称，无法确认身份")
        return OleObjectInfo(
            id=f"shape:{ref}", name=name, _doc_id=self._doc_id,
            left_pt=_float(item.get("left")), top_pt=_float(item.get("top")),
            width_pt=_float(item.get("width")), height_pt=_float(item.get("height")),
        )

    def list_ole_objects(self) -> list[OleObjectInfo]:
        """只列出 Shapes 中的浮动嵌入式 OLE，不含链接对象和 InlineShapes。"""
        return [
            self._ole_info(ref, item)
            for ref, item in self._shapes_for_delete().items()
            if _int(item["type"]) == _SHAPE_TYPE_EMBEDDED_OLE
        ]

    def delete_ole_object(self, target: OleObjectInfo) -> None:
        """单删已确认的浮动 OLE。写后独立回读，结果不明时不重试。"""
        if not isinstance(target, OleObjectInfo) or target._doc_id != self._doc_id:
            raise InvalidArgumentError("请传入本文档 list_ole_objects() 返回的对象")
        before = self._shapes_for_delete()
        ref = target.id.removeprefix("shape:")
        item = before.get(ref)
        if (item is None or _int(item["type"]) != _SHAPE_TYPE_EMBEDDED_OLE
                or self._ole_info(ref, item) != target):
            raise ConflictError("OLE 对象已变化，请重新查询并确认目标")

        # 删除后 shape_item 会重排，按类型和名称核对其余对象的数量。
        def identities(shapes: dict[str, dict]) -> Counter:
            return Counter((_int(s["type"]), s.get("name")) for s in shapes.values())

        expected = identities(before)
        key = (_SHAPE_TYPE_EMBEDDED_OLE, target.name)
        if expected[key] != 1:
            raise ConflictError("存在同名浮动 OLE 对象，无法唯一确认删除目标")
        del expected[key]
        result = self._request("shapes.data", write=True, shape_item=ref)
        try:
            after = self._shapes_for_delete()
        except DocumentError as error:
            raise CLIError("OLE 删除后回读失败，结果未确认，请勿按原编号重试") from error
        if _int(result.get("deleted_count")) != 1 or identities(after) != expected:
            raise CLIError("OLE 删除回执或回读结果不符，请重新核对文档，勿按原编号重试")

    def _floating_picture_infos(self) -> list[ImageInfo]:
        data = self._request("shapes.list")
        items = data.get("items")
        if not isinstance(items, list):
            return []
        pictures = [
            item for item in items
            if isinstance(item, dict) and _int(item.get("type")) == _SHAPE_TYPE_PICTURE
        ]
        if not pictures:
            return []

        def query_anchor(shape_item: str) -> int | None:
            try:
                resp = self._request("shapes.anchor", shape_item=shape_item)
                info = resp.get("info") if isinstance(resp, Mapping) else None
                para = _int(info.get("anchor_paragraph")) if isinstance(info, Mapping) else None
                return (para - 1) if (para is not None and para >= 1) else None
            except CLIError:
                return None

        shape_items = [
            str(item.get("shape_item") or (_int(item.get("index")) or i) + 1)
            for i, item in enumerate(pictures)
        ]
        anchors = self._parallel([functools.partial(query_anchor, si) for si in shape_items])
        result: list[ImageInfo] = []
        for idx, (item, shape_item, anchor) in enumerate(zip(pictures, shape_items, anchors)):
            name = item.get("name")
            result.append(
                ImageInfo(
                    id=f"shape:{shape_item}",
                    kind="floating",
                    index=idx,
                    paragraph_index=anchor,
                    width_pt=_float(item.get("width")),
                    height_pt=_float(item.get("height")),
                    name=name if isinstance(name, str) and name else None,
                )
            )
        return result

    def list_images(self, *, include_floating: bool = True) -> list[ImageInfo]:
        """列出文档中的图片；默认同时包含内联图和环绕后的浮动图片。"""
        if type(include_floating) is not bool:
            raise InvalidArgumentError("include_floating 必须是布尔值")
        data = self._request("images.list")
        raw_items = data.get("items")
        inline_list = [
            _parse_inline_image(item, i)
            for i, item in enumerate(raw_items if isinstance(raw_items, list) else [])
            if isinstance(item, dict)
        ]
        if not include_floating:
            return inline_list
        return inline_list + self._floating_picture_infos()

    def _resolve_image_target(self, target: ImageTarget) -> tuple[ImageKind, str | int]:
        if type(target) is int:
            _nonnegative_int(target, "target")
            return "inline", target
        if isinstance(target, ImageInfo):
            if target.kind == "inline":
                return "inline", _nonnegative_int(target.index, "index")
            if target.id.startswith("shape:"):
                return "floating", target.id.split(":", 1)[1]
            raise InvalidArgumentError("无效的浮动图片标识：" + target.id)
        if isinstance(target, str):
            text = target.strip()
            if text.startswith("inline:"):
                raw = text.split(":", 1)[1]
                if not raw.isdigit():
                    raise InvalidArgumentError("无效的内联图片标识：" + target)
                return "inline", int(raw)
            if text.startswith("shape:"):
                shape_item = text.split(":", 1)[1].strip()
                if not shape_item:
                    raise InvalidArgumentError("无效的浮动图片标识：" + target)
                return "floating", shape_item
            # 允许直接按浮动图片名称（如 "Picture 1"）定位
            for info in self._floating_picture_infos():
                if info.name == text:
                    return "floating", info.id.split(":", 1)[1]
            raise NotFoundError("未找到指定图片：" + target)
        raise InvalidArgumentError("target 必须为 ImageInfo、图片 id 字符串或 0-based 内联图整数索引")

    def insert_image(
        self,
        source: str,
        *,
        after: int | None = None,
        before: int | None = None,
        target: TextRange | None = None,
        width_pt: float | None = None,
        height_pt: float | None = None,
    ) -> None:
        """插入内联图片；source 支持本地文件路径或 http(s) URL，省略位置时追加到文尾。"""
        specified = sum(x is not None for x in (after, before, target))
        if specified > 1:
            raise InvalidArgumentError("after、before 与 target 互斥，最多只能指定一个")
        if width_pt is not None:
            _number(width_pt, "width_pt", minimum=0, strict=True)
        if height_pt is not None:
            _number(height_pt, "height_pt", minimum=0, strict=True)

        params: dict[str, Any] = {}
        if after is not None or before is not None:
            para_index = after if after is not None else before
            _nonnegative_int(para_index, "after" if after is not None else "before")
            count = self._count()
            if para_index >= count:
                raise InvalidArgumentError("段落索引超界")
            params.update(
                scope="paragraphs",
                paragraph_index=para_index + 1,
                position="after" if after is not None else "before",
            )
        elif target is not None:
            if not isinstance(target, TextRange):
                raise InvalidArgumentError("target 必须为 TextRange")
            params.update(self._target(target))
        else:
            params["scope"] = "documents"

        file_url = _resolve_image_url(self._doc_id, source)
        params["file_path"] = file_url
        if width_pt is not None:
            params["width"] = float(width_pt)
        if height_pt is not None:
            params["height"] = float(height_pt)
        self._request("images.insert", write=True, **params)

    def delete_image(self, target: ImageTarget) -> None:
        """删除指定图片（兼容内联图与浮动图片）。"""
        kind, ref = self._resolve_image_target(target)
        if kind == "inline":
            self._request("images.data", write=True, index=int(ref) + 1)
        else:
            item = self._shapes_for_delete().get(str(ref))
            if item is None or _int(item["type"]) != _SHAPE_TYPE_PICTURE:
                raise ConflictError("目标已变化或不是浮动图片，删除 OLE 请使用 delete_ole_object")
            if isinstance(target, ImageInfo) and target.name and target.name != item.get("name"):
                raise ConflictError("浮动图片名称已变化，请重新查询")
            self._request("shapes.data", write=True, shape_item=str(ref))

    def resize_image(
        self,
        target: ImageTarget,
        *,
        width_pt: float | None = None,
        height_pt: float | None = None,
        lock_aspect_ratio: bool | None = None,
    ) -> None:
        """调整图片尺寸（单位磅）；同时兼容内联图与浮动图片。"""
        if width_pt is None and height_pt is None:
            raise InvalidArgumentError("width_pt 与 height_pt 至少提供一个")
        if width_pt is not None:
            _number(width_pt, "width_pt", minimum=0, strict=True)
        if height_pt is not None:
            _number(height_pt, "height_pt", minimum=0, strict=True)
        if lock_aspect_ratio is not None and type(lock_aspect_ratio) is not bool:
            raise InvalidArgumentError("lock_aspect_ratio 必须是布尔值")

        kind, ref = self._resolve_image_target(target)
        if kind == "inline":
            idx_1based = int(ref) + 1
            if lock_aspect_ratio is not None:
                self._request(
                    "images.lock_aspect_ratio",
                    write=True,
                    index=idx_1based,
                    lock_aspect_ratio=lock_aspect_ratio,
                )
            resize_params: dict[str, Any] = {"index": idx_1based}
            if width_pt is not None:
                resize_params["width"] = float(width_pt)
            if height_pt is not None:
                resize_params["height"] = float(height_pt)
            self._request("images.resize", write=True, **resize_params)
        else:
            shape_item = str(ref)
            if lock_aspect_ratio is not None:
                self._request(
                    "shapes.props",
                    write=True,
                    shape_item=shape_item,
                    key="LockAspectRatio",
                    value="true" if lock_aspect_ratio else "false",
                )
            if width_pt is not None:
                self._request(
                    "shapes.props",
                    write=True,
                    shape_item=shape_item,
                    key="Width",
                    value=_number_text(width_pt),
                )
            if height_pt is not None:
                self._request(
                    "shapes.props",
                    write=True,
                    shape_item=shape_item,
                    key="Height",
                    value=_number_text(height_pt),
                )

    def set_image_wrap(self, target: ImageTarget, wrap: ImageWrap) -> None:
        """设置图片环绕方式；注意将内联图改为非 inline 环绕后会转为浮动图片。"""
        if not isinstance(wrap, str) or wrap not in _IMAGE_WRAPS:
            raise InvalidArgumentError("无效的环绕方式，可选：" + ", ".join(_IMAGE_WRAPS))
        kind, ref = self._resolve_image_target(target)
        wrap_code = _IMAGE_WRAPS[wrap]
        if kind == "inline":
            self._request("images.wrap", write=True, index=int(ref) + 1, wrap_type=wrap_code)
        else:
            self._request(
                "shapes.wrap_type",
                write=True,
                verb="update",
                shape_item=str(ref),
                wrap_type=wrap_code,
            )

    def replace_image(
        self,
        target: ImageTarget,
        source: str,
        *,
        keep_size: bool = True,
        width_pt: float | None = None,
        height_pt: float | None = None,
    ) -> None:
        """替换已有图片：先校验并上传新图，再删除旧图并在原锚点段落插入新图。"""
        if type(keep_size) is not bool:
            raise InvalidArgumentError("keep_size 必须是布尔值")
        if width_pt is not None:
            _number(width_pt, "width_pt", minimum=0, strict=True)
        if height_pt is not None:
            _number(height_pt, "height_pt", minimum=0, strict=True)

        kind, ref = self._resolve_image_target(target)
        wanted_id = f"inline:{ref}" if kind == "inline" else f"shape:{ref}"
        existing = [info for info in self.list_images(include_floating=True) if info.id == wanted_id]
        if not existing:
            raise NotFoundError("未找到待替换的图片：" + wanted_id)
        old = existing[0]

        # 先准备新图 URL，避免上传失败时误删旧图。
        file_url = _resolve_image_url(self._doc_id, source)
        final_w = float(width_pt) if width_pt is not None else (old.width_pt if keep_size else None)
        final_h = float(height_pt) if height_pt is not None else (old.height_pt if keep_size else None)

        self.delete_image(old)

        insert_params: dict[str, Any] = {"file_path": file_url}
        if old.paragraph_index is not None:
            count = self._count()
            if count > 0:
                para = min(old.paragraph_index, count - 1)
                insert_params.update(scope="paragraphs", paragraph_index=para + 1, position="after")
            else:
                insert_params["scope"] = "documents"
        else:
            insert_params["scope"] = "documents"
        if final_w is not None and final_w > 0:
            insert_params["width"] = final_w
        if final_h is not None and final_h > 0:
            insert_params["height"] = final_h
        self._request("images.insert", write=True, **insert_params)
