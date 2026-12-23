#!/usr/bin/env python3
"""只读预检：按任务检查版本、模块、FFmpeg；--host 检查宿主前提。"""
import argparse
from importlib import metadata
import json
import os
import subprocess
import sys
from pathlib import Path
from dependency_profiles import PROFILES, MODULES, DEFAULT_MODEL, requirements
from bootstrap import select_python



def import_failure_hint(module, stderr, platform=None):
    """只分类已知 Windows 加载错误；不回显原始栈或任意环境信息。"""
    platform = platform or sys.platform
    detail = stderr.decode('utf-8', errors='replace') if isinstance(stderr, bytes) else (stderr or '')
    if platform != 'win32' or module not in ('cv2', 'onnxruntime', 'rembg'):
        return None
    lowered = detail.lower()
    if not any(marker in lowered for marker in ('dll load failed', 'winerror 126',
               'winerror 193', 'vcruntime', 'msvcp', 'specified module could not be found')):
        return None
    return {
        'code': 'windows_native_dependency',
        'hint': 'Windows 原生模块加载失败。请检查 Python 与依赖架构一致，安装或修复匹配架构的 Microsoft Visual C++ 2015–2022 运行库后重试。'
                + (' Windows N/KN 或 Server 还需检查 Media Feature Pack / Media Foundation。' if module == 'cv2' else ''),
        'help_url': 'https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist',
    }

def probe_requirement(spec):
    try:
        from packaging.requirements import Requirement
        req = Requirement(spec)
        installed = metadata.version(req.name)
        if not req.specifier.contains(installed):
            raise RuntimeError('版本 %s 不符合 %s' % (installed, req.specifier))
        module = MODULES[req.name]
        loaded = subprocess.run([sys.executable, '-c',
            'import importlib,sys; importlib.import_module(sys.argv[1])', module],
            capture_output=True, timeout=60)
        if loaded.returncode:
            diagnostic = import_failure_hint(module, loaded.stderr)
            if diagnostic:
                return {'requirement': spec, 'ok': False, 'version': installed, **diagnostic,
                        'error': diagnostic['hint']}
            raise RuntimeError('模块 %s 无法导入（退出码 %s），请检查依赖冲突' % (module, loaded.returncode))
        return {'requirement': spec, 'ok': True, 'version': installed}
    except Exception as exc:
        return {'requirement': spec, 'ok': False, 'error': str(exc)}


def check(profile='config', host=False, model=DEFAULT_MODEL, load_model=False, phase='prepare'):
    if phase not in ('prepare', 'apply'):
        raise ValueError('phase 只能是 prepare 或 apply')
    checks = [{'name': 'python', 'ok': sys.version_info >= ((3, 9) if profile == 'config' else (3, 11)),
               'version': sys.version.split()[0]}]
    required = requirements(profile)
    metadata_unavailable = False
    for spec in required:
        if metadata_unavailable:
            checks.append({
                'requirement': spec, 'ok': False, 'blockedBy': 'packaging',
                'error': '未检查：packaging 不可用，无法安全解析其余依赖版本',
            })
            continue
        result = probe_requirement(spec)
        checks.append(result)
        if spec.startswith('packaging') and not result['ok']:
            metadata_unavailable = True
    if profile in ('video', 'legacy'):
        try:
            from ffmpeg_runtime import resolve_ffmpeg
            executable = resolve_ffmpeg()
            checks.append({'name': 'ffmpeg', 'ok': True, 'path': executable})
        except Exception as exc:
            checks.append({'name': 'ffmpeg', 'ok': False, 'error': str(exc)})
    install_required = profile != 'config' and not all(c['ok'] for c in checks)
    if profile == 'rembg':
        # 与 rembg 官方默认位置一致；这里只查缓存，不触发网络下载。
        cache = Path(os.environ.get('U2NET_HOME', str(Path.home() / '.u2net')))
        path = cache / (model + '.onnx')
        cached = path.is_file() and path.stat().st_size > 0
        checks.append({
            'name': 'model-cache',
            'ok': cached or not load_model,
            'cached': cached,
            'required': load_model,
            'model': model,
            'path': str(path),
            **({} if cached else {'note': '模型文件将在首次使用时由 rembg 自动下载并缓存'}),
        })
        if load_model and cached and all(c['ok'] for c in checks):
            try:
                subprocess.run([sys.executable, '-c',
                    'import onnxruntime as ort; import sys; ort.InferenceSession(sys.argv[1], providers=["CPUExecutionProvider"])', str(path)],
                    check=True, capture_output=True, timeout=60)
                checks.append({'name': 'model-load', 'ok': True})
            except (OSError, subprocess.SubprocessError):
                checks.append({'name': 'model-load', 'ok': False, 'error': '模型加载失败或超时；重新准备模型'})
    next_action = None
    if host:
        if profile in ('video', 'legacy'):
            for name in ('SESSION_ID', 'TMP_LX_UUID'):
                checks.append({'name': name, 'ok': bool(os.environ.get(name, '').strip())})
        try:
            from apply_user_changes import default_runtime_dir, read_runtime_endpoint
            read_runtime_endpoint(default_runtime_dir())
            checks.append({'name': 'desktop-pet-runtime', 'ok': True, 'required': phase == 'apply'})
        except Exception:
            checks.append({
                'name': 'desktop-pet-runtime',
                'ok': False,
                'required': phase == 'apply',
                'severity': 'error' if phase == 'apply' else 'info',
                'error': (
                    '桌宠重载接口未就绪；请先在灵犀设置页启动桌宠'
                    if phase == 'apply'
                    else '当前未检测到桌宠进程；不影响素材生成，热生效前将再次检查'
                ),
            })
            if phase == 'prepare':
                next_action = {
                    'kind': 'start_desktop_pet_before_finalize',
                    'hint': '素材生成可继续；请在视频等待期间打开灵犀设置页并启动桌宠，避免交付时热重载被阻断。',
                }
    diagnosis = None
    if metadata_unavailable:
        diagnosis = {
            'code': 'dependency_metadata_unavailable', 'rootCause': 'packaging',
            'hint': '先在选中的技能环境安装 packaging，再重新运行预检；其余依赖尚未逐项检查。',
        }
    return {'ok': all(c['ok'] or not c.get('required', True) for c in checks),
            'profile': profile, 'phase': phase, 'checks': checks,
            'python': sys.executable, 'install_required': install_required,
            'install': [sys.executable, 'scripts/bootstrap.py', '--profile', profile],
            **({'nextAction': next_action} if next_action else {}),
            **({'diagnosis': diagnosis} if diagnosis else {})}


def main():
    sys.dont_write_bytecode = True
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    os.environ['PYTHONUTF8'] = '1'
    os.environ['PYTHONIOENCODING'] = 'utf-8'
    if sys.platform == 'win32' and hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--profile', choices=PROFILES, default='config')
    ap.add_argument('--host', action='store_true')
    ap.add_argument('--phase', choices=('prepare', 'apply'), default='prepare',
                    help='prepare 不要求桌宠运行；apply 将重载接口作为硬门禁')
    ap.add_argument('--model', choices=('isnet-general-use', 'u2net', 'isnet-anime'), default=DEFAULT_MODEL)
    ap.add_argument('--load-model', action='store_true', help='验证缓存模型可加载，不下载')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--current-python', action='store_true',
                    help='仅检查当前解释器；供 bootstrap 验证指定环境或排错使用')
    args = ap.parse_args()
    try:
        if args.profile != 'config' and not args.current_python:
            python = select_python()
            if os.path.normcase(os.path.abspath(python)) != os.path.normcase(os.path.abspath(sys.executable)):
                return subprocess.call([python, str(Path(__file__).resolve()),
                                        *sys.argv[1:], '--current-python'])
        report = check(args.profile, args.host, args.model, args.load_model, args.phase)
    except (OSError, RuntimeError) as exc:
        report = {'ok': False, 'profile': args.profile, 'phase': args.phase,
                  'python': None, 'install_required': False,
                  'code': 'skill_environment_unavailable',
                  'checks': [{'name': 'skill-environment', 'ok': False, 'error': str(exc)}]}
        # 只把显式目录尚未准备列为安装需求；执行/权限错误须先排查。
        report['install_required'] = isinstance(exc, RuntimeError)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for c in report['checks']:
            print('[%s] %s %s' % ('ok' if c['ok'] else '缺失', c.get('name', c.get('requirement')), c.get('error', '')))
        if report['install_required']:
            print('依赖准备：python scripts/bootstrap.py --profile ' + args.profile)
        if not report['ok']:
            print('宿主/登录问题请在灵犀处理；安装依赖不能替代宿主能力检查。')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
