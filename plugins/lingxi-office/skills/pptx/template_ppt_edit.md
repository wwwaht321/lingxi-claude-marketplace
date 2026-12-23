# 做同款：编辑路线

本文只处理 `page-plan.md` 中路线为「编辑」的页：在模板原始 OOXML 上整页继承同角色页，改字、换图、删改元素。产物是 `edit/build/`、`edit/build-manifest.json` 和 `edit/edit_part.pptx`。

流程概括：按编辑页搭骨架 → 只修改 `pages/` → 用 `apply-flat` 写回 → 打包与截图验收。

## 执行约束

- **保持既定路线**：已在 `page-plan.md` 中规划为编辑的页面必须按编辑路线完成。若替换文字明显超出原文本框容量，则按 3.3 精简文案，不得因此改走生成路线。
- **沿用指定来源页**：每个编辑页均以 `page-plan.md` 指定的来源页为唯一基础，在该页现有结构上完成修改；不得重构主体区或从其他页面引入组件。
- **保留共享元素**：不得修改、删除或移动模板的共享设计元素。背景、页眉页脚和固定装饰必须保留，字号、配色和字体继续沿用模板。Logo、品牌名称等品牌标识应单独判断：与目标品牌一致或用户要求保留时继续使用；明显不符时应统一删除或替换。
- **执行计划改动**：只处理 `page-plan.md`「计划改动」中列明的内容，未列入修改或删除范围的元素全部保留。
- **限定操作方式**：允许修改文字、替换图片和小幅调整位置。功能页可删除多余模块或用 `copyOf` 复制同类模块；内容页中的文字仅在现有段落内修改，段落结构及 span 格式保持不变。
- **限定编辑范围**：所有页面改动只写入 `edit/pages/`，禁止直接编辑 `template/raw/`、`template/flat/`、`edit/skeleton/`、`edit/skeleton-flat/` 和 `edit/build/`。页面骨架由 `make-skeleton` 生成，修改由 `apply-flat` 写回 OOXML。

## 目录

```
edit/
├── skeleton/             # 按编辑页来源拼好的初版
├── skeleton-flat/        # 骨架摊平结果：slide-NN.xml 的 NN 是目标页码，跳过生成页
├── pages/                # 从 skeleton-flat/ 复制出来、模型修改的副本
├── build/                # apply-flat 生成：skeleton/ 的副本 + 所有改动
├── build-manifest.json   # build 每一页来自哪个文件
└── edit_part.pptx        # 由 build/ 打包
```

按第一到第五步顺序执行。第三步按批次读取并修改全部待编辑页面，完成后再进入第四步；不得按单页循环执行准备、读取、修改、写回和验收。

## 第一步：构建页面骨架

`--pages` 按目标页升序列出 `page-plan.md` 中每个编辑行的 `目标页:来源页`，逐行照抄，跳过生成行：

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" make-skeleton --template-dir "<ppt-dir>/template" --edit-dir "<ppt-dir>/edit" --pages 1:1,2:2,3:3,4:6,7:8
```

它按页序复制、排列来源页，删掉未列出的模板页，在 `edit/` 下生成 `skeleton/` 和 `skeleton-flat/`。

**核对页序**：将命令输出的全部「目标页 ← 模板页」映射与 `page-plan.md` 中的编辑行整体比对，目标页、来源页和数量必须完全一致。不一致时修正 `--pages` 并重跑；核对通过前不得进入第二步。

## 第二步：复制待编辑页面

把需要修改的编辑页复制到 pages/，原样沿用模板的页面无需复制：
```bash
mkdir -p "<ppt-dir>/edit/pages"
for n in 01 02 03 04; do cp "<ppt-dir>/edit/skeleton-flat/slide-$n.xml" "<ppt-dir>/edit/pages/"; done
```

## 第三步：编辑页面

**编辑前必读**：全文阅读 `reference/flat-format.md`，了解页面结构及可写回的改动规则后，再读取和修改页面。

### 3.1 批量读取页面

按批次并行发出多个 `file(action=read)` 调用，读取全部待改页；已经读取的页面不要重复读取。

### 3.2 批量修改页面

按 `page-plan.md` 的「计划改动」修改页面：
- 目录项、章节页必须与大纲的章节集合、名称和顺序一致。
- 每页对应一个 `file(action=edit, ...)` 调用；该页的全部改动统一写入同一个 `edits` 列表，不得按单项改动拆分调用。
- 每项 `find` 在该页必须唯一：从 `<shape id="…"` 那一行开始写，一直写到要改的位置。
- 不得使用 `file(action=write, ...)` 整体重写页面文件，以免产生计划外改动。
- 按批次提交多页的编辑调用，直至完成全部页面。

### 3.3 文案精简（防溢出）

初次改字前以及第五步验收发现文字溢出、异常换行、出框遮挡时，**只允许精简文案**（不改字号、不改 `wrap`/`autoFit`、不靠删共享元素或大挪布局腾地方）。

对照文本框尺寸、原占位长度与新文案，先判定精简力度再写入。若预计原文无法容纳，应在写入前完成精简，不得先写入明显超量的文本再反复试改：

| 力度 | 何时选用 | 怎么做 |
|---|---|---|
| **少量精简** | 略超：大约多半行～一行，或字数大约多出占位约 20% 以内 | 删修饰词、合并短句，保留专名、数字与结论 |
| **大幅精简** | 明显超：多行溢出、标题远长于占位，或目测两行内仍塞不进 | 直接压缩至与文本框容量匹配的长度，不采用多轮小幅试探；长标题可改为短标题，次要信息可并入其他已有文本框或删除非关键信息 |

## 第四步：写回修改并核对

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" apply-flat build --edit-dir "<ppt-dir>/edit"
```

每次执行都会以 `skeleton/` 覆盖 `build/`，再将 `pages/` 中的改动写回；修改 `pages/` 后可直接重跑本步。
命令失败时，不得继续使用或打包当前 `build/`；按错误信息处理后重跑，不得绕过 `apply-flat` 的写回限制。若错误涉及段落或格式结构，应恢复模板原有结构，并通过精简文案适配现有版式。

构建成功后，命令按目标页列出实际改动和对应的模板来源，并将页码对照写入 `build-manifest.json`。进入第五步前，必须完成以下三项核对：
1. **页序与来源**：`build-manifest.json` 每页的目标页（`target`）与来源页（`template`）= `page-plan.md` 的编辑路线各行；
2. **无漏改**：`page-plan.md`「计划改动」中列明的内容必须全部出现在命令输出中；
3. **未动共享元素**：对照 `template_analysis.md`「各页 id」，该页来源页的共享元素 id 不得出现在删除或修改列表里。

发现漏改或误动共享元素时，返回第三步分批修改 `pages/` 并重跑本步；全部核对通过后再进入第五步。

## 第五步：打包与视觉检查

### 5.1 打包演示文稿

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" pack "<ppt-dir>/edit/build" -o "<ppt-dir>/edit/edit_part.pptx"
```

### 5.2 导出页面截图

本地客户端使用 WPSCLI 前，先完整阅读 [render-pptx.md](render-pptx.md)，按其中的可用性、目录授权和 `brief` 指引执行。云端使用下方 `export-screenshots`，不调用 WPSCLI。

批量导出 `edit_part.pptx` 的全部幻灯片截图，再按页序拼成联系表。WPSCLI 的 `-o` 指定已创建的输出目录，根据命令返回结果确认实际生成的 PNG 文件名及其对应页序，不要假定固定文件名；页序是 `edit_part.pptx` 内页序，不是目标页码：

```bash
mkdir -p "<ppt-dir>/screenshots/edit"
# slide_NNN.png 的 NNN 是 edit_part.pptx 内页序，不是目标页码
wpscli ppt export "<ppt-dir>/edit/edit_part.pptx" \
  --format png \
  -o "<ppt-dir>/screenshots/edit"
# WPSCLI 导出失败或云端环境，改用 export-screenshots 导出整套：
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" export-screenshots "<ppt-dir>/edit/edit_part.pptx" -o "<ppt-dir>/screenshots/edit"
# 联系表：按页码顺序每 4 张一批（2×2），逐个列出实际生成的截图路径
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" image-grid \
  "<ppt-dir>/screenshots/edit/<第1页实际PNG文件名>" … "<ppt-dir>/screenshots/edit/<第4页实际PNG文件名>" \
  -o "<ppt-dir>/screenshots/edit/contact_sheet_01.png"
```

### 5.3 视觉检查

使用 `view_image` 查看全部联系表（超过 5 张时分批传入），并对照 `page-plan.md`「计划改动」逐页核对。对于联系表中无法确认的细节，再查看对应的单页原图。检查以下内容：
- 文字排版：不得出现溢出、异常换行、越界、遮挡或裁切；
- 模板残留：不得保留占位文字、旧文案或计划删除的模块；
- 图片替换：替换后的图片必须与计划一致，不得出现拉伸、错位或异常裁切；
- 章节一致性：目录项、章节页和页内导航的章节集合、名称及顺序必须与大纲一致。

发现问题后，先汇总全部问题页，并根据 `build-manifest.json` 中的 `page` → `target` 映射定位对应的 `pages/slide-NN.xml`。按批次修改 `pages/`：文字溢出按 `3.3` 判定精简力度，模板残留、图片替换错误等问题按检查结果修正。
全部批次修改完成后，统一重跑第四步、5.1 和 5.2 进行复核。使用 WPSCLI 时，重新批量导出整套截图。每页最多返修 2 轮。

编辑路线完成后，回到 `template_ppt.md`；有生成页时继续生成路线，否则进入第五步合并。
