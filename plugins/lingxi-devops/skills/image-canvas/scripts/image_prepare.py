"""提交前的大图适配：把超出服务端接收上限的原图转成工作图。
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field

# 与 cli.py 的服务端接收预算保持一致：工作图必须满足服务端每张输入的限制。
MAX_WORK_IMAGE_BYTES = 10 * 1024 * 1024
# 单图操作允许读取的原文件上限。这是本地处理预算，不是服务端扩容。
MAX_SOURCE_BYTES = 30_000_000
# 原图解码前的像素上限，与服务端输入准入一致。
MAX_SOURCE_PIXELS = 36_000_000
# 宽高比区间，同样对齐服务端准入。
MAX_ASPECT_RATIO = 16
# 服务端会把小于该像素数的输入等比放大，适配后的工作图不应落入这一区间。
MIN_ACCEPTABLE_PIXELS = 512 * 512
# 长边候选上限，按顺序尝试。
_CANDIDATE_LONG_SIDES = (4096, 3072, 2048)
# JPEG 编码质量与固定选项，取自豆包处理同类大图时的实践参数。
_JPEG_QUALITY = 92
_JPEG_SUBSAMPLING = 0
_JPEG_OPTIMIZE = False

_ALLOWED_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})


class PrepareError(RuntimeError):
    """原图无法在预算内适配成可提交的工作图。"""


@dataclass
class PreparedImage:
    """一次适配的结果：工作图字节与它相对原图的尺寸。"""

    data: bytes
    width: int
    height: int
    # source_width/source_height 是原图解码尺寸，供坐标换算使用。
    source_width: int
    source_height: int
    # encoded_bytes 是最终候选的实际编码长度，用于 stderr 诊断。
    encoded_bytes: int = 0
    attempts: list[tuple[int, int, int]] = field(default_factory=list)


def pixel_within_budget(width: int, height: int) -> bool:
    """检查尺寸是否满足服务端准入的像素与比例约束。"""
    if width <= 0 or height <= 0:
        return False
    if width * height > MAX_SOURCE_PIXELS:
        return False
    return width <= MAX_ASPECT_RATIO * height and height <= MAX_ASPECT_RATIO * width


def needs_prepare(data: bytes) -> bool:
    """只有超过服务端单图字节上限才需要适配。"""
    return len(data) > MAX_WORK_IMAGE_BYTES


def prepare_for_upload(data: bytes) -> PreparedImage:
    """把原图适配成满足服务端接收限制的工作图。

    原文件不修改；失败时抛 PrepareError，调用方不得继续提交。
    """
    if len(data) > MAX_SOURCE_BYTES:
        raise PrepareError(
            f"原图 {len(data)} 字节超过本地处理上限（{MAX_SOURCE_BYTES // (1024 * 1024)} MB），"
            "请先缩小后再提交"
        )

    pillow = _import_pillow()
    # 格式与像素预算在 _decode_source 内、完整解码之前校验。
    source = _decode_source(pillow, data)

    try:
        width, height = source.size
        prepared = _encode_candidates(pillow, source)
        prepared.source_width = width
        prepared.source_height = height
        return prepared
    finally:
        source.close()


def _import_pillow():
    """按需导入 Pillow，缺失时给出可操作的错误。"""
    try:
        from PIL import Image  # noqa: PLC0415 - 只有需要适配时才加载
    except ImportError as error:  # pragma: no cover - 环境缺依赖时才会走到
        raise PrepareError(
            "当前环境缺少 Pillow，无法处理超过 10 MiB 的原图；请安装 pillow 或先自行缩小图片"
        ) from error
    return Image


def _decode_source(pillow, data: bytes):
    """按「先读头校验、再完整解码」的顺序打开原图。
    """
    try:
        source = pillow.open(io.BytesIO(data))
    except Exception as error:  # noqa: BLE001 - Pillow 抛出的异常类型很多
        raise PrepareError(f"原图无法解码：{error}") from error

    try:
        fmt = (source.format or "").upper()
        if fmt not in _ALLOWED_FORMATS:
            raise PrepareError(f"不支持的原图格式 {fmt or '未知'}，仅支持 JPEG/PNG/WebP")

        # 多帧（APNG / 动态 WebP）必须在完整解码前拒绝：后续 resize + 编码只处理
        # 当前帧，会把动图静默压成静态首帧，用户看到的内容与原图不符。
        if _frame_count(source) > 1:
            raise PrepareError("原图包含多帧（动图），本能力只处理单帧图片，请先转成静态图")

        width, height = source.size
        if not pixel_within_budget(width, height):
            raise PrepareError(
                f"原图 {width}x{height} 超出服务端准入（最多 {MAX_SOURCE_PIXELS} 像素、"
                f"比例 1:{MAX_ASPECT_RATIO}–{MAX_ASPECT_RATIO}:1），请先缩小或调整比例"
            )

        # 尺寸预算已通过，此时才完整解码。
        source.load()
    except PrepareError:
        source.close()
        raise
    except Exception as error:  # noqa: BLE001
        source.close()
        raise PrepareError(f"原图无法解码：{error}") from error

    return source


def _frame_count(source) -> int:
    """返回图片的帧数；无帧信息的静态图按 1 帧处理。

    两种容器用不同属性暴露帧数：APNG 走 `n_frames`，动态 WebP 也认 `n_frames`，
    但部分 Pillow 版本对 WebP 只给 `is_animated`。两者都读，任一判定为多帧即拒绝。
    """
    frames = getattr(source, "n_frames", 1)
    if isinstance(frames, int) and frames > 1:
        return frames
    if getattr(source, "is_animated", False):
        return 2  # 只需区分「是否多帧」，具体帧数无关
    return 1


def _encode_candidates(pillow, source) -> PreparedImage:
    """按长边候选依次编码，返回首个满足预算的结果。

    首个候选允许与原图等尺寸：字节超预算的原因可能只是未压缩的元数据或编码
    参数，而不是像素太多。重编码一次即可达标时不该直接拒绝。
    """
    source_width, source_height = source.size
    is_png = (source.format or "").upper() == "PNG"
    attempts: list[tuple[int, int, int]] = []
    # 原尺寸候选只允许出现一次：后续档位必须真的更小，否则三次预算会被同一个
    # 尺寸重复消耗掉。
    tried_source_size = False

    for long_side in _CANDIDATE_LONG_SIDES:
        target_width, target_height = _fit_within(source_width, source_height, long_side)
        same_as_source = target_width >= source_width and target_height >= source_height
        if same_as_source:
            if tried_source_size:
                continue
            tried_source_size = True
        if not _candidate_acceptable(target_width, target_height, source_width, source_height):
            continue

        resized = source.resize((target_width, target_height), pillow.LANCZOS)
        try:
            encoded = _encode(resized, is_png)
        finally:
            resized.close()

        attempts.append((target_width, target_height, len(encoded)))
        if len(encoded) <= MAX_WORK_IMAGE_BYTES:
            return PreparedImage(
                data=encoded,
                width=target_width,
                height=target_height,
                source_width=source_width,
                source_height=source_height,
                encoded_bytes=len(encoded),
                attempts=attempts,
            )

    detail = "、".join(f"{w}x{h}={n}B" for w, h, n in attempts) or "无可用的缩小候选"
    raise PrepareError(
        f"原图无法在 {len(_CANDIDATE_LONG_SIDES)} 次尝试内压缩到 "
        f"{MAX_WORK_IMAGE_BYTES // (1024 * 1024)} MiB 以内（{detail}），请先自行缩小"
    )


def _fit_within(width: int, height: int, long_side: int) -> tuple[int, int]:
    """等比缩到长边不超过 long_side，不放大。"""
    longest = max(width, height)
    if longest <= long_side:
        return width, height
    scale = long_side / longest
    return max(1, round(width * scale)), max(1, round(height * scale))


def _candidate_acceptable(
    target_width: int, target_height: int, source_width: int, source_height: int
) -> bool:
    """候选必须仍满足服务端准入，且不会被服务端二次放大。"""
    if target_width <= 0 or target_height <= 0:
        return False
    if target_width * target_height < MIN_ACCEPTABLE_PIXELS:
        return False
    if not pixel_within_budget(target_width, target_height):
        return False
    # 不放大：任一边大于原图说明取整出了问题，直接跳过该候选。
    return target_width <= source_width and target_height <= source_height


def _encode(image, is_png: bool) -> bytes:
    """按原图格式编码；PNG 保留透明通道，不转成不透明 JPEG。

    编码异常统一包装为 PrepareError：裸 OSError 会绕过候选循环，让调用方看到
    与「压不下去」无关的底层错误。
    """
    buffer = io.BytesIO()
    try:
        if is_png:
            image.save(buffer, format="PNG")
        else:
            image.save(
                buffer,
                format="JPEG",
                quality=_JPEG_QUALITY,
                subsampling=_JPEG_SUBSAMPLING,
                optimize=_JPEG_OPTIMIZE,
            )
    except Exception as error:  # noqa: BLE001 - Pillow 编码异常类型不统一
        raise PrepareError(f"工作图编码失败：{error}") from error
    return buffer.getvalue()


def scale_coordinate(value: int, source_length: int, target_length: int) -> int:
    """把原图像素坐标换算到工作图坐标。

    使用整数 half-up，与 Go 的 math.Round 对正数一致（Python 的 round 是银行家
    舍入，0.5 会舍到偶数，不能直接用）。公式保证合法坐标始终落在目标区间内：

        mapped = (2*value*target + source) // (2*source)

    原右边界精确映射到 target，不会出现 target+1，因此不需要夹紧；真出现越界说明
    参数或实现有问题，应报告失败而不是静默修正。
    """
    if source_length <= 0 or target_length <= 0:
        raise PrepareError("坐标换算需要正的原图与工作图尺寸")
    if value < 0 or value > source_length:
        raise PrepareError(f"原图坐标 {value} 超出 [0,{source_length}]")
    return (2 * value * target_length + source_length) // (2 * source_length)


def scale_bbox(
    bbox: list[int], source_width: int, source_height: int, target_width: int, target_height: int
) -> list[int]:
    """换算一个像素 bbox，并验证换算后仍未退化。

    原坐标必须先合法；不能靠截断或夹紧把非法选区「修好」。
    """
    if len(bbox) != 4:
        raise PrepareError("bbox 必须包含 4 个整数")
    x1, y1, x2, y2 = bbox
    if x1 < 0 or y1 < 0 or x2 > source_width or y2 > source_height or x1 >= x2 or y1 >= y2:
        raise PrepareError(
            f"bbox [{x1},{y1},{x2},{y2}] 在原图 {source_width}x{source_height} 上非法"
        )

    mapped = [
        scale_coordinate(x1, source_width, target_width),
        scale_coordinate(y1, source_height, target_height),
        scale_coordinate(x2, source_width, target_width),
        scale_coordinate(y2, source_height, target_height),
    ]
    if mapped[0] >= mapped[2] or mapped[1] >= mapped[3]:
        raise PrepareError(
            f"区域在缩小后过小（bbox {bbox} → {mapped}），请重新选择区域"
        )
    # 服务端还会把工作图 bbox 量化到 0–1000，两层舍入叠加可能再次退化。
    if not _survives_normalization(mapped[0], mapped[2], target_width) or not (
        _survives_normalization(mapped[1], mapped[3], target_height)
    ):
        raise PrepareError(
            f"区域在服务端归一化后过小（bbox {bbox}），请重新选择区域"
        )
    return mapped


def _survives_normalization(low: int, high: int, length: int) -> bool:
    """模拟服务端 scalePixelToNormalized（math.Round 到 0–1000）后是否仍有面积。"""
    if length <= 0:
        return False
    scaled_low = int(math.floor(low * 1000 / length + 0.5))
    scaled_high = int(math.floor(high * 1000 / length + 0.5))
    return scaled_low < scaled_high


# ── instruction_blocks 的 bbox 改写 ──────────────────────────────────────────
#
_BBOX_RE = re.compile(r"<bbox\s*>\s*([^<]*?)\s*</bbox\s*>", re.IGNORECASE)

_BBOX_INT_RE = re.compile(r"-?[0-9]+\Z")


def rewrite_instruction_bboxes(
    raw: str, source_width: int, source_height: int, target_width: int, target_height: int
) -> str:
    """把 instruction_blocks 里的像素 bbox 换算到工作图坐标。

    任一处换算失败都整体报错：静默跳过会让模型收到部分错位的选区，比直接失败更
    难排查。
    """
    if not raw:
        return raw

    def replace(match: re.Match[str]) -> str:
        bbox = _parse_bbox_text(match.group(1))
        mapped = scale_bbox(bbox, source_width, source_height, target_width, target_height)
        return "<bbox>" + " ".join(str(value) for value in mapped) + "</bbox>"

    return _BBOX_RE.sub(replace, raw)


def _parse_bbox_text(text: str) -> list[int]:
    fields = text.split()
    if len(fields) != 4:
        raise PrepareError(f"bbox 必须包含 4 个整数，实际为 {text!r}")
    values: list[int] = []
    for field in fields:
        if not _BBOX_INT_RE.match(field):
            raise PrepareError(f"bbox 内容非法：{field!r} 不是整数（原内容 {text!r}）")
        values.append(int(field))
    return values
