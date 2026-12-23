# Lingxi Skills Marketplace

本仓库是 WPS 灵犀桌面 AI 助手实装技能的 Claude Code Plugin Marketplace 分发版。

## 关键文件

- `.claude-plugin/marketplace.json` - Marketplace 清单（由 sync.sh 自动生成）
- `plugins/<group>/.claude-plugin/plugin.json` - 各组插件清单（自动生成）
- `plugins/<group>/skills/<name>/SKILL.md` - 技能本体
- `scripts/sync.sh` - 从本机灵犀技能目录重建本仓库结构

## 插件组

- **lingxi-office**（9）：docx, xlsx, pptx, pdf, wps-docs, wps-collab, wps-cowrite, genoffice, pdfvision
- **lingxi-content**（5）：deep-research, paper-writer, video-maker, visualizer-design, lingxi-pet
- **lingxi-devops**（7）：browser, web-builder, image-canvas, speech-to-text, modern-web-guidance, plan-files, github
- **lingxi-domain**（9）：qgis, gis-plot-editor, piterm-qgis-ai, interactive-map-builder, stock-analysis, biaoshu-bailian, bid-selfcheck, agri-audit-response, gov-ai-compliance
- **lingxi-hackintosh**（2）：opencore, hackintosh-efi-audit-tool
- **lingxi-meta**（9）：skill-creator, self-improvement, proactive-agent, prompt-loop, zwjh-skill, ima-skill, lingxi-api, 图表一键生成, 联网搜索助手

## 同步

```bash
./scripts/sync.sh
```

脚本以显式的「组:源目录:仓库目录名」映射表工作，源目录为
`~/Library/Application Support/WPS 灵犀/serverdir/target_skills`。
增删技能时同时修改脚本里的 `MAPPING` 与 `group_desc`，再重新运行，不要手工改 `plugins/` 与两个 json 清单。
