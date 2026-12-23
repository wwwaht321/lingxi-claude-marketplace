#!/usr/bin/env python3
"""统一 FFmpeg 解析与执行；只使用现有/环境内组件，不修改全局环境。"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


def resolve_ffmpeg():
    candidates = [os.environ.get('LINGXI_PET_FFMPEG'), os.environ.get('LINGXI_FFMPEG'), os.environ.get('FFMPEG_BINARY'),
                  os.environ.get('IMAGEIO_FFMPEG_EXE'), shutil.which('ffmpeg')]
    try:
        import imageio_ffmpeg
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError):
        pass
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            result = subprocess.run([candidate, '-version'], capture_output=True, timeout=10)
            if result.returncode == 0:
                return str(Path(candidate).resolve())
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise RuntimeError('未找到可执行 FFmpeg，请运行 bootstrap.py --profile video')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--print-path', action='store_true')
    args, command = ap.parse_known_args()
    try:
        executable = resolve_ffmpeg()
        if args.print_path:
            print(executable)
            return 0
        if command and command[0] == '--':
            command = command[1:]
        return subprocess.call([executable, *command])
    except (RuntimeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
