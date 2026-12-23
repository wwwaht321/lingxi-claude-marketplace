# flat 格式与改动规则

`ooxml_flatten.py` 把 pptx 里散装的 `slideN.xml` 摊平成一页一个的 `flat/slide-NN.xml`：坐标换成磅、颜色解成 `rgba()`、组合拆平、大块路径数据挪到 `assets/`。每个元素自带全部样式，读一个元素不需要再查别的文件。

第四步先用 `make_skeleton.py` 搭骨架（`skeleton-flat/slide-NN.xml` 即目标第 NN 页），再只改 `pages/` 里的副本。改完由 `apply_flat.py` 按元素 id 比对"改之前（skeleton-flat/）"和"改之后（pages/）"里同名的页，把差异写回骨架的 `slideN.xml`。**只有本文列出的改动能写回，其余一律报错**，不会被悄悄忽略。

## 一页长什么样

```xml
<slide index="5" slideId="315" source="ppt/slides/slide5.xml" width="960" height="540">
  <groups>
    <group id="6" name="组合 5" x="49.2122" y="36.4418" w="184.1813" h="50.1923" />
  </groups>
  <background from="ppt/slideMasters/slideMaster1.xml">
    <fill image="assets/media/image1-5c0a5fa8fe.png" />
  </background>
  <shape id="2" name="文本框 1" x="49.2122" y="36.4418" w="184.1813" h="36.3516" type="rect" group="6">
    <content wrap="none" autoFit="shape">
      <p>
        <span fontFamily="思源宋体 CN Heavy" fontSize="24" color="rgba(0, 86, 31, 1)">请在此输入标题</span>
      </p>
    </content>
  </shape>
  <img id="33" name="图片 32" x="595.9764" y="113.4" w="307.3" h="384.4" src="assets/media/image15-9461790789.jpeg" />
  <line id="26" startX="56.69" startY="275.76" endX="476.22" endY="275.76" type="bentConnector3">
    <border width="1" color="rgba(255, 204, 0, 1)" />
  </line>
</slide>
```

- `source`：这一页来自原件的哪个文件；骨架页还多一个 `template`，记着它来自模板哪一页。**两者都不要改**，写回靠它们认页。
- 元素按原件的上下层级排列，越往后越在上层。

## 元素

| 标签 | 是什么 | 主要属性 |
|---|---|---|
| `shape` | 文本框、矩形、圆等形状 | `x y w h` `type`（形状种类，`custom` 为自定义路径）`rot` `flipH` `flipV` `geom`（自定义路径数据的引用） |
| `img` | 位图 | `x y w h` `src` `alpha`；子元素 `<crop left top right bottom>`（百分比） |
| `embed` | 矢量图标（svg） | `x y w h` `src`（svg）`fallback`（软件用的 png 备用图） |
| `line` | 直线/连接线 | `startX startY endX endY`（已折算翻转和旋转，就是屏幕上的端点）`type`（肘形、弧形等） |
| `chart` | 图表 | `x y w h` `src`（原件里的图表文件）`data`（它的 Excel 数据源） |
| `table` | 表格 | `x y w h`，内含 `tr/td` |
| `object` | 未识别的对象 | 原样保留 |

所有元素都有 `id`（原件里的元素编号，页内唯一）和 `name`。

占位符（标题、正文框等）没有自己的位置时，`x y w h` 是从版式或母版继承来的实际位置，并带 `inherit="layout"` 或 `inherit="master"`。这个位置决定了同一版式各页的标题、正文对齐在一处，**不能改**。

形状里的子元素：

| 子元素 | 含义 |
|---|---|
| `<fill color=…>` / `<fill image=…>` / `<fill type="gradient"><stop…/></fill>` | 填充 |
| `<border width color dash>` | 描边 |
| `<content vAlign wrap autoFit>` | 文字框 |
| `<p align lineSpacing level indent bullet>` | 段落 |
| `<span fontFamily fontSize color bold italic underline strike>` | 一段格式相同的文字（原件里格式相同的相邻片段已经合并） |
| `<br/>` | 段内换行 |

## 单位

- 坐标、尺寸、线宽：磅（pt）。16:9 页面一般是 960 × 540。
- 字号：磅。`fontSize="24"` 就是 24 号字。
- 颜色：`rgba(r, g, b, a)`，主题色代号已解开。

## 组合

原件里的组合被拆平了：子元素直接用页面坐标，但成员关系保留在两处：

- 页面开头的 `<groups>` 清单：每个组的 id、名字、在页面上的外框、`fill`（组的颜色），嵌套组有 `parent`。
- 元素上的 `group="组id"`：它属于哪个组（最内层）。

**删一个元素时，先看它有没有 `group`**。同组的元素通常是一个整体（比如 12 块拼成的一个图标），要删就一起删。

## 背景

`<background from="…">` 是页面背景，`from` 表示它继承自哪一层（页面 / 版式 / 母版）。本版**只读**。

---

## 能写回的 5 类改动

### 1. 改文字

**最常用：保持原来的分段，只改字。** 直接改 `<span>` 里的文字，属性一个都不动：

```xml
<!-- 改前 -->
<span fontFamily="思源宋体 CN Heavy" fontSize="20" color="rgba(255, 255, 255, 1)">输入关键词</span>
<!-- 改后 -->
<span fontFamily="思源宋体 CN Heavy" fontSize="20" color="rgba(255, 255, 255, 1)">珠海校区</span>
```

一段里有多个 `<span>`（比如"**1924**年，…"前半截加粗）时，可以分别改每个 span 的字；也可以只留第一个 span、删掉其余的，整段就用第一个 span 的格式。

**增减段落**：复制一个 `<p>…</p>` 改字就是加段；删掉 `<p>…</p>` 就是减段。新段落必须和原来最后一个有字的段落**格式完全一样**（`<p>` 和 `<span>` 的属性照抄），它会照着那一段复制出来。

**清空一段**：保留 `<p …></p>`，把里面的 span 删掉。整个文字框至少留一个 `<p>`。

**空占位符填字**：模板的标题、副标题等占位符没填字时，摊平成只含空段落的 `<content><p /></content>`（提示文字在版式里，截图上看不到，按元素名和位置判断用途）。直接往空段落里写一个不带属性的 span，字号颜色字体继承版式：

```xml
<shape id="2" name="标题 1" x="26.7" y="184.85" w="815.9" h="96.8" inherit="layout" type="rect">
  <content autoFit="text">
    <p><span>2026 年度工作汇报</span></p>
  </content>
</shape>
```

`<content>`、`<p>` 的属性照旧不能改；要多段时复制 `<p>` 再填字。

**不能改的**：`<span>` 的字体字号颜色粗细、`<p>` 的对齐行距缩进项目符号、`<content>` 的属性。模板的字号配色就是要继承的东西。

### 2. 删元素

把整个元素（`<shape …>…</shape>`、`<img … />` 等）从 pages 里删掉。组合里的成员删光时，组合本身也会一起删掉。

### 3. 换图片

改 `img` 或 `embed` 的 `src`：

```xml
<img id="33" … src="../inputs/campus.jpg" />
```

- 路径以**成品制作区 `edit/`** 为准，用户素材在上一级的 `inputs/`，所以写 `../inputs/…`；`assets/` 开头的以 `skeleton-flat/` 为准（可以换成骨架里的另一张图）；也可以写绝对路径。
- 只支持位图：png / jpg / jpeg / gif / bmp / tif / emf / wmf。
- `embed`（矢量图标）换成位图后，写回后会变成普通图片（`img`），这是正常的。
- 新图比例和原图框不一样时会被拉伸。用 `<crop left top right bottom>`（百分比，从各边裁掉多少）调整，或者改 `w`/`h`。删掉 `<crop>` 就是不裁剪。
- 改 `fallback` 没有意义，也不支持。

**图片填充的形状**（圆形、圆角框里的照片）在 flat 里是 `shape` 下的 `<fill image="…" />`，换图就改它的 `image`，路径规则同上：

```xml
<shape id="12" name="椭圆 11" x="80" y="120" w="200" h="200" type="ellipse">
  <fill image="../inputs/campus.jpg" />
</shape>
```

- 新图按形状的宽高比**自动居中裁剪**铺满，不会拉伸变形；要换取景位置就换一张构图合适的图。
- 只能换图：不能把图片填充改成颜色，也不能把颜色填充改成图片。

### 4. 改位置尺寸

改 `shape` / `img` / `embed` / `chart` 的 `x y w h`，值就是页面上的磅数。组合里的元素也直接写页面坐标，脚本会反算回组内坐标（包括被镜像的组合）。

**不能改的**：`line` 的端点、`rot` 旋转、`flipH`/`flipV`；带 `inherit` 的占位符，以及从它 `copyOf` 出来的元素；没有 `x` 的元素。

### 5. 复制元素（copyOf）

模板里的卡片只有 3 张、内容有 4 项时，复制一张出来。新元素写一个**本页没用过的数字 id**，加上 `copyOf="被复制元素的 id"`，然后照常改字、改位置：

```xml
<shape id="1001" copyOf="16" name="矩形 15" x="327.4371" y="330.87" w="127.7717" h="32.6609" type="rect">
  <content wrap="square" autoFit="shape">
    <p align="just" lineSpacing="multiple:1.1">
      <span fontFamily="思源宋体 CN Heavy" fontSize="20" color="rgba(255, 255, 255, 1)">交叉学科</span>
    </p>
  </content>
</shape>
```

- 新元素写回时插在被复制元素的正上方一层。
- 被复制的元素在组合里的话，新元素的 `group` 要和它一致。
- 图表、表格不能复制。
- 一张卡片由底板、图标、标题、正文几个元素组成时，要逐个复制，并把它们的位置一起挪到新地方。

页数、页序、同一版式用多次、删掉不用的模板页，都由 `make_skeleton.py` 搭骨架完成，不在 pages 里做。同一来源页复制出的多页互不影响（图表连同数据一起复制）。

---

## 写不回去的改动（脚本会报错）

| 改动 | 为什么不支持 / 怎么办 |
|---|---|
| 改字号、颜色、字体、对齐、行距 | 模板样式要继承。确实需要不同样式时，换一个样式合适的元素 `copyOf` 过来 |
| 改填充色、描边（图片填充换图除外） | 同上 |
| 调整元素的前后顺序 | 保持原顺序 |
| 挪动带 `inherit` 的占位符（含从它复制出来的） | 位置跟随版式。装不下按 `template_ppt_edit.md`「文案精简（防溢出）」精简文案（少量/大幅，每页最多返修 2 轮）；满 2 轮仍溢出则停修，不改走生成 |
| 新增元素却没写 `copyOf` | 必须从已有元素复制 |
| 改 `group` 归属、改 `type`、`rot`、`flip` | 保持原值 |
| 给原本没有文字的形状加文字（没有 `<content>` 的形状；空占位符的 `<p />` 可以直接填字） | 找一个有文字的元素 `copyOf` |
| 删掉整个 `<content>` | 保留 `<content>`，只删字 |
| 改表格、改背景 | 本版不支持 |
| 换成 svg 图 | 用 png |
| 元素在兼容包装（AlternateContent）里 | 本版不支持修改这类元素 |

## 常见错误

- **`file(action=edit)` 的 `find` 不唯一**："输入关键词"这类占位文字往往在一页里出现好几次。`find` 从 `<shape id="16"` 那一行开始写，一直写到要改的 span，就唯一了。
- **改了没打算改的地方**：`apply_flat.py build` 会列出每一处改动；共享元素的 id 出现在删除或修改列表里，就是误改了。
- **路径写错**：`src` 找不到文件会直接报错，按上面的路径规则检查。
