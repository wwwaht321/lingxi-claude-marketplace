---
name: pdf
metadata:
  version: "4.2.2"
description: 处理或创建 PDF。已有 PDF 按对应命令处理，本地 PDF 转 PNG 优先使用 WPSCLI；从零创建标准 A4 文档时按创建指南，以显式分页 HTML 与 Print CSS 创建，由脚本核对源页面与最终 PDF，不进行模型逐页看图验收。
---


# PDF 处理指南

新 PDF 必须使用本包的 `pdf-builder/scripts/pdf_builder.sh build` 构建和验收。仅支持标准 A4 显式分页文档，先读 `pdf-builder/references/script-qc.md`。

**新 PDF 的停止规则：** `agentAction.action: "deliver"` 后立即交付正式 PDF，结束任务。不得再用本页的 `pdf.sh render`、`wpscli pdf export`、截图/读图工具或其他方式把 PDF 页图送给模型（包括抽查），不得因美观、留白或非阻断告警再改稿重建。`repair_source` 只按明确 fail 证据修复，最多三轮；`stop` 报告限制并停止。原始照片选材可看图，与生成后的 PDF 验收不同。

中文 PDF 必须在写 HTML 前运行 `doctor --check-fonts` 并选择实际确认的字体及常规/粗体字重；同环境结果可复用。Noto 不是必备字体。HTML 首选字体与 build 的 `--font` 必须一致，不得删除全部字体检查参数规避失败；见 `pdf-builder/references/workflow.md`。

构建会自动执行源页面预检及 PDF 质量验收；失败时按报告处置，不删除检查项或跳过验收。

## 场景路由

| 场景 | 处理方式 |
|---|---|
| **从零创建新的 PDF** | 必须先读取 [create-pdf.md](create-pdf.md)，按 HTML-first 工作流构建和验证 |
| **读取或修改用户提供的已有 PDF** | 使用下述对应命令；本地 PDF 转 PNG 按 WPSCLI 规则执行 |
| **修改本技能先前创建且保留 `.src/` 的 PDF** | 回到 [create-pdf.md](create-pdf.md)，修改源 HTML 后重新构建 |

不要用下述页面操作命令代替新 PDF 的创建流程，也不要直接修补由 pdf-builder 生成的 PDF 二进制。

创建或重建 PDF 时，按创建指南运行一次 `doctor --check-fonts`；相同环境复用结果并继续使用本包 Shell 入口。环境失败直接报告，不反复探测或更换执行环境。已有 PDF 的 `pdf.sh` 操作无需这一步。

交付、修复或停止以构建结果的 `agentAction.action` 为准。正常构建可以不保存页图。保留候选和历史产物，不覆盖已有 PDF；发布或环境失败不重渲染，清理告警不触发重建。内容真实性、图文语义和审美不属于脚本通过承诺。

创建 PDF 的图片预处理、JSON 摘要及自写辅助脚本也使用 `pdf-builder/scripts/pdf_tools.sh` / `pdf_python.sh`，详见 `pdf-builder/references/python-tools.md`。不要在 doctor 成功后换回裸 `python`/`python3` 反复探测解释器，或用末尾 `echo` 掩盖真实退出码。

下述命令用于用户要求的已有 PDF 处理任务。本地客户端将本地 PDF 渲染为 PNG 时优先使用 PATH 中的 `wpscli`，失败后使用原有 `pdf.sh render`。其他 PDF 操作均通过 bash 工具调用 `$SKILL_PATH_BASH/pdf/scripts/pdf.sh` 完成，无需手写 Python 代码。

## 命令速查

| 任务 | 命令 / 路由 | 底层实现 |
|------|------|--------|
| 从零创建新 PDF | 读取 [create-pdf.md](create-pdf.md) | HTML + Print CSS + 脚本验收 |
| 查看基本信息 | `pdf.sh info` | pypdf |
| 获取总页数 | `pdf.sh page-count` | pypdf |
| 提取文本（精准） | `pdf.sh extract-text` | pdfplumber |
| 提取文本（快速/损坏文件） | `pdf.sh extract-text --fast` | pypdf |
| 提取表格（JSON/CSV） | `pdf.sh extract-table` | pdfplumber |
| 拆分 PDF | `pdf.sh split` | pypdf |
| 合并多个 PDF | `pdf.sh merge` | pypdf |
| 删除指定页面 | `pdf.sh delete-pages` | pypdf |
| 旋转页面 | `pdf.sh rotate` | pypdf |
| 裁剪页面 | `pdf.sh crop` | pypdf |
| 添加整页水印 | `pdf.sh watermark` | pypdf |
| 压缩 PDF 体积 | `pdf.sh compress` | pypdf |
| 加密 | `pdf.sh encrypt` | pypdf |
| 解密 | `pdf.sh decrypt` | pypdf |
| 渲染为图片（PNG） | 本地客户端优先 `wpscli pdf export`；云端或失败时使用 `pdf.sh render` | WPSCLI / pypdfium2 |
| 提取内嵌图片 | `pdf.sh extract-images` | pypdf + Pillow |
| 扫描版 OCR 转 Markdown | `pdf.sh to-md` | pdf-to-md |
| 批量处理 | `pdf.sh batch` | — |

---

## 一、信息查询

### 查看 PDF 基本信息

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" info /path/to/doc.pdf
```

输出页数、首页尺寸、加密状态、标题、作者等元数据。

### 获取总页数

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" page-count /path/to/doc.pdf
```

仅输出数字，适合脚本管道使用。

---

## 二、文本提取

### 精准提取（pdfplumber）

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" extract-text /path/to/doc.pdf
```

### 指定页码提取

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" extract-text /path/to/doc.pdf --pages 1,3,5-7
```

### 快速模式（pypdf，适用于损坏文件）

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" extract-text /path/to/doc.pdf --fast
```

### 提取表格

```bash
# 提取第 1 页表格（JSON 格式）
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" extract-table /path/to/doc.pdf

# 指定页码，输出 CSV 格式
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" extract-table /path/to/doc.pdf --page 3 --format csv
```

### 扫描版 OCR 转 Markdown

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" to-md /path/to/scan.pdf -o /output/dir
```

适用于扫描版 PDF（extract-text 无法提取内容时使用），输出 Markdown + 图片文件。

---

## 三、页面操作

### 拆分为单页文件

```bash
# 全部页面拆分
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" split /path/to/doc.pdf -o /output/dir

# 只拆分指定页码（支持逗号、范围）
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" split /path/to/doc.pdf -o /output/dir --pages 1,3,5-7
```

### 合并多个 PDF

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" merge file1.pdf file2.pdf file3.pdf -o merged.pdf
```

### 删除指定页面

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" delete-pages /path/to/doc.pdf -o output.pdf --pages 1,3,5-7
```

### 旋转页面

```bash
# 全部旋转 90°
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" rotate /path/to/doc.pdf -o output.pdf --angle 90

# 只旋转第 1、3 页
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" rotate /path/to/doc.pdf -o output.pdf --pages 1,3 --angle 180
```

### 裁剪页面

```bash
# 裁剪所有页面（PDF 坐标系：左下角为原点）
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" crop /path/to/doc.pdf -o cropped.pdf --bbox 50,50,550,750

# 只裁剪指定页
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" crop /path/to/doc.pdf -o cropped.pdf --bbox 0,0,300,400 --pages 1,3
```

> 注意：`--bbox` 使用 PDF 原生坐标系（左下角为原点，y 向上），与屏幕坐标（左上角原点，y 向下）方向相反。

### 添加水印

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" watermark /path/to/doc.pdf -o output.pdf --watermark watermark.pdf
```

水印 PDF 的第一页将叠加到每页上方。可用 reportlab 生成透明文字水印 PDF 后再合入。

---

## 四、压缩

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" compress /path/to/doc.pdf -o compressed.pdf
```

压缩内容流并移除冗余对象，输出原始大小与压缩后大小。

---

## 五、安全

### 加密

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" encrypt /path/to/doc.pdf -o encrypted.pdf --password mypass123
```

### 解密

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" decrypt /path/to/encrypted.pdf -o decrypted.pdf --password mypass123
```

---

## 六、转换与导出

### 渲染为图片

本节用于用户要求的已有 PDF 转图片任务，不参与新 PDF 的脚本验收。新 PDF 由 `pdf-builder` 完成 PDFium 检查和发布，成功后按 `agentAction` 立即交付，不额外导出页图给模型。

先根据当前运行环境判断客户端类型。仅本地客户端处理本地 PDF 时优先使用 PATH 中的 `wpscli`；云端直接使用下方原有 `pdf.sh render` 方案。使用 WPSCLI 时工作目录、输入文件和输出目录必须位于工作区内；文件在工作区外时，先使用 `cp` 将其复制到工作区。WPSCLI 不会自动创建输出目录，执行导出前必须先在工作区内使用 `mkdir -p` 创建。调用 WPSCLI 时优先使用带引号的当前平台原生绝对路径。

通过 `bash` 调用 `wpscli` 时，工具参数 `brief` 必须包含“WPS 原生能力”，具体文案按本次操作生成，例如 `brief="使用 WPS 原生能力导出PNG 预览"`。与 `cd`、`mkdir` 等命令组合时仍描述 WPSCLI 的主要操作；仅执行辅助命令或改用 `pdf.sh render` 时不要套用该文案。`brief` 是工具参数，不是命令行参数，不提前声称操作已完成。

WPSCLI 当前仅支持 `doc`、`sheet`、`ppt`、`pdf` 四种 PNG 导出；macOS 前置目录授权按下文执行。

可按需执行 `wpscli --help` 或 `wpscli --version`，这两条命令均不接受额外参数。

**macOS 前置授权**：本地 macOS 客户端在本任务首次导出前，先通过 PATH 中的代理执行以下命令；Windows 跳过此步骤。

```bash
wpscli grant-dir-access "<本次输入和输出所在的已挂载工作区根目录绝对路径>"
```

授权覆盖本次输入和输出的工作区根目录；两者分属不同工作区时分别授权。同一任务内每个目录成功授权一次即可，不要逐页重复授权。目录必须已存在且位于 Broker 已注册的工作区内；不要授权工作区以外的父目录、用户主目录、磁盘根目录或 WPS 安装目录。上传文件先复制到工作区，再授权该工作区。授权命令退出码为 0 后才执行导出；若出现系统授权交互，等待用户完成。授权失败、用户取消或命令不可用时，直接使用下方 `pdf.sh render`，不继续尝试 WPSCLI。授权不会创建输出目录，也不要假定重装 WPS 后旧授权仍然有效。

```bash
mkdir -p "<工作区内输出目录的绝对路径>" && \
wpscli pdf export "<工作区内输入文件的绝对路径>" \
  --format png \
  -o "<工作区内输出目录的绝对路径>"
```

具体导出示例：

```bash
# 导出全部页面
wpscli pdf export "D:\workspace\reports\report.pdf" --format png -o "D:\workspace\reports\shots"
# 仅导出第 1 页
wpscli pdf export "D:\workspace\reports\report.pdf" --format png --page 1 -o "D:\workspace\reports\shots"
```

直接执行 `wpscli`，不要使用 `source`、额外包装脚本或嵌套 Bash。当前 Broker 要求显式传入 `--format png`。

WPSCLI 不可用或首次执行失败时，立即使用原有方案，无需单独说明 WPSCLI 失败。不要提权、重试或重复尝试 WPSCLI，也不要下载或搜索其他 WPSCLI、修改 PATH。云端直接使用原有方案：

```bash
# 全部页面渲染为 PNG（默认 150 DPI）
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" render /path/to/doc.pdf -o /output/dir

# 指定页码和 DPI
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" render /path/to/doc.pdf -o /output/dir --pages 1,3 --dpi 300
```

### 提取内嵌图片

```bash
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" extract-images /path/to/doc.pdf -o /output/dir
```

提取 PDF 中嵌入的所有图片资源，按页码命名保存。

---

## 七、批量处理

对目录下所有 PDF 批量执行某个子命令：

```bash
# 批量压缩
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" batch /path/to/pdf_dir compress -o /output/dir

# 批量旋转 90°
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" batch /path/to/pdf_dir rotate -o /output/dir -- --angle 90

# 指定文件模式
bash "$SKILL_PATH_BASH/pdf/scripts/pdf.sh" batch /path/to/pdf_dir compress -o /output/dir --pattern "report_*.pdf"
```

---

## 注意事项

- **加密 PDF**：`extract-text`、`info` 等操作前需先用 `decrypt` 解密。
- **损坏/结构异常 PDF**：加 `--fast` 参数，底层用 pypdf 的宽容模式读取。
- **扫描版 PDF**：`extract-text` 提取结果为空时，换用 `to-md`（OCR 方案）。

---

# Python 扩展参考

> 当已有 PDF 的 `pdf.sh` 命令无法满足精确坐标、特殊表格识别或自定义叠加层等需求时，可直接用 Python 扩展。从零创建完整 PDF 不使用本节，必须转入 `pdf-builder` 子技能。

## pdfplumber — 精确坐标与复杂表格

底层库：**pdfplumber**

```python
import pdfplumber

with pdfplumber.open("doc.pdf") as pdf:
    page = pdf.pages[0]

    # 逐字符提取含坐标信息
    for char in page.chars[:10]:
        print(f"'{char['text']}' x:{char['x0']:.1f} y:{char['y0']:.1f} font:{char['fontname']}")

    # 复杂布局自定义策略
    tables = page.extract_tables({
        "vertical_strategy": "lines",
        "horizontal_strategy": "lines",
        "snap_tolerance": 3,
        "intersection_tolerance": 15,
    })

    # 可视化调试表格检测结果
    page.to_image(resolution=150).debug_tablefinder().save("debug.png")
```

---

## reportlab — 已有 PDF 的辅助水印与叠加层

从零创建报告、指南、手册等完整 PDF 时，不再以 ReportLab 作为主流程，应转入 `pdf-builder` 子技能。仅在处理已有 PDF、需要生成透明文字水印或精确坐标叠加层时使用 ReportLab，再通过 `pdf.sh watermark` 或 pypdf 合入原文件。

> **中文字体**：ReportLab 默认字体不含中文，生成含中文的辅助叠加层时必须注册目标环境中实际存在的字体，不能硬编码某台机器的字体路径。

---

## pypdfium2 — 渲染为图片

底层库：**pypdfium2**（基于 Chromium PDFium，无需 poppler）

```python
import pypdfium2 as pdfium

pdf = pdfium.PdfDocument("doc.pdf")
for i, page in enumerate(pdf):
    bitmap = page.render(scale=2.0)   # scale=2 约为 192 DPI
    bitmap.to_pil().save(f"page_{i+1}.png")

# 提取文本（纯文字型 PDF）
for i, page in enumerate(pdf):
    print(f"第 {i+1} 页：{page.get_text()[:100]}")
```

---

## pypdf — 批量处理与杂项

底层库：**pypdf**

```python
import glob
from pypdf import PdfReader, PdfWriter

# 批量合并目录下所有 PDF（容错跳过损坏文件）
writer = PdfWriter()
for pdf_file in sorted(glob.glob("input/*.pdf")):
    try:
        for page in PdfReader(pdf_file).pages:
            writer.add_page(page)
    except Exception as e:
        print(f"跳过 {pdf_file}：{e}")
with open("merged_all.pdf", "wb") as f:
    writer.write(f)

# 处理加密 PDF
reader = PdfReader("enc.pdf")
if reader.is_encrypted:
    reader.decrypt("password")

# 提取嵌入图片
from PIL import Image
import io
for page in reader.pages:
    for img_obj in page.images:
        Image.open(io.BytesIO(img_obj.data)).save(f"{img_obj.name}.png")

# 宽容模式读取损坏 PDF
reader = PdfReader("damaged.pdf", strict=False)
```
