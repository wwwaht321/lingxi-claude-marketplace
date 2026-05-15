#!/usr/bin/env python3
"""视觉识别增强工具集

提供图片分析、OCR、格式转换、信息提取等功能。

用法:
    python vision_tools.py analyze <image_path>              # 综合图片分析
    python vision_tools.py ocr <image_path>                 # OCR 文字识别
    python vision_tools.py ocr_table <image_path>           # OCR 表格识别
    python vision_tools.py compare <img1> <img2>            # 图片对比
    python vision_tools.py convert <input> <output> [fmt]   # 格式转换
    python vision_tools.py resize <input> <output> <WxH>    # 缩放
    python vision_tools.py screenshot <output>              # 屏幕截图
    python vision_tools.py info <image_path>                # 图片元信息
"""

import sys
import os

def analyze_image(image_path):
    """综合图片分析 - 使用 PIL 获取基础信息，输出描述"""
    from PIL import Image
    import json

    img = Image.open(image_path)
    info = {
        "file": os.path.basename(image_path),
        "size": img.size,  # (width, height)
        "mode": img.mode,  # RGB, RGBA, L, etc.
        "format": img.format,
        "dpi": img.info.get("dpi", "N/A"),
        "file_size_bytes": os.path.getsize(image_path),
    }

    # 计算颜色统计
    if img.mode == "RGB" or img.mode == "RGBA":
        from PIL import ImageStat
        stat = ImageStat.Stat(img)
        info["mean_rgb"] = [round(v, 1) for v in stat.mean[:3]]
        info["stddev_rgb"] = [round(v, 1) for v in stat.stddev[:3]]

    # 检查是否有 EXIF
    exif = img.getexif()
    if exif:
        exif_data = {}
        from PIL.ExifTags import TAGS
        for tag_id, value in exif.items():
            tag = TAGS.get(tag_id, tag_id)
            if isinstance(value, bytes):
                try:
                    value = value.decode()
                except:
                    value = f"<binary {len(value)} bytes>"
            exif_data[str(tag)] = str(value)[:100]
        info["exif"] = exif_data

    print(json.dumps(info, indent=2, ensure_ascii=False))
    return info

def ocr_image(image_path, lang="chi_sim+eng"):
    """OCR 文字识别"""
    try:
        import pytesseract
        from PIL import Image

        img = Image.open(image_path)
        # 预处理：转灰度、二值化
        if img.mode != "L":
            img = img.convert("L")

        text = pytesseract.image_to_string(img, lang=lang, config="--psm 6")
        print(text)
        return text
    except ImportError:
        print("需要安装 pytesseract: pip install pytesseract")
        print("还需要系统安装 Tesseract OCR: brew install tesseract tesseract-lang")
        return None

def ocr_table(image_path):
    """OCR 表格识别"""
    try:
        import pytesseract
        from PIL import Image
        import csv
        import io

        img = Image.open(image_path)
        # 使用 Tesseract 的表格模式
        data = pytesseract.image_to_string(img, lang="chi_sim+eng", 
                                           config="--psm 6 --oem 3 -c tessedit_create_tsv=1")
        print(data)
        return data
    except ImportError as e:
        print(f"缺少依赖: {e}")
        print("pip install pytesseract && brew install tesseract tesseract-lang")
        return None

def compare_images(img1_path, img2_path):
    """对比两张图片的差异"""
    from PIL import Image, ImageChops, ImageStat
    import numpy as np

    img1 = Image.open(img1_path).convert("RGB")
    img2 = Image.open(img2_path).convert("RGB")

    if img1.size != img2.size:
        # 调整到相同尺寸
        img2 = img2.resize(img1.size, Image.LANCZOS)

    diff = ImageChops.difference(img1, img2)
    stat = ImageStat.Stat(diff)

    total_pixels = img1.size[0] * img1.size[1]
    changed_pixels = sum(1 for p in diff.getdata() if max(p) > 10)
    diff_ratio = changed_pixels / total_pixels

    result = {
        "image1": os.path.basename(img1_path),
        "image2": os.path.basename(img2_path),
        "image1_size": img1.size,
        "image2_size_before_resize": Image.open(img2_path).size,
        "changed_pixels": changed_pixels,
        "total_pixels": total_pixels,
        "diff_ratio": f"{diff_ratio:.4%}",
        "mean_diff": round(stat.mean[0], 2),
        "max_diff": round(stat.extrema[0][1], 2),
    }

    import json
    print(json.dumps(result, indent=2))

    # 保存差异图
    diff_path = os.path.splitext(img1_path)[0] + "_diff.png"
    diff.save(diff_path)
    print(f"\n差异图已保存: {diff_path}")

    return result

def convert_image(input_path, output_path, quality=85):
    """格式转换"""
    from PIL import Image

    img = Image.open(input_path)
    ext = os.path.splitext(output_path)[1].lower()

    # 根据目标格式处理
    if ext in (".jpg", ".jpeg"):
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGB")
        img.save(output_path, "JPEG", quality=quality, optimize=True)
    elif ext == ".png":
        img.save(output_path, "PNG", optimize=True)
    elif ext == ".webp":
        if img.mode in ("RGBA", "P"):
            img = img.convert("RGBA")
        img.save(output_path, "WEBP", quality=quality)
    elif ext == ".bmp":
        img.save(output_path, "BMP")
    elif ext == ".gif":
        img.save(output_path, "GIF")
    elif ext in (".tiff", ".tif"):
        img.save(output_path, "TIFF")
    else:
        print(f"不支持的目标格式: {ext}")
        return

    orig_size = os.path.getsize(input_path)
    new_size = os.path.getsize(output_path)
    ratio = (1 - new_size / orig_size) * 100 if orig_size > 0 else 0
    print(f"✅ {input_path} -> {output_path}")
    print(f"   原始: {orig_size:,} bytes -> 新: {new_size:,} bytes ({ratio:+.1f}%)")

def resize_image(input_path, output_path, size_str):
    """缩放图片"""
    from PIL import Image

    img = Image.open(input_path)
    w, h = [int(x) for x in size_str.split("x")]
    img_resized = img.resize((w, h), Image.LANCZOS)
    img_resized.save(output_path)
    print(f"✅ {img.size} -> {(w, h)} 保存到 {output_path}")

def screenshot(output_path):
    """屏幕截图"""
    try:
        import subprocess
        # macOS screencapture
        result = subprocess.run(["screencapture", "-x", output_path], capture_output=True, text=True)
        if result.returncode == 0:
            print(f"✅ 截图已保存: {output_path}")
        else:
            print(f"截图失败: {result.stderr}")
    except Exception as e:
        print(f"截图失败: {e}")

def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "analyze":
        analyze_image(sys.argv[2])
    elif cmd == "ocr":
        ocr_image(sys.argv[2])
    elif cmd == "ocr_table":
        ocr_table(sys.argv[2])
    elif cmd == "compare":
        if len(sys.argv) < 4:
            print("用法: vision_tools.py compare <img1> <img2>")
            sys.exit(1)
        compare_images(sys.argv[2], sys.argv[3])
    elif cmd == "convert":
        if len(sys.argv) < 4:
            print("用法: vision_tools.py convert <input> <output> [quality]")
            sys.exit(1)
        quality = int(sys.argv[4]) if len(sys.argv) > 4 else 85
        convert_image(sys.argv[2], sys.argv[3], quality)
    elif cmd == "resize":
        if len(sys.argv) < 5:
            print("用法: vision_tools.py resize <input> <output> <WxH>")
            sys.exit(1)
        resize_image(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "screenshot":
        output = sys.argv[2] if len(sys.argv) > 2 else "screenshot.png"
        screenshot(output)
    elif cmd == "info":
        analyze_image(sys.argv[2])
    else:
        print(f"未知命令: {cmd}")
        print(__doc__)

if __name__ == "__main__":
    main()
