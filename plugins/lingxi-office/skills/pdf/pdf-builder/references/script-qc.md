# 固定 A4 脚本验收规范

本技能使用脚本决定结构与可计算排版是否通过；不调用视觉模型。必要规则 `fail` 或 `unknown` 都不能交付。完整示例见 `scripts/tests/fixtures/standard-report.html`；中文长表示例为 `chinese-table-flow.html`。

## HTML 规范

- `@page {size:A4;margin:0}`；body margin 为 0。每个 `.page` 必须是固定 `width:210mm;height:297mm;box-sizing:border-box;position:relative;break-after:page`，最后一页不分页。不能仅用 min-height，也不能嵌套 `.page`。默认内边距建议 15-18mm。
- 全部正文放在 `.page` 内。页眉页脚使用 `data-region="header"`/`"footer"`；其余默认为 body。正文不得越出版心，页眉页脚不得越出纸张或遮住正文。元素 ID 由检查器自动生成，HTML 的 id 仍需唯一。
- `.page data-section="cover|front|body"` 决定页码：cover 不编号，front 大罗马从 I 开始，body 阿拉伯从 1 开始；省略时为 body。页脚用 `<span data-page-number></span>`，由脚本填写。
- 目录用 `<nav data-qc="toc"><a href="#heading-id"><span>标题</span><span data-toc-page></span></a></nav>`。目标必须是当前文档有唯一 id 的真实 h1-h6，目录文字与目标标题一致。页码由脚本按目标所在逻辑页填写，再核对最终物理页上的文本/坐标，不能手算或依赖 Word 式域刷新。
- 代码用 `<pre><code>原始代码</code></pre>`，white-space 为 pre/pre-wrap/break-spaces，子节点不能覆盖成 normal。原文包含缩进与空行，不做折叠空白的比较；PDF 的空格提取不可靠，使用非空白字符及行/横向位置核对渲染空白。太长的代码应在源 HTML 显式分段，不能 overflow:hidden。
- 表格必须有 thead，使用正确的 colspan/rowspan，每行落在一个指定页面内。长表显式拆成多个 table，各片段重复表头，并设置相同 `data-table-group`；脚本检查相同组表头一致。不能指望浏览器把大表自动拆到下一页。超高行需修改内容或显式拆分。
- 图片使用 img，向量图可用 SVG。资源要求沿用原有工作流。canvas、CSS background-image、复杂变换、滤镜、固定/粘滞定位、复杂透明叠放等不属于本规范可确认布局，返回 unknown。半透明祖先也不通过。脚本不识别图像内容语义。
- 中文字体须经 doctor 预检并传入关键 `--font`。构建还会自动提取中文首选 CSS 字体/字重，通过 local() + CDP + OpenType 检查，不把 CSS 回退当作原字体已安装。未知字体不放行。

- 可见文字必须是实际 DOM 文本。::before/::after 的非空 content 是明确的 source.generated_text:fail，移到真实文本节点后重新完整构建；content:"" 的纯装饰不因此阻断。
- 自动列表标记（含默认数字、圆点及自定义 marker）为 source.list_marker:fail；需要编号时写入真实文本并禁用生成标记。不禁止无生成标记的 ol/ul。改变文字显示的 text-transform 为 source.text_transform:fail：直接书写最终显示文本并设为 none；已是目标大小写的 ASCII 文本不因此阻断。不以忽略大小写或丢弃多余数字的方式放宽最终验收。

## 检查和判定

导出前等待字体/图片与布局稳定，记录文本、字符框、代码原文、表格行列、目录目标和页码。先以 source-only 范围执行源门禁，fail/unknown 均不调用导出；通过后才生成 PDF。导出后再次采集，内容/几何/诊断发生变化返回 unknown。CSS px 转换成 PDF pt，以每个逻辑页的原点对齐对应物理页，绝不把整篇 DOM 的 Y 值直接除以纸高猜分页。

PDFium 读取最终字符与坐标，要求文字与源页可对应；正常正文忽略布局空白，代码保持原文并核对横向位置。水平容差为 2pt，纵向容差考虑字体度量（至少 4pt）；无法映射不判通过。PDF A4 尺寸容差为 1pt。

### 受限的表格重排核对

先按原有严格坐标核对；失败时，仅对具有新采集元数据的一张普通表格尝试结构核对。不增大全局容差，不修改 HTML 或 PDF。要求表格直接位于 `.page` 普通文档流，2–8 列、无合并单元格，首列为单行且唯一的行标签；之后只能有可确认同向移动的普通正文，不能有代码、表格、图像、目录或定位内容。

逐单元格精确核对完整文字、列范围、行顺序、实际字号、可见性与版心边界，拒绝重复/缺失/多余文字及可确定的文字重叠。首行锚点须与源位置接近；后续行和表后正文只能在 48pt 上限内重排。该上限仅用于已核实的表格结构与后续流，不能用于容忍任意正文漂移。页眉页脚、表前文字、代码和图片仍执行原有坐标规则。

通过时报告 `table.reflow: pass` 及行列、表后位移证据；无法唯一定位、超过上限、旧清单缺少元数据等仍保留 unknown，不因“看起来正常”放行。字符坐标与行内核对不等于对任意边框绘制或审美作保证。

所有页面执行本地渲染。字符区域对比度低于 8（RGB 0-255）判不可见；图像区域对比度低于 8 返回 unknown。这是确定性可见性启发式，不能证明任意图片内容完整或正确。源端另外检查裁切、文字重叠和可确定的遮挡，正常祖先底纹/嵌套不误判。复杂绘制/特殊字形可能被保守阻止，不代表安装缺失或确定内容丢失。

外部 SVG 通过 img 嵌入时，PDF 可提取到图像内部文字；位于已登记 img 区域内的这类附加文字按图像内容处理，不冒充正文逐字核对。内联 SVG 的 text/tspan 可测文字仍参与源/PDF 对应检查。

正文字符框覆盖率超过 65%、行距小于字号的 1.1 倍只给紧凑排版告警；这些不是审美合格线。低于 8pt、越界、遮挡等客观问题仍阻断。

## JSON 与兼容性

`quality` 含 `status`、`accepted`、`scope`、`checks`、`counts`、`limits`。每项记录规则 ID、状态、物理页（从 1 开始）、元素 ID、expected/actual。无代码/表格/目录时相关项 `not_applicable`；warning 不阻断。

构建必须满足原有门禁及 `quality.accepted` 才发布。源清单保存 `htmlSha256` 与 `pdfSha256`；独立复验提供 `--source-manifest`，哈希错配拒绝。清单是本地审计证据，不是抗伪造签名或内容真实性证明。

build 的 `agentAction` 与顶层/errors 的 suggestedAction 同步：`deliver` 是终态，立即交付，warning 只报告；`repair_source` 只按 fail 证据最多修复三轮；`stop` 报告限制。禁止使用模型读取页图（含抽查）、审美重建或忽略 unknown。此字段与 Skill 指令约束 Agent 行为，不是宿主层面的工具禁用机制。

`build/validate --render-pages issues|all` 默认 issues。全部页本地检查，默认仅异常页写 PNG，正常 `pngs: []` 合法；all 保存全部页图。无需模型读取任何一页图片。

未提供源清单的 validate 维持 PDF 本体检查，不启动浏览器，`scope:pdf-only/accepted:false`。不能将基本 `ok:true` 用作新文档完整验收。

源预检失败为 SOURCE_PREFLIGHT_FAILED / stage:source_preflight，保留未绑定清单与 source-preflight.json，不生成候选。source-only 的 status:pass 也不等于 accepted:true；只有完整 PDF 验证和发布通过才允许交付。最小中文表格样例为 scripts/tests/fixtures/minimal-chinese-table.html（1 页、2 列、含表头 4 行）。
