#!/usr/bin/env python3
"""按需准备独立环境；--run 后的脚本始终使用返回的同一解释器。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import venv
from dependency_profiles import PROFILES, ROOT, DEFAULT_MODEL, requirements


def environment_python(root):
    return root / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')



def default_environment_dir():
    tag = '%s-%s-py%s.%s' % (sys.platform, platform.machine(), *sys.version_info[:2])
    if sys.platform == 'win32':
        cache = Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData' / 'Local')))
        return cache / 'lingxi-pet' / 'envs' / tag
    return Path.home() / '.cache' / 'lingxi-pet' / 'envs' / tag


def select_python():
    """只读选择已有技能环境；显式目录未准备时不退回宿主环境。"""
    explicit = os.environ.get('LINGXI_PET_ENV_DIR')
    root = Path(explicit).expanduser().absolute() if explicit else default_environment_dir()
    prepared = environment_python(root)
    if prepared.is_file():
        return str(prepared)
    if explicit:
        raise RuntimeError('指定的技能环境尚未准备，请按当前场景运行 bootstrap.py --profile <profile>')
    return sys.executable


def failure_report(exc):
    """返回不泄露环境变量/URL的结构化故障提示。"""
    permission_like = isinstance(exc, PermissionError) or 'permission' in str(exc).lower()
    if permission_like:
        return {
            'ok': False,
            'error': '无法写入技能环境目录；疑似权限或沙箱拦截，请授权该目录后重跑',
            'detail': type(exc).__name__,
            'code': 'environment_permission_denied',
        }
    return {
        'ok': False,
        'error': '环境准备失败，请检查网络、证书或环境目录后重试',
        'detail': type(exc).__name__,
    }

def main():
    # 复用环境不生成字节码缓存，子脚本也遵循同一约定。
    sys.dont_write_bytecode = True
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    os.environ['PYTHONUTF8'] = '1'
    os.environ['PYTHONIOENCODING'] = 'utf-8'
    if sys.platform == 'win32':
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, 'reconfigure'):
                stream.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--profile', choices=PROFILES, default='config')
    ap.add_argument('--env-dir', type=Path, help='宿主指定的技能专用环境目录')
    ap.add_argument('--model', choices=('isnet-general-use', 'u2net', 'isnet-anime'), default=DEFAULT_MODEL)
    ap.add_argument('--prepare-model', action='store_true', help='rembg 回退时下载并验证模型')
    ap.add_argument('--system-trust', action='store_true', help='按需安装系统证书支持 truststore')
    ap.add_argument('--lock-file', type=Path, help='使用经目标平台测试的精确版本文件')
    ap.add_argument('--export-wheelhouse', type=Path, help='导出当前环境的锁文件、wheel 与 SHA-256 清单')
    ap.add_argument('--run', nargs=argparse.REMAINDER, help='在准备好的环境执行脚本及参数')
    args = ap.parse_args()
    if args.profile == 'config' and (args.lock_file or args.export_wheelhouse):
        ap.error('锁文件与离线包仅用于素材环境')
    if args.prepare_model and args.profile != 'rembg':
        ap.error('--prepare-model 仅适用于 --profile rembg')
    if sys.version_info < (3, 9):
        ap.error('配置任务需要 Python 3.9+')
    if args.profile != 'config' and sys.version_info < (3, 11):
        ap.error('素材环境需要 Python 3.11+，请使用宿主提供的解释器重新运行')
    try:
        python = Path(sys.executable)
        if args.profile != 'config' or args.system_trust:
            root = (args.env_dir or Path(os.environ.get('LINGXI_PET_ENV_DIR',
                    str(default_environment_dir())))).expanduser().resolve()
            python = environment_python(root)
            changed = False
            if not python.exists():
                venv.EnvBuilder(with_pip=True).create(root)
                changed = True
            isolated = subprocess.run([str(python), '-c',
                'import sys; sys.exit(0 if sys.prefix != sys.base_prefix else 1)'])
            if isolated.returncode:
                raise ValueError('目标目录不是独立虚拟环境')
            # 固定检查本次选中的解释器，不能再次切到另一个默认环境。
            verify = [str(python), str(ROOT / 'scripts/check_deps.py'), '--profile', args.profile,
                      '--model', args.model, '--json', '--current-python']
            if args.prepare_model:
                verify.append('--load-model')
            result = subprocess.run(verify, capture_output=True, text=True, encoding='utf-8', errors='replace')
            report = json.loads(result.stdout)
            # 安装只作用于专用环境；模型或宿主错误不能触发重复 pip 安装。
            specs = requirements(args.profile)
            if specs and (report['install_required'] or args.lock_file):
                selected = ['-r', str(args.lock_file.resolve())] if args.lock_file else specs
                subprocess.run([str(python), '-m', 'pip', 'install', '--only-binary=:all:', *selected],
                               check=True)
                changed = True
            if args.system_trust:
                subprocess.run([str(python), '-m', 'pip', 'install', 'truststore>=0.10,<1'], check=True)
                changed = True
            if args.prepare_model and not report['ok']:
                # rembg/pooch 使用其模型校验与缓存；只在明确进入回退路径时联网。
                subprocess.run([str(python), '-c',
                    'from rembg import new_session; import sys; new_session(sys.argv[1])', args.model],
                    check=True, timeout=600)
                changed = True
            if changed:
                result = subprocess.run(verify, capture_output=True, text=True, encoding='utf-8', errors='replace')
                report = json.loads(result.stdout)
            if result.returncode:
                print(result.stdout or result.stderr, file=sys.stderr)
                return 1
            # 只有环境实际准备/修改后才写诊断记录；健康环境的复用保持只读。
            if changed or args.export_wheelhouse:
                freeze = subprocess.run([str(python), '-m', 'pip', 'freeze'], capture_output=True,
                                        text=True, encoding='utf-8', errors='replace', check=True)
            if changed:
                (root / 'installed.txt').write_text(freeze.stdout, encoding='utf-8')
                (root / 'last-check.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            if args.export_wheelhouse:
                destination = args.export_wheelhouse.expanduser().resolve()
                destination.mkdir(parents=True, exist_ok=True)
                lock = destination / 'requirements.lock.txt'
                lock.write_text(freeze.stdout, encoding='utf-8')
                subprocess.run([str(python), '-m', 'pip', 'download', '--only-binary=:all:',
                                '-r', str(lock), '--dest', str(destination)], check=True)
                hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
                          for f in destination.glob('*.whl')}
                (destination / 'manifest.json').write_text(json.dumps({
                    'platform': sys.platform, 'architecture': platform.machine(),
                    'python': sys.version.split()[0], 'profile': args.profile,
                    'sha256': hashes}, indent=2), encoding='utf-8')
        if args.run:
            command = args.run
            if command[0] == '--':
                command = command[1:]
            if not command:
                ap.error('--run 需要脚本路径')
            return subprocess.call([str(python), *command])
        print(json.dumps({'ok': True, 'profile': args.profile, 'python': str(python)}, ensure_ascii=False))
        return 0
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        # 不打印会话身份、环境变量或下载 URL；安装日志由 pip 自己输出。
        print(json.dumps(failure_report(exc), ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
