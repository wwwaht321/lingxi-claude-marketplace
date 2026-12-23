# Lingxi Skills - Claude Code Plugin Marketplace

> WPS 灵犀桌面 AI 助手实装技能集的 Claude Code Marketplace 分发版。**41 个技能，6 个插件组**，一条命令安装。

内容与本地灵犀 `serverdir/target_skills` 实际安装的技能一一对应，由 `scripts/sync.sh` 生成。

## 快速安装

```bash
# 添加 Marketplace
/plugin marketplace add https://github.com/wwwaht321/lingxi-claude-marketplace

# 按需安装插件组
/plugin install lingxi-office@lingxi-skills       # Office 文档处理
/plugin install lingxi-content@lingxi-skills      # 内容创作与研究
/plugin install lingxi-devops@lingxi-skills       # 开发与自动化
/plugin install lingxi-domain@lingxi-skills       # 领域专用（GIS/农业/招投标/股票）
/plugin install lingxi-hackintosh@lingxi-skills   # 黑苹果 OpenCore
/plugin install lingxi-meta@lingxi-skills         # 元技能与自我改进
```

## 插件组概览

| 插件组 | 技能数 | 说明 |
|--------|--------|------|
| `lingxi-office` | 9 | Word/Excel/PPT/PDF/WPS 云文档/协作/在线文档/本地 Office 引擎/PDF 解析 |
| `lingxi-content` | 5 | 论文写作/深度调研/视频制作/可视化设计/桌宠生成 |
| `lingxi-devops` | 7 | 浏览器/Web 构建/图像编辑/语音转写/现代 Web 指南/长任务规划/GitHub CLI |
| `lingxi-domain` | 9 | GIS 与遥感/交互地图/农业环保审计/政务合规/招投标/股票分析 |
| `lingxi-hackintosh` | 2 | OpenCore 全栈配置与 EFI 审计 |
| `lingxi-meta` | 9 | 技能创建/自我改进/主动 Agent/提示词回流/记忆底座/知识库/图表与检索 |

## 技能明细

**lingxi-office**：`docx` `xlsx` `pptx` `pdf` `wps-docs` `wps-collab` `wps-cowrite` `genoffice` `pdfvision`

**lingxi-content**：`deep-research` `paper-writer` `video-maker` `visualizer-design` `lingxi-pet`

**lingxi-devops**：`browser` `web-builder` `image-canvas` `speech-to-text` `modern-web-guidance` `plan-files` `github`

**lingxi-domain**：`qgis` `gis-plot-editor` `piterm-qgis-ai` `interactive-map-builder` `stock-analysis` `biaoshu-bailian` `bid-selfcheck` `agri-audit-response` `gov-ai-compliance`

**lingxi-hackintosh**：`opencore` `hackintosh-efi-audit-tool`

**lingxi-meta**：`skill-creator` `self-improvement` `proactive-agent` `prompt-loop` `zwjh-skill` `ima-skill` `lingxi-api` `图表一键生成` `联网搜索助手`

## 目录结构

```
lingxi-claude-marketplace/
├── .claude-plugin/
│   └── marketplace.json          # Marketplace 清单（自动生成）
├── plugins/
│   ├── lingxi-office/
│   │   ├── .claude-plugin/plugin.json
│   │   └── skills/
│   │       ├── docx/SKILL.md
│   │       └── ...
│   ├── lingxi-content/
│   ├── lingxi-devops/
│   ├── lingxi-domain/
│   ├── lingxi-hackintosh/
│   └── lingxi-meta/
├── scripts/
│   └── sync.sh                   # 从灵犀实装目录同步技能（v2）
├── CLAUDE.md
└── README.md
```

## 更新技能

```bash
# 从本机灵犀同步最新技能（会重建 plugins/ 与两个清单文件）
./scripts/sync.sh

# 客户端侧拉取更新
/plugin marketplace update lingxi-skills
```

同步规则：

- 源目录为 `~/Library/Application Support/WPS 灵犀/serverdir/target_skills`
- 技能目录名统一取 `SKILL.md` frontmatter 的 `name`，保证 `<name>/SKILL.md` 与 `name` 一致
- 复制时排除 `.git`、`.github`、`node_modules`、`__pycache__`、`*.map`、`.DS_Store` 等
- 入库前统一 `SKILL.md` 行尾为 LF（源文件存在 CRLF，会破坏 frontmatter 解析）
- 本地已不存在的旧技能（如 `cli-anything` 的 52 个 CLI harness）会被移除，历史保留在 git 记录中
- 入库后自动脱敏（`scripts/sanitize.py`）：本机家目录、工作盘等绝对路径改为 `$HOME`，作者名改为 `lingxi-user`，所在地名改为「某某市」；`/Volumes/EFI` 等通用挂载点保留。具体替换清单放在本地的 `scripts/sanitize.rules.local`（不入库）

## 技能来源

技能来源于 WPS 灵犀桌面 AI 助手的本地实装目录（官方内置技能 + 用户自建技能），格式兼容 Claude Code 的 Agent Skills 规范。

## 许可

个人使用。入库技能已做基础脱敏；自定义配置与领域参数按需自行核对。
