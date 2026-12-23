"""按任务选择依赖；配置任务不加载第三方模块。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {
    'config': (),
    'image': ('image',),
    'video': ('image', 'video'),
    'rembg': ('image', 'rembg'),
    'legacy': ('image', 'video', 'legacy'),
}
MODULES = {
    'packaging': 'packaging', 'Pillow': 'PIL', 'numpy': 'numpy',
    'requests': 'requests', 'opencv-python-headless': 'cv2',
    'imageio-ffmpeg': 'imageio_ffmpeg', 'moviepy': 'moviepy',
    'rembg': 'rembg', 'onnxruntime': 'onnxruntime',
}
DEFAULT_MODEL = 'isnet-general-use'


def requirements(profile):
    result = []
    for group in PROFILES[profile]:
        for line in (ROOT / 'requirements' / (group + '.txt')).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith('#'):
                result.append(line)
    return result
