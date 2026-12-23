#!/usr/bin/env python3
"""sync.sh 后处理：脱敏。

规则分两层：
1. 文件级正则修正（随仓库分发）：把脚本里硬编码的本机绝对路径改为
   环境变量 + Path.home() / __file__ 相对定位，不依赖任何具体用户名。
2. 个性化替换规则（不入库）：从 scripts/sanitize.rules.local 读取，
   每行 "原文=>替换"，用于把本机家目录、工作盘路径、作者名、所在地名
   改成通用写法。该文件已列入 .gitignore，只在本地存在。

保留项：/Volumes/EFI（黑苹果通用挂载点，技能正常使用依赖）、/Users/me、
/Users/Shared 等通用路径。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS = os.path.join(ROOT, "plugins")
RULES_FILE = os.path.join(ROOT, "scripts", "sanitize.rules.local")
EXTS = {".md", ".py", ".sh", ".json", ".ts", ".js", ".mjs", ".yaml", ".yml", ".txt", ".toml", ".csv"}

# 文件级正则修正：相对 plugins 的路径 -> [(模式, 替换)]
FIXUPS = {
    "lingxi-domain/skills/qgis/scripts/s2_bridge.py": [
        (
            re.compile(r'VENV_PYTHON = "[^"\n]*"'),
            'VENV_PYTHON = os.environ.get(\n'
            '    "S2_VENV_PYTHON",\n'
            '    str(Path.home() / "lingxi-claw/tools/cn-remote-sensing-map/.venv/bin/python"))',
        ),
        (
            re.compile(r'S2_SCRIPT = \("[^"]*"\s*\n\s*"[^"]*"\)'),
            'S2_SCRIPT = os.environ.get(\n'
            '    "S2_SCRIPT",\n'
            '    str(Path.home() / "Library/Application Support/WPS 灵犀/serverdir/user_skills/s2-timeseries/scripts/s2_timeseries.py"))',
        ),
        (
            re.compile(r'PIPELINE_SCRIPT = \("[^"]*"\s*\n\s*"[^"]*"\)'),
            'PIPELINE_SCRIPT = str(Path(__file__).resolve().parent / "gis_pipeline.py")',
        ),
    ],
    "lingxi-domain/skills/qgis/scripts/gis_pipeline.py": [
        (
            re.compile(r'\n\s*Path\("/(?:Users|Volumes)/[^"]*"\),'),
            "",
        )
    ],
}


def load_rules():
    rules = []
    if os.path.isfile(RULES_FILE):
        with open(RULES_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line or line.startswith("#") or "=>" not in line:
                    continue
                old, new = line.split("=>", 1)
                if old:
                    rules.append((old, new))
    # 长的先替换，避免前缀规则抢先匹配
    rules.sort(key=lambda r: len(r[0]), reverse=True)
    return rules


def process(path, rules):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (UnicodeDecodeError, OSError):
        return False
    orig = text
    rel = os.path.relpath(path, PLUGINS)
    for pattern, repl in FIXUPS.get(rel, []):
        text = pattern.sub(repl, text)
    for old, new in rules:
        text = text.replace(old, new)
    if text != orig:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return True
    return False


def main():
    rules = load_rules()
    changed = []
    for dirpath, dirnames, filenames in os.walk(PLUGINS):
        dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", "__pycache__"}]
        for fn in filenames:
            if os.path.splitext(fn)[1] in EXTS:
                p = os.path.join(dirpath, fn)
                if process(p, rules):
                    changed.append(os.path.relpath(p, ROOT))
    print("=== 脱敏 ===")
    if not rules:
        print("  提示：未找到 scripts/sanitize.rules.local，仅执行文件级修正")
    for c in changed:
        print(f"  改写 {c}")
    print(f"  共处理 {len(changed)} 个文件（{len(rules)} 条本地规则）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
