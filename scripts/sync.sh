#!/bin/bash
# sync.sh - 从 WPS 灵犀技能目录同步到 Claude Marketplace 结构
# 用法: ./scripts/sync.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MARKETPLACE_DIR="$(dirname "$SCRIPT_DIR")"
SRC_SKILL_DIR="$HOME/Library/Application Support/WPS 灵犀/serverdir/skills"

# 插件组 -> 技能映射（需要与 marketplace.json 保持同步）
declare -A PLUGIN_SKILLS

# lingxi-office
for s in docx xlsx pptx pdf wps_docs wps365 seal-stamp; do
    PLUGIN_SKILLS[lingxi-office]+="$s "
done

# lingxi-content
for s in paper-writer deep_research ian-handdrawn-ppt khazix-writer hv-analysis cangjie-skill; do
    PLUGIN_SKILLS[lingxi-content]+="$s "
done

# lingxi-devops
for s in docker-lan browser desktop-control web_builder workflow-automation-engine mano-cua peekaboo vision; do
    PLUGIN_SKILLS[lingxi-devops]+="$s "
done

# lingxi-domain
for s in agri-census-stats agri-environment bidding-audit stock_analysis camera-lan; do
    PLUGIN_SKILLS[lingxi-domain]+="$s "
done

# lingxi-meta
for s in skill_creator agent-self-evolution ima-skill neat-freak cli-hub-meta-skill official-document-formatter; do
    PLUGIN_SKILLS[lingxi-meta]+="$s "
done

# cli-anything (动态收集所有 cli-anything-* 技能)
for s in "$SRC_SKILL_DIR"/cli-anything-*; do
    [ -d "$s" ] && PLUGIN_SKILLS[cli-anything]+="$(basename "$s") "
done

echo "=== Lingxi Skills Sync ==="
echo "源目录: $SRC_SKILL_DIR"
echo "目标: $MARKETPLACE_DIR"
echo ""

UPDATED=0
ADDED=0
SKIPPED=0

for plugin_name in "${!PLUGIN_SKILLS[@]}"; do
    skills_dir="$MARKETPLACE_DIR/plugins/$plugin_name/skills"
    mkdir -p "$skills_dir"

    for skill_name in ${PLUGIN_SKILLS[$plugin_name]}; do
        src="$SRC_SKILL_DIR/$skill_name"
        dst="$skills_dir/$skill_name"

        if [ ! -d "$src" ]; then
            echo "  [SKIP] $skill_name (源不存在)"
            SKIPPED=$((SKIPPED + 1))
            continue
        fi

        # 处理 official-document-formatter 的特殊结构
        if [ "$skill_name" = "official-document-formatter" ] && [ -d "$src/official-doc-formatter" ]; then
            # 需要提升子目录
            if [ -d "$dst/official-doc-formatter" ]; then
                # 已经是旧结构，重新同步
                rm -rf "$dst"
                cp -R "$src" "$dst"
                # 提升子目录内容
                cd "$dst"
                mv official-doc-formatter/SKILL.md official-doc-formatter/LESSON_LEARNED.md . 2>/dev/null || true
                if [ -d official-doc-formatter/scripts ]; then
                    cp -R official-doc-formatter/scripts/* scripts/ 2>/dev/null || mkdir -p scripts && cp -R official-doc-formatter/scripts/* scripts/
                fi
                rm -rf official-doc-formatter
                cd - > /dev/null
            else
                rm -rf "$dst"
                cp -R "$src" "$dst"
            fi
        elif [ -d "$dst" ]; then
            # 更新已有技能
            rm -rf "$dst"
            cp -R "$src" "$dst"
            UPDATED=$((UPDATED + 1))
        else
            # 新增技能
            cp -R "$src" "$dst"
            ADDED=$((ADDED + 1))
        fi
    done
done

echo ""
echo "同步完成: +${ADDED} 新增, ~${UPDATED} 更新, -${SKIPPED} 跳过"

# 统计总技能数
TOTAL=0
for plugin_name in "${!PLUGIN_SKILLS[@]}"; do
    count=$(find "$MARKETPLACE_DIR/plugins/$plugin_name/skills" -name "SKILL.md" -maxdepth 2 | wc -l | tr -d ' ')
    TOTAL=$((TOTAL + count))
done
echo "总技能数: $TOTAL"
