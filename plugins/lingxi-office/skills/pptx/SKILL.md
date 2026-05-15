---
name: pptx
description: "当需要执行操作 PPT/幻灯片 的行为时使用本技能，包括：创建或生成幻灯片、演示文稿，读取/解析/提取现有 .pptx 文件中的内容，编辑PPT版式与内容、套用模板与布局等操作对象或产物为PPT的行为。"

---

# PPTX 技能

## Overview

本技能支持 PPT 相关的多类核心操作：**读取**现有 `.pptx` 文件并提取其结构化内容、**创建**全新的演示文稿、**编辑**现有 PPT 内容。

## Quick Start

在执行任何 PPTX 任务前，先根据用户意图判断任务类型：

| 用户意图                                                              | 任务类型 | 对应流程 |
| --------------------------------------------------------------------- | -------- | -------- |
| 打开 / 解析 / 提取现有 PPT 内容                                       | 读取 PPT | Task 1   |
| 根据内容、搜索到的资料 新建 / 生成 / 制作演示文稿                     | 创建 PPT | Task 2   |
| 修改PPT内容、增删PPT页面                                            | 编辑PPT  | Task 3   |
| 基于用户的 PPT （上传或生成完），生成一份演讲稿                        | 创建 PPT 讲稿  | Task 4   |

---
## Task 1：读取 PPT

**适用场景：** 用户提供现有 `.pptx` 文件，需要提取文字、结构或布局信息，回答用户问题。

### 读取流程
详见 skills/pptx/read_ppt.md

---

## Task 2：创建 PPT

**适用场景：** 从零构建基于 HTML 的演示文稿（PPT）。关键词：'做PPT'、'做演示'、'做幻灯片'、'做汇报'、'制作演示文稿'、'make slides'、'create presentation'

- **如果用户未明确指定设计方案**：使用 `python_cell_exec` 工具读取 `skills/pptx/design_explore.md` 进行设计方案探索。
- **如果用户已明确指定或要求跳过设计方案探索**：直接使用 `python_cell_exec` 工具读取 `skills/pptx/gen_ppt.md` 进入生成阶段。

---

## Task 3：编辑PPT
适用场景： 用户提供现有 .pptx 文件，需要对其进行内容修改、增删页面、调整顺序等编辑操作。
使用`python_cell_exec` 读取 skills/pptx/pptxedit.md 了解pptx编辑的详细指南

第 1 步：读取并分析现有 PPT

第 2 步：执行编辑操作
参考编辑操作指南中列出的编辑操作进行编辑。

第 3 步：保存输出
将编辑好的pptx文件保存到<OUTPUT_ROOT>/<文档名>.pptx

---

## Task 4：创建 PPT 讲稿

**适用场景：** 基于用户的 `.pptx` （上传或生成完），生成一份演讲稿。关键词：'演讲稿'、'讲稿'、'演讲备注'、'讲注'、'发言稿'、'试讲稿'

使用 `python_cell_exec` 读取 skills/pptx/ppt_speech_writer.md 了解完整流程
