# Lingxi Skills - Claude Code Plugin Marketplace

> WPS Lingxi agent 技能集的 Claude Code Marketplace 分发版。84 个技能，6 个插件组，一条命令安装。

## 快速安装

```bash
# 添加 Marketplace
/plugin marketplace add <你的仓库地址>

# 按需安装插件组
/plugin install lingxi-office@lingxi-skills       # Office 文档处理
/plugin install lingxi-content@lingxi-skills      # 内容创作与研究
/plugin install lingxi-devops@lingxi-skills       # 开发运维自动化
/plugin install lingxi-domain@lingxi-skills       # 领域专用技能
/plugin install lingxi-meta@lingxi-skills         # 元技能与自我改进
/plugin install cli-anything@lingxi-skills        # 50+ CLI 工具驱动
```

## 插件组概览

| 插件组 | 技能数 | 说明 |
|--------|--------|------|
| `lingxi-office` | 7 | Word/Excel/PPT/PDF/WPS云文档/印章 |
| `lingxi-content` | 6 | 论文写作/深度调研/手绘PPT/公众号写作/横纵分析/拆书 |
| `lingxi-devops` | 8 | Docker/浏览器自动化/桌面控制/Web构建/工作流/视觉 |
| `lingxi-domain` | 5 | 农业普查/农业环保/招标审计/股票分析/摄像头管理 |
| `lingxi-meta` | 6 | 技能创建/自我进化/知识管理/文档整理 |
| `cli-anything` | 52 | Krita/Blender/OBS/iTerm2/QGIS/Mermaid 等 50+ 工具 |

## 目录结构

```
lingxi-claude-marketplace/
├── .claude-plugin/
│   └── marketplace.json          # Marketplace 清单
├── plugins/
│   ├── lingxi-office/
│   │   ├── .claude-plugin/
│   │   │   └── plugin.json
│   │   └── skills/
│   │       ├── docx/SKILL.md
│   │       ├── xlsx/SKILL.md
│   │       └── ...
│   ├── lingxi-content/
│   ├── lingxi-devops/
│   ├── lingxi-domain/
│   ├── lingxi-meta/
│   └── cli-anything/
├── scripts/
│   └── sync.sh                   # 从灵犀同步技能到 Marketplace
├── CLAUDE.md                     # 项目说明（Claude Code 会自动读取）
└── README.md
```

## 更新技能

```bash
# 从上游同步最新技能
./scripts/sync.sh

# 或者手动更新
/plugin marketplace update lingxi-skills
```

## 技能来源

本 Marketplace 的技能来源于 WPS 灵犀桌面 AI 助手的本地技能目录。技能格式兼容 Claude Code 的 Agent Skills 规范（`skills/<name>/SKILL.md`）。

## 许可

个人使用，请勿 redistribute 敏感配置信息。
