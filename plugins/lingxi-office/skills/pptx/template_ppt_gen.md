# 做同款：生成路线

本文只处理 `page-plan.md` 中路线为「生成」的页：参照样式参考页与 `style_report.json`，用 HTML 按内容自由排版，产物是 `gen/gen_part.pptx`。

主要输入：
- `template_analysis.md`：「内容页页面层共享元素」、「样式参考页」；
- `template/style_extract/style_report.json` 与 `images/`：主题色、形状树、文本 runs、图片素材；
- `screenshots/template/`：模板原始截图（生成前先看样式参考页）；
- `page-plan.md` 中生成页的样式参考页、版式意图，以及 `outline.md` 的页面内容。

## 目录

```
gen/
├── design.css            # 共享视觉样式
├── slide_NN.html         # 生成页，NN = 目标页码（两位，如 slide_05.html）
└── gen_part.pptx         # 第五步由 slide_NN.html 导出
```

## 第一步：生成 design.css

执行以下命令，标记生成阶段起点并创建目录；**须原样执行**，不要合并其他命令或加重定向：

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" stage gen && mkdir -p "<ppt-dir>/gen"
```

读 `style_report.json`，用 `view_image` 查看**样式参考页**截图，生成 `gen/design.css`。

`design.css` 负责全部生成页可复用的**视觉样式**，不负责单页布局。按以下顺序组织：
```
1. Reset          全局重置（固定内容，见下文）
2. :root          Design Token（CSS 变量）
3. 组件样式       .slide-title、.slide-body、.slide-table、.slide-chart 等
```

**Reset（固定内容，禁止修改）**：
```css
/* === Reset === */
*, *::before, *::after {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}
body {
  font-family: var(--font-body);
  font-weight: 400;
}
ul, ol {
  list-style: none;
}
a {
  text-decoration: none;
}
```

**Design Token**：根据报告顶层 `theme`、样式参考页高频颜色和文本 runs 定义，至少覆盖：

| 变量 | 用途 |
|------|------|
| `--color-bg` | 页面主背景 |
| `--color-fg` | 主文字 |
| `--color-muted` | 次要文字或轻量分区 |
| `--color-primary` | 模板主色 |
| `--color-accent` | 模板强调色 |
| `--color-border` | 线条和分割线 |
| `--font-display` | 标题字体及 fallback 链 |
| `--font-body` | 正文字体及 fallback 链 |
| `--space-page` | 页面安全边距 |
| `--space-block` | 内容块间距 |

- 颜色使用报告中已计算出的最终 `fill` / `color`，不要忽略 `lumMod`、`lumOff` 等亮度修饰。
- 从 `style_report.json` 读取样式参考页中标题、正文实际使用的字体原名，分别作为 `--font-display`、`--font-body` 字体链的第一项。不检查本机是否安装该字体，不提取模板内嵌字体。
- 字号、线宽直接使用报告中的 `px`（已按模板画布换算）；不要用 `pt` 自行换算，模板宽度不同，换算系数也不同。

**组件样式**：class 使用 `slide-` 前缀；只定义颜色、字体、字号、字重、边框等共享外观。不在 `design.css` 中定义 `.slide-container`、`.slide-main` 页面布局容器，不写 `display:grid/flex`、`grid-template-*`、`position:absolute` 等单页布局规则；不把圆角、阴影或统一浅底卡片设为默认外观，除非模板本身使用。

## 第二步：逐页生成 HTML

**必须执行**：开始前全文阅读 `template_html_design.md`，整页 HTML 按其中的规范实现。并**重读** `reference/anti_ai_design_constraints.md` 全文，未重读不得开始写页。

按 `page-plan.md` 中生成路线各行的目标页码生成 `gen/slide_NN.html`（NN 为两位目标页码）。同一轮里并行写 2–3 页；HTML 较长，一轮写太多页会超出单次输出上限。每页：
1. 读本页 page-plan 行（样式参考页、版式意图）和 `outline.md` 对应内容；
2. 对照样式参考页截图与 `style_report.json` 中该页条目，选用所需背景/装饰/色板，按版式意图实现整页（含标题与主体），内容决定主体布局；字号按 `template_html_design.md` 的自适应规则确定；
3. 检查本页只有一个主要视觉焦点，文字没有溢出或被遮挡；
4. 写入前自检 `.slide-main` 的 CSS：
   - `grid-template-rows` 不能混用 `auto` 和 `1fr`
   - 同构并排块 `justify-content: flex-start`（不是 `center`）；末尾元素（若有）加 `margin-top:auto` 推至底部对齐
   - 其余项对照 `template_html_design.md`：grid 轨道对应、字号匹配、图片安全区、色彩对比度复检
5. 使用 `write_file` 写入完整 HTML，禁止使用 Python 脚本生成 HTML 文件。

编排要求：
- 相邻生成页避免机械重复完全相同的构图；
- 单页内容过多时回到大纲拆页并同步更新 outline 和 page-plan，不通过缩小字号或滚动解决；拆页会改变后续目标页码，已写好的生成页按新清单改名；若编辑页的目标页序或来源随之变化，按更新后的 page-plan 重跑 `make-skeleton`，重做受影响的 pages，并重跑编辑路线第四、五步（不得把原编辑页改成生成来「绕开」拆页）。

## 第三步：跑版检测

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" check-layout "<ppt-dir>/gen"/slide_*.html
```

有问题时一轮内并行修好全部问题页，再重新检测，直到全部通过。跑版一般不会花费太长时间。如果 bash 进入后台执行状态，每 10 秒检查一次进程结果。

## 第四步：截图验收

`check-layout` 通过后，调用 `check-visual` 对全部生成页截图并拼成网格图（每 9 页一张），用 `view_image` 查看实际渲染效果，补查脚本检测不到的视觉问题。

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" check-visual "<ppt-dir>/gen"/slide_*.html -o "<ppt-dir>/screenshots/gen"
```

调用 `view_image` 查看命令输出的各网格图，`question` 填入以下提示词：
   逐页检查以下问题，列出存在问题的页码（网格中从左到右、从上到下对应页面顺序）及具体位置：
   - 整体同套：配色、字体、装饰气质与样式参考页一致，没有模板外的网页风
   - 文字可读性：文字与其实际下方的背景（色块、渐变、图片、装饰形状）对比不足，导致整段或部分文字难以辨认
   - 版面平衡：内容重心明显偏移、出现不合理的大片留白
   - 元素遮挡：文字、图片、装饰元素相互压盖，遮住有效内容

回改有问题的页面后，仅对改动的页面重新执行 `check-visual` 复查，同一页面最多检查并修复两轮。

## 第五步：导出 PPTX

第四步视觉验收通过后，导出 `gen/gen_part.pptx`：

```bash
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" gen-part --ppt-dir "<ppt-dir>"
```

导出pptx一般不会花费太长时间。如果bash进入了后台执行的状态，建议每10s检查一次进程结果。导出后再改动生成页，需重新导出。

完成后回到 `template_ppt.md` 执行第五步合并。
