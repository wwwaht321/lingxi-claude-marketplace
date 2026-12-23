#!/usr/bin/env python3
"""Win/Mac 视频入口：优先使用已准备的技能环境，保持单 JSON 输出。"""
import json
import os
from pathlib import Path
import subprocess
import sys
from bootstrap import select_python


def main():
    env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
    if sys.platform == 'win32' and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        return subprocess.call([select_python(), str(Path(__file__).with_name('video_cli.py')),
                                *sys.argv[1:]], env=env)
    except (OSError, RuntimeError) as exc:
        print(json.dumps({'error': str(exc), 'code': 'video_environment_unavailable'}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
