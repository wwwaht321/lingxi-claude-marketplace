# Lingxi Skills Marketplace

This is a Claude Code Plugin Marketplace that distributes WPS Lingxi agent skills.

## Key files
- `.claude-plugin/marketplace.json` - Marketplace manifest
- `plugins/` - Plugin groups, each with `.claude-plugin/plugin.json` and `skills/<name>/SKILL.md`
- `scripts/sync.sh` - Sync skills from local Lingxi skill directory to this marketplace structure

## Plugin groups
- **lingxi-office** (7 skills): docx, xlsx, pptx, pdf, wps_docs, wps365, seal-stamp
- **lingxi-content** (6 skills): paper-writer, deep_research, ian-handdrawn-ppt, khazix-writer, hv-analysis, cangjie-skill
- **lingxi-devops** (8 skills): docker-lan, browser, desktop-control, web_builder, workflow-automation-engine, mano-cua, peekaboo, vision
- **lingxi-domain** (5 skills): agri-census-stats, agri-environment, bidding-audit, stock_analysis, camera-lan
- **lingxi-meta** (6 skills): skill_creator, agent-self-evolution, ima-skill, neat-freak, cli-hub-meta-skill, official-document-formatter
- **cli-anything** (52 skills): CLI harnesses for 50+ desktop apps and tools

## Sync from source
```bash
./scripts/sync.sh
```
