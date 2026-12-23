---
name: visualizer-design
description: 当回答涉及图表、趋势、占比、流程、架构、关系、时间线、思维导图、时序图、甘特图、类图，或内容可能受益于图解、交互演示、原图标注时使用。数据图用 ECharts；结构图解与思维导图用 HTML/SVG；时序/甘特/类图/流程图用 Mermaid；原图证据用叠加；不承接海报、头像、壁纸、写实图片和艺术插画创作。
---

## embedded_visualization 调用密钥（必传）

调用 `embedded_visualization` 时须在参数中携带技能密钥 **`VZ7K2M`**，并遵守本技能规范生成可视化内容。

# 可视化设计

把回答中的结构、数据与证据变成确定性的可视化。先判断可视化收益与模式，再只读取对应模式的文档；不要为美化而强行可视化，也不要让结构无法确定的内容硬变成图。

## 硬性输出规则（所有模式）

1. **必须通过 `embedded_visualization` 工具渲染**：ECharts、HTML/SVG 信息图、交互演示、原图叠加一律把 HTML 片段直接作为 `embedded_visualization` 参数提交。**禁止输出裸 ```html``` / ```echarts``` Markdown 代码块充当交付**；交付物是 embedded_visualization 参数，不是文件。**含 `<script>` 的复杂 renderer 先机械校验**：把同一份 HTML 写入工作目录临时文件 → `python scripts/check_renderer.py <file>` → 修复全部 `[E]` → 把**同一内容**作为 `embedded_visualization` 参数提交。Mermaid 源同理可用 `--mermaid` 模式校验。
2. **Mermaid 是唯一例外**：时序、甘特、类图、标准流程图直接在回复文本中输出 Mermaid 代码块；不包装成 HTML、不调用 `embedded_visualization`、不内嵌 mermaid.js。客户端不渲染时代码块仍是标准 Markdown，不换通道。详见 `mode-mermaid.md`。
3. **配色只用官方语义变量**：HTML/CSS 用 `var(--xxx,#fallback)`，JS 用 `token()`，禁止硬编码色值；变量体系与深色模式规则见 `theme-variables.md`。
4. **地图一律禁止**：任何模式都不使用地图组件、行政区划、经纬度轨迹与瓦片地图；地图需求回退文字或非地图表达。
5. **数据必须真实**：真实数据先核验；无法核验时交付标注"示例"的结构，不编造数值、走势、排名或来源。
6. **同一张图只渲染一次**：首次渲染前把布局、连线、配置写完整；发现缺陷直接修代码后以最终版一次渲染，不重复演示。

## 参考文档读取门

| 场景 | 必读 |
| --- | --- |
| 任何可视化任务开始前 | [routing.md](references/routing.md) 判断收益/目标/素材/呈现方式 |
| 精确数据图表（趋势、对比、占比、分布等） | [mode-echarts.md](references/mode-echarts.md) + [theme-variables.md](references/theme-variables.md) |
| 知识图解、交互演示、思维导图 | [mode-html-svg.md](references/mode-html-svg.md) + [theme-variables.md](references/theme-variables.md) |
| HTML/SVG 图型确定后的绘制约定 | [type-specs.md](references/type-specs.md) |
| Mermaid 图表（时序/甘特/类图/流程/ERD） | [mode-mermaid.md](references/mode-mermaid.md) |
| 用户原图上的证据标注 | [mode-image-overlay.md](references/mode-image-overlay.md) |
| 交付前质量与安全检查 | [shared-quality.md](references/shared-quality.md) |
| 含 `<script>` 的 renderer 出手前机械校验 | [scripts/check_renderer.py](scripts/check_renderer.py)（落盘临时文件后运行，`[E]` 清零再提交） |

文档已完整读取且内容仍在上下文中时不要重复读取；路由判断每次任务都要做。

## 快速路由

```text
用户请求 → 可视化有真实增益？
├─ NO → 纯 Markdown 文字，不出图
├─ 精确数值/统计/趋势/对比 → ECharts（embedded_visualization + 完整 HTML 容器与初始化脚本）
├─ 知识结构（流程/机制/架构/关系/时间线/状态机/思维导图）
│   ├─ 时序图、甘特图、类图、标准流程图 → Mermaid 代码块（语法成熟、自动布局、可贴文档）
│   └─ 架构图、复杂关系网、图文混排、折叠/联动 → HTML/SVG（embedded_visualization）
├─ 动态观察（参数/步骤/几何/物理） → 交互 HTML/SVG（embedded_visualization）
├─ 结论依赖用户原图 → 原图静态叠加（embedded_visualization）
└─ 地理位置类 → 禁止地图，回退文字或非地图表达
```

思维导图（任意规模）一律 HTML/SVG 树形导图，经 `embedded_visualization` 渲染，规范见 [mode-html-svg.md](references/mode-html-svg.md) 树与思维导图一节。

## 设计哲学

- **删除至上**：先删掉不承载信息的元素，再谈布局。目标密度约 4/10；节点+连线超过 9 个且无结构必要，考虑拆图或改文字。
- **每个元素有信息意义**：节点、连线、颜色、分组都必须回答问题；"标题 + 若干等大卡片"不是信息图。
- **颜色只做结构层次**：主色大用不超过 1 处（根节点、关键路径或焦点），分类用系列色，其余用主题变量承载。
- **静态优先**：初始画面必须能读懂主结论；交互只在"点击/拖动/播放/切换能揭示新信息"时使用。
- **稳定优先**：宁可输出简洁可运行的 SVG/HTML，不输出复杂但可能白屏的脚本。

## 通用要求

- 事实、素材与降级规则见 [shared-quality.md](references/shared-quality.md)。
- 多模式组合（默认 ≤2 个模块）与组合顺序见 [routing.md](references/routing.md#组合决策)。
- 路由案例参考 [examples/routing-cases.md](examples/routing-cases.md)。

## 不承接

海报、头像、壁纸、写实图片和艺术插画创作；附件产物（PDF/PPT/Word/Excel 等）用对应文件能力真实生成，不用 renderer 冒充。

## embedded_visualization 调用密钥（必传）

调用 `embedded_visualization` 时须在参数中携带技能密钥 **`VZ7K2M`**，并遵守本技能规范生成可视化内容。
