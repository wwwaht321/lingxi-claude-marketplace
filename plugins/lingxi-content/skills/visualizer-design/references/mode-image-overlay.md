# 原图静态证据叠加

## 读取门

生成 process 或 renderer 前完整读取本文件与 `shared-quality.md`。成熟单图实现参考 `examples/image-overlay-gold-process.md`（阶段一产物）与 `examples/image-overlay-gold-reply.md`（最终回复），以其中标注的融合版修订为准。

## 一、适用范围

当答案依赖用户原图中的真实对象、位置、数量、区域、路径、轨迹、方向、匹配或差异，并且在原图上指出证据能显著降低理解成本时使用。

不因"上传了图片"自动触发：图片只是装饰、曲线一眼可读、结论不在图中或文字已足够时不叠加。

**前提**：必须能在 renderer 中访问本题原图的真实 HTTPS URL。只有本地路径、base64、不可访问 URL 或 renderer 不可用时，保留文字答案并说明无法叠加，不伪造标注图。原图是证据：像素内容、对象位置和比例不变；标注只覆盖与问题直接相关的证据，少而精。

## 二、阶段一：process（解题 + 规划，零像素数学）

把题解对，把最终采纳的关键视觉证据整理成 process（内嵌 JSON，只活在思考里，不直接输出给用户）。**不碰图像宽高/像素/绝对坐标**，只用 0–999 相对比例坐标——grounding 输出本身已是 0–999 相对值，**直接照抄，不做任何换算**（出现"宽…px""×系数"即错）。

### 数据结构（严格照抄，不许改造）

```json
{
  "steps": [
    {
      "type": "标注类型",
      "coords": [
        {"kind": "point", "x": 123, "y": 456, "label": "短描述"},
        {"kind": "bbox",  "xyxy": [100, 200, 300, 400], "label": "短描述"}
      ]
    }
  ],
  "final_answer": "最终答案文本"
}
```

- 顶层只有 `steps` + `final_answer`（多图任务可加 `images:[url…]`）；每个 step 只有 `type` + `coords`（多图可加 `img` 索引）；`type` 只能取标注类型表里的名字。**禁止自创字段**（`action`/`groups`/`color`/`count` 等）。
- 只列**最终采纳**、导向 `final_answer` 的视觉步骤；试错/纯计算/汇总并入正文。每条 step 对应图上的真实标记。
- `final_answer` 直接回答用户：结论 + 完整支撑依据，分点分段（分析/解读类一般 ≥500 字）；唯一确定答案给含单位的明确结论。
- coord 必须真实指向 label 所述对象（图像忠实，禁"指 A 描述 B"）；宁少勿假，不在空白/不存在处打点。
- **信息增量**：只标能回答问题的关键证据（定位/追踪/配对/读细节），不把一眼可见或已知内容再标一遍；label 写"为什么支持结论"。纯计算禁止画到图上。
- `bbox` 紧贴目标本身不圈背景；`point` 落在承载判断的关键位置。
- 密集时 label 用简单标号（「①」「(2,4)」），稀疏时写具体语义；path_grow 中间采样点用轻量统一标记（「轨迹」「·」）。label 禁机器字段（`x=`/`image_idx=`/坐标值）。

### 标注类型（按 1→6 首次匹配即停，每 step 选 1 个）

1. **path_grow**：沿单条连续曲线密集采样 ≥6 有序 point（长曲线 ≥12，拐点必采），按方向单调推进不回跳。适用：迷宫、连线配线、轨迹追踪、需顺走的边界。**原图已清晰可读的现成曲线（股价/函数图）一律不要描摹**——零增量，用文字说趋势。
2. **node_walk**：A→B 单段有向移动（图遍历一跳，或推/拉/扳/转等带方向操作）。**恰好 2 个有序 point**，渲染必须是带箭头头的有向线。
3. **match_pair**：一对对应/匹配/归属关系。**恰好 2 个 coord**；多对拆多个 step，每对一种颜色。
4. **count_pop**：N 个独立并列对象的计数/逐个标定。N 个对象各 1 个 coord。
5. **bbox_zoom**：聚焦 1 块 ROI 细节。主体 1 个 bbox，可附少量内部锚点。
6. **default**：兜底，仅 1–2 个参考锚点；要框 ROI 改 bbox_zoom。

## 三、阶段二+三：renderer（自己写代码）

把原图铺底、process 证据画在其上，合并成**一张** renderer，经 `embedded_visualization` 输出（HTML 直接作为工具参数，不用代码块包裹）。画得好不好全看代码，发送前过第四节自检。

### HTML 硬约束

- 禁 DOCTYPE/head/body/`<TEXT>`；CSS 内联（`<style>` 只允许伪元素），单条 ≤ 250 字符。
- 全局禁：`box-shadow`、`height:100vh`/固定 `height`、外部 CSS、**任何视口单位 `vh`/`vw`/`vmin`/`vmax` 与 `min()`/`max()`/`clamp()`**。
- `<img>` 用真实 https URL（保留完整 TOS 参数），统一 `width:auto;height:auto;max-width:100%;max-height:720px;display:block;border-radius:6px`（严格等比、尽量放大到约束框内最大）；舞台 `display:inline-block;max-width:100%`，`#svp` `text-align:center` 居中。
- 顶层按约 784px 宿主设计，`background:transparent;border:none`。
- JS：IIFE + try/catch + DOM 判空、禁 `DOMContentLoaded`、自包含、**不引外部库/CDN**（标注用内联 SVG + 绝对定位）。
- 公式用 Unicode，禁 LaTeX。

### 两层舞台（防畸变，务必照做）

```html
<div style="position:relative;width:100%;">            <!-- 舞台 -->
  <img … style="width:100%;height:auto;display:block;">
  <svg viewBox="0 0 999 999" preserveAspectRatio="none"
       style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible;"></svg>
  <div class="layer" style="position:absolute;inset:0;pointer-events:none;"></div>
</div>
```

- **SVG 层只允许** `line`/`polyline`/`path`/`rect`（连线、路径、bbox 框），描边必须 `vector-effect="non-scaling-stroke"`。**绝对禁止** `circle`/`ellipse`/`text`/`image` 进这个被拉伸的 viewBox——圆变椭圆、文字变形。
- 所有圆点、序号、胶囊、✕✓ 符号一律放 `.layer` 的 HTML `<div>`，百分比定位 `left=(x/999*100)+'%'`、`top=(y/999*100)+'%'` + `transform:translate(-50%,-50%)`。
- **process 必须内嵌 + JS 解析驱动**：`<script type="application/json" id="…">{…process…}</script>`，`JSON.parse(el.textContent)` 后遍历 steps/coords 动态生成标记；**禁止手敲坐标**。

### 标记视觉标准

- 点标记 = **小圆点（14–18px、实心语义色、2px 白描边）+ 旁置胶囊**（圆角、半透明底、12px）；**不做"大圆饼塞数字"**（≥24px 实心圆中央写号 = 反面教材）。
- 标记常态（idle）**半透明 ≈ 0.55** 让原图透出；hover/点击聚焦项升 1.0、其余降到 ~0.16，全部标记与图例行双向绑定（`mouseenter/mouseleave` + `click`）；核心结论不依赖交互。
- path_grow：polyline 按序穿过全部点、不回跳不抄近路；线色与背景明显区分（深底垫更宽白线或 `filter:drop-shadow(0 0 1px #fff)`）。
- node_walk：A→B 有向线**必带真箭头头**（`<defs><marker …>`），禁字符箭头（▶→）。
- match_pair：每对一条连线（可虚线）+ 两端落点 + 小胶囊；每对一种颜色。
- bbox_zoom：矩形描边 + ≤8% 透明填充，标签贴边不挡内容。
- count_pop：每物一个点 + 总数徽标"共 N 个"。

### 配色（低饱和语义色，画在原图上不随主题）

推荐调色板：强调/主体 `#4F46E5`；成功 `#355E4B`/描边 `#5B9279`；警告 `#7C5A33`/描边 `#C99A4E`；错误 `#7A3F3F`/描边 `#C06A6A`；中性 `#4B5563`。禁 raw 高饱和原色（`#4CAF50`/`#2196F3`/`red` 等）。**每图 ≤2 色相**；线/路径绝不与穿过的物体同色系。胶囊底 `rgba(17,24,39,0.62)` + 白字 + 语义色 1px 描边，`white-space:nowrap` 配 `max-width` + 省略号或允许换行——字不溢出色块。

### 防拥挤与多图

- 拥挤时标记**编号化**（图上只留小序号），label 移到图侧/下方图例列（色点+编号+label 双向联动）；≥2 标记必须有图例；标签互压时用细引导线拉到留白处。
- 多图任务：**每张图各一座独立舞台**按 `images` 顺序纵向排列（舞台数 = 附件数，不重复铺图不留空舞台）；跨图对应用两端同色胶囊 + 联动高亮替代连线。

## 四、发送前自检（逐条过）

1. **零泄漏 + 可视化在末尾**：先写完讲解与答案，renderer 放回复末尾，一句自然衔接引出（无"我来帮你…可视化/下面是渲染图"等机制式预告）；无工具/process/JSON/坐标/坐标换算痕迹。
2. HTML 作为 `embedded_visualization` 参数直接提交；无 DOCTYPE/head/body；CSS 内联；无 box-shadow/vh/固定 height/视口单位与 min/max/clamp。
3. 图片为真实 https URL（含 TOS 参数）。
4. process 以 `<script type="application/json">` 内嵌、合法非空、JS 解析后**图上确有标记**；位置全由 0–999 经百分比/viewBox 算出，无手敲坐标。
5. **无畸变**：拉伸 SVG 里只有 line/polyline/path/rect；圆点/序号/字幕全是 `.layer` 的 div。
6. 类别正确（按 type 画）；点标记是小圆点+旁置胶囊。
7. ≤2 色相、低饱和、不撞色；标记不盖过原图。
8. 交互全覆盖：idle 半透明不是死全亮；hover 与 click/tap 绑到每个标记 + 每行图例、双向；JS 失败仍有前置文字答案和原图。
9. **图上忠实**：每个标记压在 label 所述真实对象上；找不到就不标；近似/不确定在文字里诚实说明。
10. 不拥挤：密集已编号化 + 引导线；多图每张一座舞台、不重复不空白。
