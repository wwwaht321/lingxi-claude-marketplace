# PDF 创建指南

通过 Browser Skill 导出 PDF，不另行安装或启动独立浏览器。仅支持固定 210mm × 297mm 的 `.page`。HTML 是可编辑真源，后续修改改源重建，不直接修补 PDF 二进制。

**交付即终点：** `agentAction.action: deliver` 后立即交付并结束。不再渲染、读取 PDF 页图（含抽查）、独立复验或美化重建。非阻断告警只简述。原始照片选材可以看图。

## 必读文件

| 场景 | 阅读 |
|---|---|
| 任何新 PDF 创建 | [workflow.md](pdf-builder/references/workflow.md)、[script-qc.md](pdf-builder/references/script-qc.md) |
| 版式/正文/图表 | [visual.md](pdf-builder/references/visual.md)、[prose.md](pdf-builder/references/prose.md)、[charts.md](pdf-builder/references/charts.md) |
| 图片处理、摘要、自写 Python | [python-tools.md](pdf-builder/references/python-tools.md) |
| 失败处理与交付 | [testing.md](pdf-builder/references/testing.md) |

以上参考文档位于 `$SKILL_PATH_BASH/pdf/pdf-builder/references/`；构建脚本仍位于 `$SKILL_PATH_BASH/pdf/pdf-builder/scripts/`。

## 工作流

0. 首次使用当前环境时运行一次，同一宿主/字体/依赖/权限环境未变则复用：

   ```bash
   bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_builder.sh" doctor \
     --check-fonts --output "<workspace>/pdf-doctor.json"
   ```

   退出码 0 且 ok:true 才继续。按实际检测结果选择字体；doctor 未执行打印，导出状态 unverified 不表示失败。

   后续继续使用本包 Shell 入口，不改用裸 Python 反复探测；保留原始错误和退出码，解释器或权限故障停止，环境改变后才重新预检。

1. 最终 PDF 放在交付目录；HTML、大纲、资源及验证记录保留于同目录 `.src/`：

   目录须位于当前已授权工作区。“仅交付 PDF”不代表删除或迁出源文件；不要为减少交付文件数改用系统临时目录。若用户明确禁止必要的中间文件，先说明流程限制。

   ```text
   <project_dir>/
   ├── <slug>.pdf
   └── .src/
       ├── index.html
       ├── OUTLINE.md
       ├── media/
       └── validate/
   ```

2. 写 HTML 前使用 doctor 已确认的中文家族与 400/700 所需字重。Windows 的 Microsoft YaHei、Linux 的 Noto、macOS 系统字体只是候选，不可假定存在。HTML 首选字体和 `--font` 保持一致，不删字体参数掩盖问题。图片/字体/图表使用 .src 内文件或 data URI。
3. 文本型文档先写 OUTLINE.md。按 script-qc 的固定页规范写 HTML：真实 DOM 文本、标准表格、pre/code、唯一标题 ID、明确正文/页眉/页脚。不用 CSS content 生成可见文字。图片预处理在首次构建前通过共用入口完成。
4. 构建器自动完成源页面预检、PDF 导出、质量验收和发布：

   ```bash
   bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_builder.sh" build \
     --html "<project_dir>/.src/index.html" --pdf "<project_dir>/<slug>.pdf" \
     --validate-dir "<project_dir>/.src/validate" --page-selector ".page" \
     --font "<confirmed-cjk-family>:400" --font "<confirmed-cjk-family>:700"
   ```

5. 按 stdout 首部的 `agentAction.action` 执行；`deliver` 时交付返回的正式 PDF 并结束。
6. repair_source 仅按明确 fail 定点修复，最多三轮，每次新输出名。路径问题只复制本任务生成的源及资源到已授权工作区，不覆盖用户输入；大小写及列表编号写成真实文本。浏览器不可用时由脚本先检查连接，仅在恢复且确认安全时有限重试；打印状态不明不重发，不默认关标签。stop 后报告原因，不再手动完整重建或猜测修复。unknown 不放行，不得看图补判、手动复制候选或删掉检查绕过门禁。

## 不可跳过的规则

- `.src/` 是后续修改依据，不覆盖、删除或重写无关输入。
- 正文通常不低于 10pt，任何可见文字不低于 8pt；不缩字/裁切/隐藏内容来“修复”。
- 图表/地图/截图使用 contain；只有明确可裁剪的装饰照片使用 cover。表格长时显式拆分并重复表头。
- 不把正文整体栅格化，不交付 TODO/TBD 等占位内容，不引用网络资源。
- 每轮独立目录保留候选和验证记录，不覆盖正式目标。
- 所有页仍执行本地脚本检查，默认只保存异常页 PNG；生成 PNG 不表示可以送模型查看。
- 最终只交付 PDF；源文件保留工作区，用户要求时再交付源文件。

## 复验

仅在用户要求复验/诊断时使用，成功 build 无需重复执行：

```bash
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_builder.sh" validate \
  "<project_dir>/<slug>.pdf" --output "<project_dir>/.src/revalidate" \
  --source-manifest "<匹配的已导出 source-manifest.json>"
```

完整复验必须提供与目标 PDF 匹配的已导出清单；不传清单仅检查 PDF 本体。用户提供的已有 PDF 操作见 [PDF 处理指南](SKILL.md)。
