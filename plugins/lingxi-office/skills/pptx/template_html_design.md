# 做同款生成页 HTML 规范

本文是做同款生成路线生成页（`gen/slide_NN.html`）的唯一 HTML 规范。

- 第一至三节为硬性规则，适用于整页；第四节约束**主体区**内的排版，从样式参考页选用的背景、装饰、Logo 和标题区按第三节照报告还原，不按第四节改造。
- 与模板冲突时，以模板为准；`reference/anti_ai_design_constraints.md` 与本文冲突时，以本文为准。

## 一、总原则

1. **整体同套，主体自由**：先看样式参考页截图与其报告条目，配色、字体、装饰气质与模板一致即可；背景、Logo、固定装饰等可灵活选用报告中的可用元素，不要求逐元素精确还原后再写主体。
2. **与编辑页同套**：生成页会和编辑页拼成一份 PPT，字体、主题色、标题气质必须与模板内容页一致，看不出是两种做法。
3. **禁止引入无关网页 UI**：除非模板本身如此，**禁止**使用圆角卡片、左/右边框强调卡片、阴影框、渐变按钮或与模板无关的装饰。
4. **素材复用**：模板已有的图片、Logo、背景直接使用 `style_extract/images/` 中的文件，不用 CSS 图形、搜索图片或生成图片替代。
5. **freeform 保真还原**：报告包含 `svg_path_d` 时用内联 SVG 还原真实轮廓，不用外接框或近似形状替代（见第三节）。

## 二、硬性技术规则

开始写任何 HTML 前，必须遵守本节全部规则。

### 版面契约（防跑版：固定画布 / 无叠字 / 无滚动）

以下三条与"美观"并列，**违反任一条即视为跑版**，必须在交付前消除。

1. **固定画布 1280×720px（16:9）**
  - `html`、`body`、`.slide-container` 在 CSS 中写死为 `width:1280px; height:720px;`（可用 `max-width`/`max-height` 同值兜底）。
  - `.slide-container` 使用 `position:relative; display:grid`，自身不设置 padding；其直接子元素（模板元素与 `.slide-main`）均为绝对定位，不参与 grid 布局，因此不写 `grid-template-*`。
  - 整页视觉内容只存在于这一矩形内，**不得**依赖浏览器窗口缩放或大于画布的隐式尺寸撑开页面。

2. **禁止滚动与"滑动查看"**
  - `html, body { overflow: hidden; }`，`.slide-container { overflow: hidden; }`。
  - 不得出现纵向/横向滚动条，不得用 `overflow: auto|scroll` 在页内藏第二屏内容。内容过多时**拆页或减字**，绝不靠滚动解决。

3. **禁止可感知的文字/正文块互相遮挡**
  - 主体区排版**必须**使用 **CSS Grid**，主体区容器 `.slide-main` 必须声明 `display: grid`，保证块与块之间留白可预期（见第四节「主体区布局」）。
  - absolute 定位的多行文本必须预留完整高度；所有可读文本层级高于背景、图片和装饰形状。
  - **禁止**为塞下更多字把多块文字压到同一视觉区域。

### HTML 结构与命名约定

- 每页幻灯片生成一个**完整独立的 HTML 文件**，写入 `gen/`；`gen/design.css` 通过 `<link>` 引入，页面级样式写入 `<style>` 块，JS 内联；除 `design.css`、图片素材与 CDN 外不依赖其他外部文件
- HTML 文件命名范式：生成页为 `slide_NN.html`，**必须以 `slide_` 开头**，NN 为两位目标页码，例如：`gen/slide_05.html`
- class 命名使用 `slide-` 前缀（如 `slide-title`、`slide-main`、`slide-step`、`slide-table-row`），避免与 Tailwind utility class 重名
- 生成页的**外观样式**以 `design.css` 为唯一来源，从报告选用的模板元素照抄的颜色、字号除外；**布局**（模板元素绝对定位、主体区 grid/flex 分栏、轨道分配）在逐页 HTML 中实现，可用 Tailwind utility 或页面 `<style>` 块；主体区的色彩、字体、组件外观不得绕过 `design.css` 自行定义

### design.css 使用规范
每页 HTML 通过 `<link>` 引用 `design.css`。

HTML 与 `design.css` 均位于 `gen/`，使用同目录相对路径 `design.css`。页面级覆盖样式单独写入紧随其后的 `<style>` 块：

```html
<head>
  <link rel="stylesheet" href="design.css" />

  <style>
    /* === page layout & overrides === */
    /* 模板元素定位与主体区布局（grid/flex 等）写在此处；外观覆盖仅写样式参考页本身的单页特殊外观；无则省略 */
  </style>
</head>
```

页面实现过程中应当遵守：
- **必须**用 `<link>` 引入 `design.css`
- **禁止** `<link>` 引用除 `design.css` 外的其他本地样式文件（CDN 除外）
- **禁止**在主体区硬编码色值（如 `color: #1a2b3c`），须通过 `var(--color-*)` 或 `design.css` 已定义的组件类实现；从报告选用的模板元素（背景、装饰、Logo、freeform 等）按报告照抄色值，不受此限
- **禁止**在页面中重新定义与 `design.css` 同名的 `--color-*` / `--font-*` 变量
- 页面 `<style>` 块承担**布局**（模板元素绝对定位，以及将 `page-plan.md` 的“版式意图”落实为 grid/flex）与**外观覆盖**（样式参考页本身的单页特殊外观）；不得用页面覆盖替代本应写入 `gen/design.css` 的通用外观样式

### 资源规范

**仅允许**使用以下四个 CDN，**禁止引用其他任何 JS 库或 CDN**：

```
Tailwind CSS：
<script src="https://qn.cache.wpscdn.cn/copilot-test/copilot-cdn/js/tailwindcss@3.4.17.js"></script>

FontAwesome（图标与文本一一对应，禁止孤立/装饰性图标）：
<link href="https://qn.cache.wpscdn.cn/copilot-test/copilot-cdn/css/fontawesome-free@6.4.0.css" rel="stylesheet" />

ECharts（数据可视化，仅图表页需要）：
<script src="https://qn.cache.wpscdn.cn/copilot-test/copilot-cdn/js/echarts@5.4.3.min.js"></script>

<!-- MathJax（数学公式渲染） -->
<script src="https://qn.cache.wpscdn.cn/lingxi-app/copilot-cdn/js/mathjax@3.2.2.min.js"></script>

```

**FontAwesome 使用规范**：
- **加载**：凡在 body 内使用 FontAwesome（如 class 含 `fa-`、`fa-solid` 等前缀，或 `<i>`/`<span>` 仅作图标占位），必须在 `<head>` 中按上文 URL 引入 `fontawesome-free@6.4.0.css`。
- **图标范围**：CDN 为 Free 版，仅含 Free 图标；Pro 图标（如 `fa-face-confused`、`fa-droplet-sweat`等）不会渲染，会留出空白图标位。所需图标在 Free 版中不存在时，改用含义相近的 Free 图标替代。
- **统一使用 `fa-solid`**：禁用 `fa-regular`。Free 版的 regular 字体图标不全，容易导致渲染异常。

**禁止**引用 Google Fonts（`fonts.googleapis.com`）、jQuery、Bootstrap 等。

### Tailwind 与 视觉效果使用限制

- 仅使用 Tailwind 内置 utility class，**禁止**运行时能力：`tailwind.config` 注入、`text/tailwindcss` 样式块、`@layer` / `@apply` 指令、非官方默认 class
- Tailwind Preflight 会重置标题标签样式，必须用高权重选择器或 `!important` 覆盖关键字号：
  - 用 `.slide-container h1 { font-size: 64px !important; }` 而非 `h1 { font-size: 64px; }`
  - 涉及 `font-size`、`font-weight`、`line-height` 时，必要时加 `!important`
- **禁止**使用 CSS 动画、`@keyframes`、`transition`、`hover` 效果（静态幻灯片，不是交互网站）
- 禁止 emoji：emoji 的视觉风格不可控且在ppt中渲染困难。需要emoji字符的地方应当改用css 或 FontAwesome替代
- 禁止对文字容器使用 `transform` 变形（`skew`/`rotate` 等），文字容器须保持正立；不含文字的形状可按报告 `rotation` 旋转，见第三节「预设形状」
- 标题、标签、署名等单行文字使用 `white-space:nowrap`

## 三、模板元素还原

需要还原的背景、装饰、Logo、标题区等，从样式参考页对应的报告条目按 `pos` 用 `position:absolute` 放置，不放进 `.slide-main`；不强制铺满全部共享元素与继承元素，以整体同套为准。

### 报告坐标与文本

- `pos: [x, y, w, h]` 已是 1280×720 画布上的像素；`shapes`、`inherited_shapes` 都按 z-order 排列，底层在前；
- 组合子形状的 `pos` 已换算为页面坐标，直接使用；
- 文本按 `paras` 和 runs 还原字体、字号（`px`）、颜色、字重、对齐与换行；
- 模板中的占位文字全部替换成大纲内容。

### 图片、背景与版式层

- 图片资源位于 `style_extract/images/`，HTML 使用相对路径 `../template/style_extract/images/<文件名>`。
- 按报告字段处理模板图片：
  - `baked: true`：图片已包含裁切、翻转、旋转、透明度及画布裁切效果。直接使用 `picture` 文件，并按最终 `pos` 放置：
    ```html
    <img class="slide-abs" src="../template/style_extract/images/img_xxx.png" alt=""
         style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;" />
    ```
    `clipped` 仅记录画布裁切信息，不影响放置。
  - `offcanvas: true`：图片完全位于画布外，无需渲染。
  - `bake_skipped`：图片仍是原始资源，按条目保留的 `crop`、`opacity`、`flip`、`rotation` 等字段近似还原；裁切使用 `object-fit: cover` 和 `object-position`。
- 所有 `<img>` 均须完整位于 `1280×720` 画布内。未烘焙图片需要裁切时，使用 `object-fit` 和 `object-position`；转换后的 PPTX 不保留 `overflow:hidden` 容器裁切效果。
- `picfill` 使用 `background-image` 填充对应形状区域。
- 背景按报告还原：`bg_image` 铺满画布，`bg_fill` 使用其中的 `fill` 或 `grad`；两者均不存在时，使用形状树中的全幅矩形或多边形。
- `inherited_shapes` 是版式或母版层元素，生成页按同套需要选取并自行绘制，层级位于背景之上、页面层 `shapes` 之下。

### 合成组合（Logo、图标、插画）

Logo、图标、插画这类复杂组合已由脚本合成，报告里不再展开子形状，**整体放置，不要拆开重画**：
- 带 `svg` 的元素：用一个 `<img>` 按 `pos` 绝对定位，宽高写成像素：
  ```html
  <img class="slide-abs" src="../template/style_extract/images/group_xxx.svg" alt="校徽"
       style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;" />
  ```
- 带 `layers` 的元素（组合里有图片）：每层一个 `<img>`，`svg` 层和 `picture` 层都按各自的 `pos` 绝对定位，按 `layers` 的顺序书写，先写的在下层；`picture` 层是烘焙好的成品，放置规则同上一节。
- 照常用 `<img>` 引用合成的 `group_*.svg`，不要把 SVG 内容抄进 HTML，也不要修改 SVG 文件：检测、截图和转换前会自动换成内联 SVG，转换后是原生矢量形状。
- 带 `svg_skipped` 的组合也是复杂图形，只是脚本无法合成（原因见该字段），按 `children` 逐个还原，截图验收时重点核对。

### freeform 还原

报告包含 `svg_path_d` 时，默认使用内联 SVG：
```html
<div class="slide-abs" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;">
  <svg viewBox="0 0 100 100" preserveAspectRatio="none" style="width:100%;height:100%;display:block">
    <path d="{svg_path_d}" fill="{fill}" fill-opacity="{fill_opacity}" />
  </svg>
</div>
```
- `svg_path_d` 是 0–100 百分比坐标，直接配合 `viewBox="0 0 100 100"`；`fill` 已含亮度修饰，直接使用；`fill_opacity` 缺省为 1；
- 自己写的 SVG 一律内联，`viewBox` 起点必须为 0：转换服务会忽略起点偏移，起点非 0 时图形会画到画布外；`<img>` 引用自己写的 SVG 文件会被转成 1 倍分辨率的位图；
- 只有 `ff_simple:true` 且确实是简单圆、椭圆或矩形时，才可用 CSS 形状。

### 预设形状

- `geom` 是非矩形的预设形状名（如 `ellipse`、`roundRect`、`rtTriangle`），没有 `geom` 的是矩形；`ellipse` 用 `border-radius:50%`；
- 带 `vertices` 的多边形类预设形状（三角形、菱形、平行四边形、梯形、六边形等）用 `clip-path: polygon(...)` 还原：顶点是相对形状框的百分比，已按 `flip` 翻转，直接使用，如 `[[0,100],[100,0],[0,0]]` 写成 `clip-path: polygon(0% 100%, 100% 0%, 0% 0%)`；
- `rotation`（度）用 `transform: rotate(...)`，绕形状中心旋转；`pos` 是旋转前的框。
- 旋转形状带 `paras` 文字时拆成两层：形状层按 `rotation` 旋转、不放文字；文字另写一个正立的绝对定位容器，按形状 `pos` 叠在形状层之上。

## 四、主体区排版

### 设计原则

**在实现每个页面前，先思考：**

- **目的**：这页要传达什么核心信息？受众在这页停留的焦点是什么？单张幻灯片只传达一个核心信息
- **基调**：这页如何延续 `design.css` 定义的配色与字体气质，并服务当前内容目标？
- **差异化**：这页的视觉重心是什么？用户会记住的一件事是什么？每页有且仅有一个视觉重心

关键在于**意图性和整体一致性**，而非盲目追求复杂或简约。

**去 AI 味**：实现主体区前**强制重读** `reference/anti_ai_design_constraints.md`（少卡、禁典型 AI 配色、克制冗余装饰）；从模板还原的元素不受其约束。与本文技术硬规则冲突时，以本文为准。

### 主体区布局

整体要求：
- 先放好标题区和选用的背景、装饰、Logo，再避开它们定出**主体区**矩形（x y w h，写成像素），为内容留足安全边距，所有主体元素必须在此范围内，不得溢出
- **Grid 定骨架，Flex 分比例**：Grid 将主体区切成职责明确的带，边界预先锁死，不受内容影响；Flex 在已有确定高度的 Grid 子区内按比例分配空间，二者缺一不可。结语页、章节过渡页同样遵循。
- Grid 和 Flex 容器主要用于布局，不要依赖这两类容器的布局属性进行内容间的留白设计，留白应该用 padding 设计
- 使用 `slide-main` 作为主体区容器，按主体区矩形绝对定位（`position:absolute`，`left/top/width/height` 写成主体区矩形的像素值），**必须**为其设置 `display: grid`
- 采用**水平布局**，始终限制每个元素的高度，禁止垂直堆叠多个图表
- 多列之间使用固定像素 `gap`
- 图表元素必须指定**固定像素**的宽高，禁止使用百分比或 flex 弹性尺寸；图片必须指定明确的像素宽高
- **章节页主体上下居中**：章节过渡页中，承载章节标题与主体文案的区域须在**主体区内纵向居中**，勿将整块主体贴顶。**好处**：上下留白对称，过渡页一眼成章，避免大半空白挤在下半屏像版心没落稳。

#### Grid + Flex 布局原则

**目标**：用 Grid 把主体区切成职责清晰的带，让每个分区获得正确的空间比例；再在各分区内用 Flex 完成内容的比例分配与对齐。最终实现主内容饱满、所有内容在主体区内完整呈现，无溢出、无塌缩。
1. **通用前提**
- **轨道数与真实子节点数必然相等**：grid 容器的 `grid-template-rows/columns` 属性划分了其真实子节点的布局，该容器的轨道数量与真实子节点必须完全相等。写该属性前，请先计算该容器**参与 grid 布局的**真实子节点。**真实子节点：**grid 容器内非绝对定位的子节点，`position:absolute/fixed` 的元素不参与 grid 布局，计数时必须排除。
2. **主内容区（`.slide-main`）**
- **主内容区轨道划分**：子块一律使用 `auto`，若子块之间需要按比例分配，全部用 `fr`（如 `2fr 3fr`）。**禁止**混用 `auto` 和 `1fr`，因为混用时 `1fr` 会独吞剩余空间，内容少时底部空洞。
- **两层职责分离**：主内容区 `.slide-main` 用 `display:grid; align-content:center` 将所有子块整体垂直居中——无论内容多少，上下留白始终对称；每个子内容块（步骤流、列表区、指标栏、图表区）内部用 `display:flex` 编排块内元素。不要在 `.slide-main` 上混用 flex，避免子块被意外拉伸。
- **每个子内容块内部对齐规则**：`justify-content` 按并排块是否同构区分：
  - **同构并排块**（同 class，如多列指标栏）：用 `justify-content: flex-start`，保证跨块对应元素水平对齐；子内容块内部的末尾元素加 `margin-top:auto` 推至子内容块的底部。
  - **非同构块**（不同 class，如文字栏 + 图片栏）：可用 `justify-content: center` 垂直居中。
3. **其他要求**
- **跨列/跨行显式声明**：用 `grid-column/grid-row` 精确指定，禁止靠自动流推测落点。
- **层级化溢出控制**：在 grid+flex 嵌套体系中，按层级分别处理：
  - **中间层容器**（`.slide-main` 子块内部的嵌套 grid/flex 容器，如指标栏网格、列表区）：加 `min-height:0; height:100%`，防止撑破父级 grid 轨道
  - **最小单位 flex 容器**（直接包裹文字/图片的叶节点，如每个列表项）：加 `overflow:hidden`，防止内容视觉溢出边界
  - 二者配合：`min-height:0` 确保"容器不撑破骨架"，`overflow:hidden` 确保"内容不渗出容器"

**常见布局问题与正确方案**：

| 错误写法 | 问题 | 正确替代 |
|---------|------|---------|
| 主内容区无 `align-content:center` | 内容贴顶，底部大片空白 | 加 `align-content: center`，子块整体居中 |
| 主内容区内 `grid-template-rows: auto 1fr` | `1fr` 独占剩余空间，内容少时底部空洞 | 子块全用 `auto`，靠 `align-content:center` 居中；需要比例时用 `2fr 3fr` 格式 |
| grid 容器轨道数与真实子元素数不一致 | 轨道数少：多余子元素落入隐式轨道，布局错位；轨道数多：空轨道占位，内容被压缩到一侧 | 写 `grid-template-rows/grid-template-columns` 前先列出所有直接子元素（含箭头、分隔线等装饰元素），轨道数与子元素数严格一一对应 |
| 为 `position:absolute` 的元素分配了 grid 轨道 | absolute 元素不占轨道，导致轨道数与 grid 容器的真实子节点不相等 | 计算轨道数时排除 absolute 子元素 |
| 非同构块（如文字栏 vs 图片栏）缺少垂直居中 | 块内元素贴顶堆叠，下方留白，视觉重心偏上 | 加 `justify-content:center`，确保块内内容垂直居中 |
| 同构并排块加了 `justify-content:center` | 各块各自居中，对应元素跨块不在同一水平线 | 显式写 `justify-content: flex-start`（从顶部排列，保证跨块对齐）；末尾元素（若有）加 `margin-top:auto` 推至底部对齐 |

**骨架示例（以主体区 x80 y130 w1120 h540 为例）**：
```css
/* ⓪ 画布：display:grid 为跑版检测要求；直接子元素均为 absolute，不写轨道 */
.slide-container {
  position: relative;
  display: grid;
  width: 1280px;
  height: 720px;
  overflow: hidden;
}
/* ① 主内容区：按主体区矩形绝对定位；align-content: center 将子块整体居中，子块保持 auto 自然高度 */
.slide-main {
  position: absolute;
  left: 80px;
  top: 130px;
  width: 1120px;
  height: 540px;
  display: grid;
  align-content: center;   /* 垂直居中核心：将所有子行作为整体居中 */
  min-height: 0;           /* 防止撑破 grid 行高 */
}
/* ② 子内容块：用 flex 编排块内元素 */
/* 非同构块（如文字栏 vs 图片栏）：可用 justify-content: center */
.slide-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
  height: 100%;
  min-height: 0;
  justify-content: center;
}
/* 同构并排块（同 class，如多列指标栏）：必须 flex-start；勿做成视觉卡皮 */
.slide-module {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  min-height: 0;
  justify-content: flex-start;  /* 必须：从顶部排列 → 对应元素跨块水平对齐 */
}
.slide-module .module-bottom {
  margin-top: auto;  /* 末尾元素推至底部，实现底部对齐 */
}
/* ③ 最小级 flex 叶节点（直接包裹文字/图标的要点项）：加 overflow:hidden */
.slide-item {
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
```

#### 内容高度预算铁律

写任何纵向堆叠结构前，必须验算内容总高度不超过容器可用高度。
**验算方法**：从主体区逐层推导各容器高度（如 `.slide-main` 高度 = 主体区 h = 540px），再估算 N 个子块的自然高度总和（`Σ(padding + 各行文字高度 × line-height + 内部gap) + 块间gap × (N-1)`），与容器高度比对。
**处理方案**：
首选方案：减小 padding 或块间 gap，
若减小padding和gap后仍超出容器可用高度：减少子块数量或拆页（拆页按 `template_ppt_gen.md` 第二步同步 outline 和 page-plan）

### 版面饱满度

- 硬性目标：每页主体区须 观感充实、层次分明，避免出现大块未设计的空白 + 几段孤零零正文的空泛稿；留白应是 刻意分区与呼吸带，而非无话可说的空洞。

- 设计原则：在无编造前提下丰富版面 —— 字阶、少字页两个维度，请自行判断每页的具体内容应如何组合运用以下原则：
  - 字阶与数据呈现：标题/副标/正文至少两级跳变——如果两个层级不完全相同，就让它们明显不同，微小的差异看起来像"失误"而非"设计"。已有数字时，思考如何让数据"被看见"而非"被读到"：关键数字应比周围文字更醒目，要点应与对应的视觉符号绑定，让观众第一眼就能抓住数据结论。
  - 少字页加码：正文偏少时更不能交白卷，须综合运用上述原则把主体区用起来——但禁止捏造事实与注水套话。宁可留白精当，不可空洞无物。
- 多列网格布局：当使用多列布局且每格内容偏少时，应反思当前的列数是否合理。核心目标是让栅格中的每一格都"有分量"——格间留白应呈现为设计过的分栏节奏，而非内容不够时硬撑出的随机条缝。调整列数、合并内容、放大字号或提升数据呈现的视觉层级，都是实现这一目标的手段，关键在于判断何种方式让当前页面的栅格意图最清晰。
- 正文区域内容的均匀分布：主体区内的布局也应均匀合理分布：
  - 避免内容过度集中：内容高度不应远小于主体区高度（如主体区高度 500px，内容仅 200px）。优先通过字号自适应规则让内容自然填充空间——字号和间距的合理放大本身就在传递"这张页面有足够信息量"的信号。居中只是最后的视觉补偿手段，它解决的是偏移问题，而非空洞感。
  - 避免头重脚轻：内容集中在顶部的根本原因是主内容容器缺少垂直居中设置。在排查内容偏上问题时，首先检查 CSS 而非调整内容位置——技术问题应通过技术手段解决。
  - 视觉重心检验：在脑中将主体区三等分（上 1/3 / 中 1/3 / 下 1/3），内容视觉重心应落在中间 1/3 区域内。若视觉重心明显偏离（如集中在上 1/3），则须回头检查容器 flex 设置和字号是否符合自适应规则。
  - 行长控制：正文行长不超过主体区宽度的 65%。

### 字体控制

- 字体以 `design.css` 的 `--font-display` / `--font-body` 为准，不得引入其他字体
- 字号层级通过 `design.css` 组件类或 CSS 变量统一管理；标题字号取自样式参考页报告中标题 runs 的 `px`（章节过渡页例外，见下文）；正文字号、行高以样式参考页报告中正文 runs 的 `px` 为基准，不得小于基准，不为塞下内容而缩小；辅助文字不小于模板中同类文字的字号
- 用户明确指定字体要求时，在 `gen/design.css` 中调整 Token，页面通过 `var()` 继承，不在单页硬编码
- 字重只能使用 normal 或是 bold， 不能使用pptx中不支持的lighter字重。

#### 内容稀少时的字号自适应规则

内容块少时若字号用基准值，内容高度仅占主体区少部分区域，页面显得空洞。需要灵活**按内容块数量上调字号**（倍率以样式参考页的正文字号为基准，放大后不超过标题字号）：

| 内容块数量 | 正文/列表项字号 | 行高 | 项目间 gap | 备注 |
|-----------|---------------|------|-----------|------|
| <= 2 个 | >= 基准 × 1.5 | >= 1.7 | >= 40px | 字重可加粗（bold）|
| 3 个 | >= 基准 × 1.3 | >= 1.6 | >= 32px | 配合装饰元素填充空间 |
| 4 个 | >= 基准 × 1.15 | >= 1.5 | >= 28px | - |
| 5 个以上 | >= 基准 | >= 1.45 | >= 20px | 正常密度 |

- **章节过渡页**：通常只有一个章节标题 + 一句副标题，标题字号须 >= 样式参考页标题字号 × 1.5（这是唯一允许标题超过报告标题字号的情况），副标题 >= 正文基准 × 1.5；整块内容在主体区垂直方向居中

### 数据展示方式决策

数据展示方式取决于**数据密度**、**阅读目标**以及**实现复杂度**，三者边界明确：

| 方式 | 适用场景 | 数据量上限 |
|------|---------|-----------|
| **ECharts** | 看趋势、分布、占比（柱状图、环形图等原生图表类型） | <= 10 个分类 / <= 20 个数据点 |
| **原生 HTML 表格** | 查具体值、逐行对比、快速定位异常行（任务清单、明细表） | 不限，超出主体区高度可拆页 |
| **自定义 HTML/SVG** | 不属于 ECharts 标准图表类型能表达的可视化需求，如树状结构、网络拓扑、自由图形拼接等 | <= 8 个分类 |

**规则**：优先选 ECharts 原生支持的图表类型。仅当可视化需求超出 ECharts 标准图表能力范围时，才改用 HTML/SVG 手写渲染，不强行用 ECharts 模拟。ECharts 颜色取自 `design.css` 的色板；不生成虚构数据。

> 若选定 ECharts 作为展示方式，**必须**阅读 `reference/echarts_guide.md` 获取详细配置规范。

### 数学公式

公式须用 MathJax 书写，导出后为 PPT 原生可编辑公式；**禁止**用图片、SVG 或 Unicode 字符手拼公式。

> 若页面含数学公式，**必须**阅读 `reference/formula_guide.md` 获取加载配置与公式放置规则。

### 图片使用规范

- 有图页面先确定图片职责，再决定版式
- 图片承担信息时，必须与正文强相关；不使用无信息价值的装饰图
- 模板素材引用 `../template/style_extract/images/<文件名>`，用户图片引用 `../inputs/<文件名>`

#### 外部图片链接处理

当页面需要引用模板素材之外的图片来源——包括用户上传的图片、从源文档中提取的图片、用户直接给出的图片 URL——必须按下述规则处理链接，避免长链接写入时被改坏或链接过期导致裂图：

- **白名单短链直接引用**：形如 `https://lingxi.wps.cn/api/aioffice/v1/short_link/<id>` 的短链为生图短链，长度短、不易过期，**直接原样写入 HTML**，禁止改写或下载。
- **其余外部图片链接一律先下载到`<ppt-dir>/inputs/`再引用**。

#### 图片裁剪

- 用户图片同样遵守第三节「图片、背景与版式层」：`<img>` 框不超出画布，不用 `overflow:hidden` 外框裁图；需要出血效果时，先把图片裁到画布内的部分保存到 `inputs/` 再引用。
- 图片主体位置明确时，HTML 实现必须让裁剪方向服从该主体位置；禁止默认中心裁剪把主体推向边缘或直接切掉。
- 主体必须完整可感知：主体轮廓、关键识别部位、高对比焦点不得被容器边缘裁掉。
- 当同一张图同时承载“主体区”和“文字安全区”时，裁剪后的结果仍须满足二者错开：主体、亮部、高对比细节不得侵入文字安全区。

#### 文字可读性遮罩

主体区内新增的图片（用户图片、从素材中另选的图片）上叠放文字或作为文字背景时，必须添加遮罩层，不得只依赖文字颜色本身解决可读性。从报告还原的模板背景（`bg_image`）按第三节照原样还原，不适用本条。

遮罩实施规则：
- 遮罩应写在 HTML/CSS 中，位于背景图之上、文字内容之下
- 优先使用线性渐变遮罩覆盖文字所在侧，如右侧文字使用 `linear-gradient(90deg, transparent 0%, rgba(...) 55%, rgba(...) 100%)`
- 需要保留图片质感时，可使用半透明色块、径向渐变或 `backdrop-filter: blur(...)` 形成局部阅读区，但不得做成突兀的大卡片
- 遮罩颜色必须优先选择与文字颜色、背景图主色形成明确明度反差的深色或浅色中性色；禁止使用与文字或背景图局部同色系、同明度的浅色柔化遮罩

### 色彩与对比度逐页复检

- **组合复检**：任何可见正文、标题、数据的前景/背景组合（含半透明分区底、渐变背景层、页面级反色）对比度须 >= 4.5:1。
- **页面级覆盖**：主体区若引入新背景色或反色，须在页面 `<style>` 中通过 `var(--color-*)` 或 `design.css` 已有组件类衍生，写入前复检对比度，禁止硬编码游离色值。
- **背景装饰**：微渐变、水印编号、角部色带等背景层不得压低正文可读性；图片背景须配合上文“文字可读性遮罩”。

## 五、核心要求

- **每页版面饱满**：落实上文"版面饱满度"，禁止交整块空底 + 几段正文的半成品幻灯片。
- **实现复杂度匹配页面目标**：需要冲击力的页面要拉开对比，需要克制表达的页面要精准控制间距和字号
- **每页视觉语言一致**：任意抽出一页，都应能认出它属于这套模板，与相邻编辑页看不出是两种做法，且色彩/字体/组件均来自同一 `design.css`
