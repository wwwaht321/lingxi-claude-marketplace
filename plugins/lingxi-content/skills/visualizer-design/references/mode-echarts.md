# ECharts 精确数据图表

## 读取门

生成、修改或审核任何 ECharts 输出前，**必须完整读取**：`mode-echarts.md`、`theme-variables.md`。没有读完不得开始写 option。

## 一、适用范围

仅当用户请求或内容本身适合数据图表表达时使用：

| 数据/任务形态 | 推荐类型 |
|---|---|
| 时间趋势、连续变化、走势对比 | `line` |
| 分类对比、排行、Top N（长类目优先横向柱） | `bar` |
| 总量构成、占比（分类多时改 `bar`） | `pie` |
| 双指标关系、相关性、聚类（第三指标用气泡大小） | `scatter` |
| 多维能力/指标画像 | `radar` |
| 4–8 个顺时针顺序有意义的类目单系列 | `polar` |
| 二维矩阵强度/相关性矩阵（禁止地图热力） | `heatmap` |
| 金融开高低收（顺序固定 `[open, close, lowest, highest]`） | `candlestick` |
| 统计分布、离群值 | `boxplot` |
| 结构层级 | `tree` / `treemap` / `sunburst` |
| 流向与转移 | `sankey` |
| 阶段增减对账（期初 + 各项增减 = 期末） | `waterfall`（透明基座堆叠柱 + carry 连接线） |
| 阶段转化 | `funnel` |
| 单指标进度/状态 | `gauge` |
| 多指标混合 | 多 `series` / 多轴（轴单位必须清楚） |

**不适合 ECharts 的场景直接剔除**：普通问答、写作、代码调试等非图表任务；几何证明、状态机逐步动画、卡片 UI 等 HTML/SVG 场景；地图类需求（一律禁止）；没有可靠数据且用户需要真实图表时，只说明无法生成并给取数方案，不编造。

## 二、唯一输出格式

图表必须**通过 `embedded_visualization` 输出完整 HTML**（容器 + IIFE 初始化脚本）。**禁止只输出裸 ```echarts``` option 代码块**——部分客户端无法渲染，图表空白。option 结构可先在心里构思，实际交付只能是完整 HTML。

```html
<div id="chart" style="width:100%;max-width:720px;height:380px;margin:0 auto;"></div>
<script>
(function () {
  function render() {
    var el = document.getElementById('chart');
    if (!el) return;
    if (!window.echarts) { el.innerHTML = '图表库加载失败'; return; }
    var chart = echarts.init(el);
    var token = function (n, fb) {
      var v = getComputedStyle(document.documentElement).getPropertyValue(n).trim();
      return v || fb;
    };
    chart.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis', triggerOn: 'click', renderMode: 'richText', confine: true, textStyle: { fontSize: 10, lineHeight: 14 }, padding: [6, 8] },
      legend: { top: 8, itemWidth: 14, itemHeight: 8, textStyle: { color: token('--muted-foreground', '#6B7280'), fontSize: 11 } },
      grid: { left: 56, right: 54, top: 56, bottom: 60, containLabel: true },
      xAxis: { type: 'category', data: ['A', 'B', 'C'], axisLabel: { color: token('--muted-foreground', '#555'), fontSize: 11, hideOverlap: true } },
      yAxis: { type: 'value', axisLabel: { color: token('--muted-foreground', '#555'), fontSize: 11 } },
      series: [{ name: '系列', type: 'line', smooth: true, data: [1, 2, 3], itemStyle: { color: token('--viz-series-1', '#8BC8EA') }, lineStyle: { color: token('--viz-series-1', '#8BC8EA'), width: 2 }, labelLayout: { hideOverlap: true } }]
    });
    window.addEventListener('resize', function () { chart.resize(); });
  }
  if (window.echarts) { render(); }
  else {
    var s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js';
    s.onload = render;
    s.onerror = function () { var e = document.getElementById('chart'); if (e) e.innerHTML = '图表库加载失败'; };
    document.head.appendChild(s);
  }
})();
</script>
```

硬性要求：

- 容器必须设置明确的 `width` 和 `height`（如 `width:100%;max-width:720px;height:380px;margin:0 auto`），否则画布尺寸为 0 静默失败。**max-width 按图型取合理阅读宽度**：雷达/饼/环形/单系列 480–560px，常规柱线图 640–720px，多系列复杂大图可放宽到 900px。
- 脚本 IIFE 包裹；`window.echarts` 不存在时先动态加载 CDN（jsDelivr，严禁 BootCDN），加载失败容器内显示可读提示。
- option 自包含，不依赖外部变量、DOM 或 CSS class；无注释，避免解析失败。
- HTML 结构优先输出，CSS 与 JS 后置；代码保持精简。
- 图表前后各配一句文字：前一句说明数据来源与口径，后一句给关键结论。

## 三、真实数据与降级

- 涉及实时、权威或历史真实数据时，必须先基于可用工具核验；不能核验时不得伪造数值、走势、排名、股价、财务指标或来源。
- 用户只要"示例/模板"时可用示例数据，但必须在图表前后明确标注"示例数据，仅用于展示结构"。
- 没有可靠数据时优先文字说明 + 取数方案，不为可视化硬造图表；不为布局删减真实数据。

## 四、option 设计规范

### 4.1 基础样式

1. **背景**：`backgroundColor: 'transparent'`。
2. **标题**：默认不设 `title`（图名由 `embedded_visualization` 的 `name` 参数承担）；仅同一回复多图并存需区分、或需 `subtext` 标注数据口径/来源时才设置，text 简短、字号 14-16，长口径放 subtext 或正文。
3. **图例**：多系列必须配 `legend`；系列多时 `type: 'scroll'`；`itemWidth` 12-16、`itemHeight` 8-10。
4. **单位**：轴名、tooltip、label 与正文的单位口径一致（如"收入（万元）"）。
5. **颜色**：系列色用 `token('--viz-series-N', '#…')`，低饱和清透；单图主色不超过 1-2 个。面积填充可用系列色 rgba 形式（如 `rgba(139,200,234,0.18)`）。
6. **数值精度**：百分比、增长率、均值保留合理小数位，禁异常长小数。
7. **文字色（深色模式关键）**：Canvas 不解析 `var()`，ECharts 默认深灰文字在深色宿主不可读。所有文字字段显式 `token()`：主文字 `token('--foreground', '#1A1B1C')`，次要 `token('--muted-foreground', '#555')`。
8. **大数格式化**：按量级换算为直观单位（万、亿、kg、吨、%等），用 `.toLocaleString()` / `Intl.NumberFormat` 加千分位；tooltip 与 axisLabel 单位口径一致，换算方式在图附近说明。

### 4.2 Tooltip

- 必须包含 `triggerOn: 'click'`、`renderMode: 'richText'`、`confine: true`。
- 直角坐标用 `trigger: 'axis'`；饼/漏斗/树/桑基用 `trigger: 'item'`。
- `textStyle.fontSize` 10-11、`lineHeight` 14-16、`padding: [6, 8]`。
- 默认 tooltip 可读时不写 formatter。richText formatter 只能返回纯文本，禁 HTML 标签；换行用 `String.fromCharCode(10)`。
- 多 series formatter 用 `for` 循环按 `seriesName` 查找，缺少时跳过不抛异常。

### 4.3 Callback 安全

- 所有 function 兼容 ES5：禁止箭头函数、`let`、`const`、可选链、模板字符串、解构、`Array.prototype.at`。
- 不访问 `params.option`、`window`、`document`；访问 `params`/`data`/`value`/数组下标前判空。
- 动态颜色优先提前写入 data item 的 `itemStyle.color`；必须用函数时只依赖 `params.dataIndex` 和闭包静态数组。

### 4.4 自由布局 / 非坐标轴图

- Tree：树形/层级数据优先 `tree`，复杂网状才 `graph`；`label` 与 `leaves.label` 分开配置；LR/RL 方向按叶标签所在侧预留 left/right；节点多或层级深时降低 `initialTreeDepth`、缩短展示名（完整名放 tooltip），或改 TB 方向。
- Graph：节点少且布局可控才用 `layout: 'none'`；固定坐标逐个校验节点在可见区域内，矩形节点宽 70-140；力导向 `layout: 'force'` 时配 legend 按社区显隐、`emphasis.focus: 'adjacency'`。
- 通用：首帧、完全展开后和关键交互状态都不裁切不拥挤；外置 label 设置合理 `width` 和 `overflow: 'break'/'breakAll'`；空间不足时优先缩短文本、降低字号、降低首屏密度或用 tooltip 补充。

### 4.5 特殊数据格式

- 数组型数据点 tooltip 显示业务可读中文字段名，不显示默认维度英文。
- 多维数组 data item 只放数据维度；单点样式用 `{ value: [...], itemStyle: {...} }`。
- candlestick 顺序 `[open, close, lowest, highest]`。

### 4.6 轴名布局（硬规则）

`nameLocation` 默认 `'end'` 朝画布边缘，`containLabel: true` 不为轴名避让——长轴名必然溢出。第一版 option 就要按长度分级：

| 场景 | nameLocation | 配套要求 |
| --- | --- | --- |
| 轴名 ≤ 3 全角字符 | 可用 `'end'` | x 轴 `right` ≥ 40；y 轴 `top` ≥ 60 |
| 轴名 > 3 全角字符或含单位括号 | 一律 `'middle'` | x 轴 `nameGap` 30 / `bottom` ≥ 60；y 轴 `nameGap` 40 / `left` ≥ 56 |
| 拿不准 | `'middle'` | middle 无条件安全 |

- `nameGap` 必须大于刻度标签块：x 轴标签 `rotate` 时加大（rotate 45 取 50+）；y 轴 nameGap 大于最宽刻度标签。
- 轴名 ≤ 6 全角字符；超长缩短为单位，完整口径放 `subtext` 或 tooltip。
- 类目含义自明或单位已交代时，直接省略轴名。
- 轴名样式：`nameTextStyle: { fontSize: 11, color: token('--muted-foreground', '#555') }`。

### 4.7 防重叠与防挤压

- 密集标签（scatter/graph/timeline）强制 `labelLayout: { hideOverlap: true }` 或 `moveOverlap: 'shiftY'/'shiftX'`；节点 > 8 个或均长 > 8 字符时改用 tooltip 替代或局部隐藏，禁止文本互相覆盖。
- 长 tooltip 配 `confine: true`，必要时 `extraCssText: 'white-space:normal;word-break:break-all;max-width:300px;'`。
- Flex/Grid 包裹图表容器时，父元素加 `min-width: 0` 防卡死；容器高度用固定 px（如 `height: 280px`），禁 `calc(100% - xx)`。
- 直角坐标图必须配 `grid: { left, right, top, bottom, containLabel: true }`。
- 时间轴大量密集节点时放弃 ECharts timeline 组件，改用 HTML/CSS 垂直时间线（`mode-html-svg.md`）。

## 五、数据图型反模式速查

定稿 option 前逐条对照；命中任意一条先改数据组织，不靠缩小字号硬塞：

- **bar**：>8 根还不分组（长标签/多类目转横向柱）；y 轴截断不从 0 起，歪曲量级对比；焦点色 >1 根（"都重要"=都不重要）；3D 挤出；类目标签旋转 >45°。
- **line**：>5 系列（视觉糊，拆图或减系列）；采样数据用平滑曲线（折线才诚实）；4+ 系列全部带点（只有焦点系列带点）；不连续数据段必须留视觉缺口；双轴单位或零点不一致——本图型唯一不可原谅的错误。
- **scatter**：>30 点不做聚合处理；真散的数据强加趋势线；每点贴标签（只标焦点 + 1–2 个离群点）；临时拿气泡大小编码第三维——第三值真重要就上气泡图且面积 ∝ 数值，不重要就一句轴标签更便宜。
- **waterfall**：悬浮柱缺 carry 连接（总量守恒是图的主张本身）；仅靠色相表正负（灰度/色弱下失效，用填充深浅 + 方向承载）；截断值轴；>1 个小计（拆两张图）；中途换单位。
- **heatmap**：行或列各配一种色相（色相编码类别不编码数量，数量交给单色深浅）；无符号数据用多色相发散色带（蓝白红只留给有符号且中心有意义的数据）；焦点格 >1 个；用连续 colorbar 代替离散色带（精确值直接写进格子）；悄悄删掉让图"不干净"的行/列（注脚必须交代）。
- **radar**：>5 系列（拆两图或换对比表）；轴不归一化就画（雷达比形状不比绝对值，先归一到同一 0–N）；内环非零起步放大差异；逐系列全加点（只有焦点系列带点）；2 个系列用对比柱或两行表格；混入非量化维度。
- **sankey**：进出流之和 ≠ 节点高度（不守恒=错误不是设计）；<4px 细流（并入 Other）；每条流一种颜色（普通流统一 muted，焦点流才用焦点色）；交叉 >1 次（重排该列节点顺序）；单一收窄无分合流用漏斗，无粗细变化也无分合流用流程图。手绘版另守：缎带垂直正交接柱（斜接=脱离节点）、列间标签居中放沟槽不加遮罩块。
- **treemap**：>8 格无 Other 桶；声明的合计与格子对不上（对不上必须在图旁说明取整口径）；条带切割布局（要 squarified 面积优先）；彩虹填色（破坏排序阅读）；静态图嵌套 >2 层（第三层无交互不可读）；等宽切片（那是 100% 堆叠柱，面积信号全丢）。
- **polar / 饼、环形**：非零内基线；填充扇区或渐变带暗示面积编码数量（角度/半径才是数据）；切线方向或旋转的类目标签；同图多系列；截断到非零最小值；把缺失值当 0；类目按值重排打乱本有意义的环形顺序（pie 同守这几条）。

## 六、降级

ECharts CDN 失败 → 容器内可读文字提示；数据不可靠 → 文字 + 取数方案；需求本质是结构图 → 交回路由走 Mermaid/HTML/SVG。

## 七、出手前最后一眼

提交 embedded_visualization 前 10 秒扫一遍：

- 容器 `width:100%` + 明确 `height` + `max-width` 按图型（480–900px）。
- IIFE + `window.echarts` 判在 + jsDelivr 动态加载 + 失败可读提示。
- 所有文字色 `token()`（深色可读）；系列色 `--viz-series-N`。
- 轴名 >3 全角字符 → `middle` + `nameGap`；拿不准一律 middle。
- 图名走 `embedded_visualization` 的 `name`；不设 `title`（多图并存才设）。
- 数据真实或标注示例；单位与轴、tooltip、正文一致。
- tooltip：`triggerOn:'click'` + `richText` + `confine:true`。
- 反模式速查逐型扫一眼，命中先改数据组织。

含 `<script>` 的复杂图：先落盘跑 `scripts/check_renderer.py`，`[E]` 清零再提交。
