# IAB HTML-first PDF 工作流

## 0. 轻量环境与字体预检

```bash
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_builder.sh" doctor \
  --check-fonts --output "<workspace>/pdf-doctor.json"
```

doctor 检查已选 Python、PDFium/Pillow、宿主 Browser Skill API 和现有 IAB 连接。普通 doctor 不建页、不导出、不扫描字体；check-fonts 才创建普通临时空白页，复用该 IAB 页面检测字体并关闭。它不证明最终导出/排版/发布一定成功。

本包仅使用 IAB，保留宿主注入的 BROWSER_IN_APP_PORT、SESSION_ID 和已有路由。默认 backend:iab，auto 是同义别名。缺少上下文时 IAB_CONTEXT_MISSING，连接/导出不支持时明确停止；没有独立浏览器发现、安装、启动或回退路径。不设置浏览器可执行文件，不搜索系统安装目录。CLI 不接受独立浏览器后端，不修改本包绕过失败。

生成中文 HTML 前读取 fonts.recommendation.family/weights，确认实际家族及常规/粗体。Windows 可考虑 Microsoft YaHei，Linux 可考虑 Noto，macOS 可考虑系统中文字体，但以检测为准。默认候选是替代关系；显式 doctor --font 要求每项确认。字体结果可随同一环境复用，字体/权限/运行环境变化后再检查。

fonts.checks 的 available/unavailable/unknown 区分家族、字重和检测证据。FONT_NOT_INSTALLED、FONT_WEIGHT_UNAVAILABLE、FONT_DETECTION_FAILED 等原因不混为一谈。继续使用 local-load + CDP 实际字面 + OpenType 字重核对，不把 CSS 自动回退认作安装成功；采样不能证明任意字符覆盖。未知字体不放行，不自动安装字体或修改全局配置。

builder、图片预处理和报告摘要共用 scripts/pdf_python.sh，使用实际标准库探针确认 Python 3.10+。PDF_BUILDER_PYTHON 是单个已验证的可执行路径，显式失败不回退。便携 Python 的既有 Library/bin 仅加入当前子进程 PATH，输出 UTF-8；见 python-tools.md。不要在 doctor 成功后换回裸 Python，也不要通过尾部 echo 或不保留退出码的管道掩盖错误。

| 错误 | 处理 |
|---|---|
| PYTHON_INTERPRETER_MISSING / UNAVAILABLE | 报告实际探针原因；宿主修复前不重复尝试 |
| PYTHON_DEPENDENCY_MISSING / UNAVAILABLE | 缺模块与 DLL 加载失败分别报告，不安装额外依赖 |
| IAB_CONTEXT_MISSING / IAB_UNAVAILABLE | 报告宿主上下文/连接阻塞，不切换引擎 |
| IAB_BROWSER_API_MISSING / UNAVAILABLE | 报告宿主 Browser API 布局/导入问题 |
| FONT_PREFLIGHT_FAILED | 查看家族、物理字重及首选字体证据，不删字体参数 |
| IAB_EXPORT_UNSUPPORTED | 前端导出能力未就绪，停止并保留原始错误 |

相同环境复用一次预检结果，环境/权限改变后才重做。已有 PDF 的独立 validate 不需要这些连接预检。

## 1. 目录与真源

新 PDF 始终从 HTML 构建。将最终 PDF 放在任务交付目录，将所有可编辑输入放在同目录的 `.src/`：

```text
<project_dir>/
├── report.pdf
└── .src/
    ├── index.html
    ├── OUTLINE.md
    ├── media/
    └── validate/
```

PDF 是渲染输出，不是编辑源。修改本技能生成的 PDF 时，先读取现有 `.src/index.html`，只做用户要求的修改并重新构建；不要从记忆重写整份文档。若源文件缺失，应先说明情况，不要假装可以无损恢复。

以上目录须位于当前已授权工作区；仅交付 PDF 不等于迁出或删除中间文件。宿主 WORKSPACE_DIR 用于提前检查路径，不能用当前 shell 目录猜测授权范围。路径源 fail 可按报告复制本任务生成的资源后重建；工作区内仍被拒绝时停止，不扩大权限。分阶段恢复、任务额度及错误字段见 testing.md。

## 2. HTML 与资源

HTML 至少包含：

- `<!doctype html>`；
- 与正文匹配的 `lang`；
- UTF-8 charset；
- viewport；
- 描述性 `<title>`；
- 明确的 Print CSS。

所有构建资源必须位于 HTML 所在的 `.src/` 目录内，或使用 `data:` URI。IAB 使用前端现有授权与资源策略，本包不增加 PDF 专用隔离策略；blockedRequests 为空不代表已独立核验资源授权。

推荐基线：

```css
@page { size: A4; margin: 0; }
* {
  box-sizing: border-box;
  print-color-adjust: exact;
  -webkit-print-color-adjust: exact;
}
html, body { margin: 0; }
body {
  /* 替换为 doctor 已确认的实际字体，不能原样使用占位值。 */
  font-family: "<confirmed-cjk-family>", sans-serif;
  font-weight: 400;
}
h1, h2, h3, strong, th { font-weight: 700; }
.page {
  width: 210mm;
  height: 297mm;
  position: relative;
  padding: 15mm;
  break-after: page;
}
.page:last-child { break-after: auto; }
section, figure, table, .card {
  break-inside: avoid;
  page-break-inside: avoid;
}
img {
  display: block;
  max-width: 100%;
  height: auto;
  object-fit: contain;
}
```

注意：

- `.page` 可以使用标准纸张的明确尺寸，但不要依靠 `overflow: hidden` 静默裁掉正文。
- 图表、地图、示意图和截图必须使用 `contain`。`cover` 会在自动溢出检查仍通过时裁掉坐标轴、图例或边缘内容。
- 图片像素宽度至少达到其 CSS 显示宽度，最好达到 2 倍；照片优先 JPEG，含透明或线条的素材优先 PNG/WebP。
- 不使用在线字体、CDN、远程脚本或远程图片。HTML 首选字体、标题/正文字重与构建参数必须一致；关键字体和所需字重均传入 `--font "字体名:字重"`，不能声明 Noto 再依赖 YaHei 静默回退，也不能删除所有字体参数掩盖缺失。字体选择完成后再设计字号、间距与分页。
- 避免 emoji 和生僻符号；无法可靠核对字体、字符与 PDF 坐标时脚本返回 unknown，不通过模型看图放行。

## 3. 构建

```bash
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_builder.sh" build \
  --html "<project_dir>/.src/index.html" \
  --pdf "<project_dir>/<slug>.pdf" \
  --validate-dir "<project_dir>/.src/validate" \
  --page-selector ".page" \
  --font "<confirmed-cjk-family>:400" \
  --font "<confirmed-cjk-family>:700"
```

参数：

| 参数 | 含义 |
|---|---|
| `--backend` | 默认 iab；auto 是同义别名，不支持其他引擎 |
| `--html` | HTML 真源 |
| `--pdf` | 最终 PDF 路径 |
| `--validate-dir` | 验证 PNG、文本和报告目录；默认是 HTML 旁的 `validate/` |
| `--page-selector` | 每个逻辑页的选择器，默认 `.page` |
| `--font` | 关键字体与字重，可重复；格式 `Family:weight` |
| `--dpi` | 验证 PNG 的 DPI，默认 150 |
| `--timeout` | 页面加载超时秒数，默认 30 |
| `--allow-empty-text` | 仅当用户明确需要纯图片 PDF 时使用 |
| `--render-pages issues\|all` | 默认 issues，所有页本地检查，只保存异常页图；all 保存全部 |

构建器顺序：

1. 通过普通 IAB Target.createTarget 获取自己的临时 Tab，加载本地 HTML；不创建独立浏览器进程。
2. 等待字体、图片和布局就绪，填写页码/目录，采集正文、代码、表格和边界；复核字体与现有 DOM/图片/字号审计。
3. **先执行源页面质量门禁。** fail/unknown 均不导出；保存 source-manifest、source-preflight、qc-report 与 report，返回 SOURCE_PREFLIGHT_FAILED。此时 rendered/published 为 false，exported:false，没有候选 PDF。
4. 源规则通过后，调用 Browser.export_to_pdf，底层 Page.printToPDF，保存 candidate.pdf；再次核对源稳定性并绑定 PDF 哈希。
5. PDFium 核对最终页数、A4、文本/字符位置、可见性、表格/目录/代码及占位符；本地渲染全部页，默认仅异常页写 PNG。
6. 全部门禁通过才保存 validated.json，以排他创建写正式 PDF，再读回核验 SHA-256。保留全部证据，不删除旧文件，不覆盖已有目标。
7. 返回统一 agentAction。deliver 立即交付结束；repair_source 按明确 fail 最多修复三轮；unknown 或环境/发布异常为 stop，不能由模型看图补判。

## 4. 报告与停止条件

每轮在 validate 根目录下创建 build-<id>/，报告路径由 reportPath 返回。

| 产物 | 何时存在 |
|---|---|
| source-manifest.json / source-preflight.json / qc-report.json / report.json | 源预检失败时即保留；清单尚无 pdfSha256，quality.scope:source-only，accepted:false |
| candidate.pdf / pdf-inspection.json / extracted.txt | 实际导出后；必要最终规则仍可能阻止发布 |
| validated.json | 候选与完整门禁通过后；不等于已发布 |
| 正式 PDF | 构建结果为 `agentAction.action: deliver` 时交付 |

源预检通过只代表源规则通过，不能代替完整构建。最终交付、修复或停止直接按构建结果的 `agentAction.action` 执行；完整验收与发布条件由脚本统一判断。

agentAction 是唯一处置结论，顶层和 errors 中的 suggestedAction 与其同步；原始 code/reason/exceptionType 不改写。明确禁止的伪元素可见文字为 source.generated_text:fail，可改成真实文本后重新完整构建；空 content 的纯装饰不因此判错。复杂变换、无法映射的文字等仍为 unknown/stop，不将未知结果改为通过。

SOURCE_PREFLIGHT_FAILED 在导出前停止；RENDER_FAILED 指加载/导出阶段；VALIDATION_FAILED 指最终验证；PUBLISH_FAILED 不能通过重渲染解决。清理/报告写入告警保留原始原因，已验证发布时不重建。不人工复制候选、删除目标、手改 PDF 或换打印命令绕过策略。

advisories 只报告，不因图片不足 2 倍显示分辨率、密度或留白而重建。成功后不追加 PDF render、模型页图检查或独立 validate。修复时优先减内容或加页，不压到 8pt 以下、不裁切隐藏。

## 5. IAB 导出边界

scripts/iab_backend.py 复用宿主 Browser Skill，不重复实现 HTTP/Base64 协议。实际命令为 **Page.printToPDF**，不使用 Page.exportToPDF 或自定义 print_to_pdf。页面创建/attach/导航/执行脚本/关闭继续使用现有 Session/Tab 管理；只关闭自己创建的目标，不结束共享 Session。

Browser 脚本从宿主 SKILL_PATH/browser/scripts 加载；开发可显式设置 PDF_BUILDER_BROWSER_SCRIPTS。Session、资源授权、隔离和取消回收沿用现有 IAB 机制，本包不增加专用分区或安全策略。报告保留 source.backend、browser.selected.source 与分阶段计时；日志中的 IAB 路径证据不能代替历史进程采样。

完整接口见 iab-export-api.md，验收范围见 script-qc.md，交付处理见 testing.md。
