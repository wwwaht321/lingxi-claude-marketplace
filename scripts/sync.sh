#!/bin/bash
# sync.sh v2 - 从本机 WPS 灵犀实装技能目录同步到 Claude Code Marketplace 结构
# 用法: ./scripts/sync.sh
# 源: serverdir/target_skills（= user_skills + official_skills + builtin_skill 的软链集合）
# 规则: 技能目录名统一取 frontmatter 的 name，保证 <name>/SKILL.md 与 name 一致
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MARKETPLACE_DIR="$(dirname "$SCRIPT_DIR")"
SRC="$HOME/Library/Application Support/WPS 灵犀/serverdir/target_skills"
RSYNC_EXCLUDES=(--exclude .git --exclude __pycache__ --exclude node_modules --exclude .DS_Store --exclude '*.pyc' --exclude '*.pyo' --exclude .github --exclude '*.map')

# 组 -> 描述
group_desc() {
    case "$1" in
        lingxi-office)      echo "Office 文档处理：Word/Excel/PPT/PDF/WPS 云文档/协作/在线文档/本地 Office 引擎/PDF 解析" ;;
        lingxi-content)     echo "内容创作与研究：论文写作/深度调研/视频制作/可视化设计/桌宠生成" ;;
        lingxi-devops)      echo "开发与自动化：浏览器/Web 构建/图像编辑/语音转写/现代 Web 指南/长任务规划/GitHub CLI" ;;
        lingxi-domain)      echo "领域专用：GIS 与遥感/交互地图/农业环保审计/政务合规/招投标/股票分析" ;;
        lingxi-hackintosh)  echo "黑苹果：OpenCore 全栈配置与 EFI 审计" ;;
        lingxi-meta)        echo "元技能：技能创建/自我改进/主动 Agent/提示词回流/记忆底座/知识库/图表与检索" ;;
        *)                  echo "" ;;
    esac
}

# 映射表：组:源目录名:仓库目录名
MAPPING="
lingxi-office:docx:docx
lingxi-office:xlsx:xlsx
lingxi-office:pptx:pptx
lingxi-office:pdf:pdf
lingxi-office:wps-docs:wps-docs
lingxi-office:wps-collab:wps-collab
lingxi-office:wps-cowrite:wps-cowrite
lingxi-office:genoffice:genoffice
lingxi-office:pdfvision:pdfvision
lingxi-content:deep-research:deep-research
lingxi-content:paper-writer:paper-writer
lingxi-content:video-maker:video-maker
lingxi-content:visualizer-design:visualizer-design
lingxi-content:lingxi-pet:lingxi-pet
lingxi-devops:browser:browser
lingxi-devops:web-builder:web-builder
lingxi-devops:image-canvas:image-canvas
lingxi-devops:speech-to-text:speech-to-text
lingxi-devops:modern-web-guidance:modern-web-guidance
lingxi-devops:plan-files:plan-files
lingxi-devops:github:github
lingxi-domain:qgis:qgis
lingxi-domain:gis-plot-editor-src:gis-plot-editor
lingxi-domain:piterm-qgis-ai:piterm-qgis-ai
lingxi-domain:interactive-map-builder:interactive-map-builder
lingxi-domain:stock-analysis:stock-analysis
lingxi-domain:biaoshu-bailian:biaoshu-bailian
lingxi-domain:bid-selfcheck-skill:bid-selfcheck
lingxi-domain:agri-audit-response:agri-audit-response
lingxi-domain:gov-ai-compliance:gov-ai-compliance
lingxi-hackintosh:opencore-skill-enhanced:opencore
lingxi-hackintosh:hackintosh-efi-audit-tool:hackintosh-efi-audit-tool
lingxi-meta:skill-creator:skill-creator
lingxi-meta:self-improvement:self-improvement
lingxi-meta:proactive-agent:proactive-agent
lingxi-meta:prompt-loop:prompt-loop
lingxi-meta:zwjh-skill:zwjh-skill
lingxi-meta:ima-skills:ima-skill
lingxi-meta:lingxi-api:lingxi-api
lingxi-meta:图表一键生成:图表一键生成
lingxi-meta:联网搜索助手:联网搜索助手
"

PLUGIN_GROUPS="lingxi-office lingxi-content lingxi-devops lingxi-domain lingxi-hackintosh lingxi-meta"

echo "=== Lingxi Skills Sync v2 ==="
echo "源目录: $SRC"
echo "目标:   $MARKETPLACE_DIR"
echo ""

# 1. 清空 plugins/ 下所有旧内容（含已下线的 cli-anything 组）
for d in "$MARKETPLACE_DIR"/plugins/*/; do
    [ -d "$d" ] || continue
    /bin/rm -rf "$d"
done
for g in $PLUGIN_GROUPS; do
    mkdir -p "$MARKETPLACE_DIR/plugins/$g/skills" "$MARKETPLACE_DIR/plugins/$g/.claude-plugin"
done

# 2. 复制技能
COUNT=0
MISS=0
while IFS=: read -r g s d; do
    [ -z "${g:-}" ] && continue
    src="$SRC/$s"
    dst="$MARKETPLACE_DIR/plugins/$g/skills/$d"
    if [ ! -d "$src" ]; then
        echo "  [MISS] $g/$s（源不存在）"
        MISS=$((MISS + 1))
        continue
    fi
    mkdir -p "$dst"
    rsync -a "${RSYNC_EXCLUDES[@]}" "$src/" "$dst/"
    COUNT=$((COUNT + 1))
done <<< "$MAPPING"

# 3. 统一 SKILL.md 行尾为 LF（部分源文件为 CRLF，会破坏 frontmatter 解析）
find "$MARKETPLACE_DIR/plugins" -name SKILL.md -print0 | xargs -0 perl -pi -e 's/\r\n/\n/g'

# 4. 脱敏（作者名、本机绝对路径、所在地名）
python3 "$SCRIPT_DIR/sanitize.py"

# 5. 校验 name 与目录一致
echo ""
echo "=== 校验 SKILL.md frontmatter ==="
BAD=0
for g in $PLUGIN_GROUPS; do
    for sk in "$MARKETPLACE_DIR/plugins/$g/skills"/*/; do
        [ -d "$sk" ] || continue
        name_dir="$(basename "$sk")"
        if [ ! -f "$sk/SKILL.md" ]; then
            echo "  [NO-SKILL.md] $g/$name_dir"; BAD=$((BAD + 1)); continue
        fi
        name_fm="$(awk 'NR==1&&/^---/{f=1;next} f&&/^---/{exit} f&&/^name:/{sub(/^name:[ \t]*/,"");gsub(/^["'"'"']|["'"'"']$/,"");print;exit}' "$sk/SKILL.md")"
        if [ "$name_fm" != "$name_dir" ]; then
            echo "  [NAME≠DIR] $g/$name_dir (frontmatter: $name_fm)"; BAD=$((BAD + 1))
        fi
    done
done
[ "$BAD" -eq 0 ] && echo "  全部一致"

# 4. 生成 plugin.json 与 marketplace.json
echo ""
echo "=== 生成清单 ==="
PLUGINS_JSON=""
for g in $PLUGIN_GROUPS; do
    desc="$(group_desc "$g")"
    cat > "$MARKETPLACE_DIR/plugins/$g/.claude-plugin/plugin.json" <<EOF
{
  "name": "$g",
  "description": "$desc",
  "version": "2.0.0",
  "author": {
    "name": "lingxi-user"
  }
}
EOF
    n=$(ls -d "$MARKETPLACE_DIR/plugins/$g/skills"/*/ 2>/dev/null | wc -l | tr -d ' ')
    case "$g" in
        lingxi-office|lingxi-content|lingxi-meta) cat_="productivity" ;;
        lingxi-devops) cat_="development" ;;
        *) cat_="domain" ;;
    esac
    [ -n "$PLUGINS_JSON" ] && PLUGINS_JSON+=","
    PLUGINS_JSON+=$'\n'"    {\"name\": \"$g\", \"source\": \"./plugins/$g\", \"description\": \"$desc\", \"version\": \"2.0.0\", \"category\": \"$cat_\"}"
    echo "  $g: $n 个技能"
done

cat > "$MARKETPLACE_DIR/.claude-plugin/marketplace.json" <<EOF
{
  "name": "lingxi-skills",
  "owner": {
    "name": "mgsnjtgzx",
    "email": "mgsnjtgzx@users.noreply.github.com"
  },
  "metadata": {
    "description": "WPS Lingxi agent skill collection: Office documents, content creation, dev automation, domain skills (GIS/agriculture/bidding), Hackintosh, and meta skills"
  },
  "plugins": [$PLUGINS_JSON
  ]
}
EOF

echo ""
echo "同步完成: $COUNT 个技能入库, $MISS 个源缺失, $BAD 个校验问题"
echo "总技能数: $(find "$MARKETPLACE_DIR/plugins" -maxdepth 4 -name SKILL.md | wc -l | tr -d ' ')"
