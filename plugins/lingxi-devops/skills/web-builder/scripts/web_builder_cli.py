#!/usr/bin/env python3
"""
Web Builder CLI — 封装 Web 项目常用操作。

用法：
    web_builder_cli.py install  <project_dir>
    web_builder_cli.py build    <project_dir>
    web_builder_cli.py start    <project_dir> [--port PORT]
    web_builder_cli.py git-path
    web_builder_cli.py create-app <project_dir> --name <name>
    web_builder_cli.py open --url <url> --app-id <id>
    web_builder_cli.py create-version <project_dir> --app-id <id> --message <summary>
    web_builder_cli.py list-versions --app-id <id> [--limit 20] [--cursor <cursor>]
    web_builder_cli.py get-local-version <project_dir> [--version-no <N>]
    web_builder_cli.py get-publish --app-id <id>
    web_builder_cli.py publish --app-id <id> --version-id <id>
    web_builder_cli.py unpublish --app-id <id>
    web_builder_cli.py staticize <project_dir> [--out <dist_dir>] [--zip <output.zip>]
    web_builder_cli.py package  <project_dir> -o <output.zip> [--include-node-modules]
    web_builder_cli.py preview serve <project_dir> [--root <preview_dir>]
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.server
import json
import os
import platform
import random
import re
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from pathlib import PurePosixPath


APP_HOSTING_API_ORIGIN = "https://lingxi.wps.cn"
APP_HOSTING_API_PATH = "/api/public/v1/aiapps"
APP_TYPE_WEB = 1
MAX_API_RESPONSE_BYTES = 1024 * 1024
MACOS_SYSTEM_CA_FILE = Path("/etc/ssl/cert.pem")
PORTABLE_GIT_VERSION = "2.56.0"
PORTABLE_GIT_INSTALL_ROOT = (
    Path.home()
    / "Library"
    / "Application Support"
    / "WPS 灵犀"
    / "serverdir"
    / "tools"
    / "git"
)
PORTABLE_GIT_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
PORTABLE_GIT_MAX_EXTRACTED_BYTES = 128 * 1024 * 1024
PORTABLE_GIT_RELEASES = {
    "arm64": {
        "archive_root": "darwin-arm64",
        "sha256": "e2ef6d1585c4fad360de90541ae7bc5f631f088139e534d239efc343ee8e680e",
        "url": (
            "https://solution.ks3-cn-beijing.ksyuncs.com/tools/git/v2.56.0/"
            "git-v2.56.0-darwin-arm64.zip"
        ),
    },
    "amd64": {
        "archive_root": "darwin-amd64",
        "sha256": "6a549aee7f953014b4d87071561c0b1aa1114af2198897d0ddd534694cf88949",
        "url": (
            "https://solution.ks3-cn-beijing.ksyuncs.com/tools/git/v2.56.0/"
            "git-v2.56.0-darwin-amd64.zip"
        ),
    },
}


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_env() -> dict:
    env = dict(os.environ)
    env["NODE_OPTIONS"] = ""
    return env


def _portable_git_release() -> dict[str, str]:
    machine = platform.machine().lower()
    arch = {
        "aarch64": "arm64",
        "arm64": "arm64",
        "amd64": "amd64",
        "x86_64": "amd64",
    }.get(machine)
    release = PORTABLE_GIT_RELEASES.get(arch or "")
    if release is None:
        raise RuntimeError(f"Lingxi Portable Git 暂不支持当前 macOS 架构: {machine or 'unknown'}")
    return release


def _portable_git_path(release: dict[str, str]) -> Path:
    return (
        PORTABLE_GIT_INSTALL_ROOT
        / f"v{PORTABLE_GIT_VERSION}"
        / release["archive_root"]
        / "bin"
        / "git"
    )


def _apple_git_stub_is_usable(candidate: str) -> bool:
    if sys.platform != "darwin" or Path(candidate) != Path("/usr/bin/git"):
        return True
    try:
        probe = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


def _git_is_usable(candidate: str | Path) -> bool:
    candidate_text = str(candidate)
    if not Path(candidate_text).is_file() or not _apple_git_stub_is_usable(candidate_text):
        return False
    try:
        probe = subprocess.run(
            [candidate_text, "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and probe.stdout.lower().startswith("git version ")


def _download_portable_git(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "WPS-Lingxi-Web-Builder/1"})
    try:
        with urllib.request.urlopen(
            request, timeout=120, context=_hosting_ssl_context()
        ) as response, destination.open("wb") as output:
            downloaded = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > PORTABLE_GIT_MAX_DOWNLOAD_BYTES:
                    raise RuntimeError("Lingxi Portable Git 下载文件超过大小限制")
                output.write(chunk)
    except RuntimeError:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"Lingxi Portable Git 下载失败: {exc}") from exc
    if destination.stat().st_size == 0:
        raise RuntimeError("Lingxi Portable Git 下载失败: 文件为空")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_extract_portable_git(archive: Path, destination: Path, archive_root: str) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    destination_root = destination.resolve()
    extracted_bytes = 0
    try:
        with zipfile.ZipFile(archive) as bundle:
            for info in bundle.infolist():
                member = PurePosixPath(info.filename)
                if (
                    member.is_absolute()
                    or not member.parts
                    or member.parts[0] != archive_root
                    or any(part in ("", ".", "..") for part in member.parts)
                ):
                    raise RuntimeError(f"Lingxi Portable Git 压缩包包含非法路径: {info.filename}")
                extracted_bytes += info.file_size
                if extracted_bytes > PORTABLE_GIT_MAX_EXTRACTED_BYTES:
                    raise RuntimeError("Lingxi Portable Git 解压内容超过大小限制")

                target = destination.joinpath(*member.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    target.parent.resolve().relative_to(destination_root)
                except ValueError as exc:
                    raise RuntimeError(
                        f"Lingxi Portable Git 压缩包路径越界: {info.filename}"
                    ) from exc

                mode = (info.external_attr >> 16) & 0xFFFF
                if info.is_dir():
                    target.mkdir(exist_ok=True)
                    continue
                if stat.S_ISLNK(mode):
                    link_target = bundle.read(info).decode("utf-8")
                    if not link_target or Path(link_target).is_absolute():
                        raise RuntimeError(
                            f"Lingxi Portable Git 压缩包包含非法链接: {info.filename}"
                        )
                    try:
                        (target.parent / link_target).resolve().relative_to(destination_root)
                    except ValueError as exc:
                        raise RuntimeError(
                            f"Lingxi Portable Git 压缩包链接越界: {info.filename}"
                        ) from exc
                    target.symlink_to(link_target)
                    continue
                if mode and not stat.S_ISREG(mode):
                    raise RuntimeError(
                        f"Lingxi Portable Git 压缩包包含不支持的文件类型: {info.filename}"
                    )
                with bundle.open(info) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
                permissions = stat.S_IMODE(mode) if mode else 0o644
                target.chmod(permissions)
    except (zipfile.BadZipFile, UnicodeDecodeError, OSError) as exc:
        raise RuntimeError(f"Lingxi Portable Git 解压失败: {exc}") from exc
    return destination / archive_root


def _install_portable_git(release: dict[str, str]) -> Path:
    final_git = _portable_git_path(release)
    if _git_is_usable(final_git):
        return final_git

    # Check that the persistent user-level location is writable before downloading.
    final_dir = final_git.parent.parent
    final_parent = final_dir.parent
    final_parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="lingxi-portable-git-") as temp_dir:
        temp_path = Path(temp_dir)
        archive = temp_path / "git.zip"
        print(
            f"当前 macOS 未检测到可用 Git，正在下载 Lingxi Portable Git v{PORTABLE_GIT_VERSION} ...",
            file=sys.stderr,
        )
        _download_portable_git(release["url"], archive)
        actual_sha256 = _file_sha256(archive)
        if actual_sha256 != release["sha256"]:
            raise RuntimeError("Lingxi Portable Git SHA-256 校验失败，已拒绝安装")
        extracted = _safe_extract_portable_git(
            archive, temp_path / "extracted", release["archive_root"]
        )
        extracted_git = extracted / "bin" / "git"
        if not _git_is_usable(extracted_git):
            raise RuntimeError("Lingxi Portable Git 安装前验证失败")

        staging = final_parent / f".{final_dir.name}.{uuid.uuid4().hex}.tmp"
        try:
            shutil.copytree(extracted, staging, symlinks=True)
            if not _git_is_usable(staging / "bin" / "git"):
                raise RuntimeError("Lingxi Portable Git 安装后验证失败")
            try:
                os.replace(staging, final_dir)
            except OSError:
                if not _git_is_usable(final_git):
                    raise
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    print(f"Lingxi Portable Git 已安装: {final_git}", file=sys.stderr)
    return final_git


def _resolve_git() -> str:
    configured = os.environ.get("WEB_BUILDER_GIT_PATH", "").strip()
    if configured:
        candidate = Path(configured).expanduser().resolve()
        if not _git_is_usable(candidate):
            raise RuntimeError(f"WEB_BUILDER_GIT_PATH 不是可用的 Git: {candidate}")
        return str(candidate)

    candidate = shutil.which("git")
    if candidate and _git_is_usable(candidate):
        return str(Path(candidate).resolve())
    if sys.platform != "darwin":
        raise RuntimeError("未找到可执行命令: git")

    release = _portable_git_release()
    try:
        return str(_install_portable_git(release))
    except PermissionError as exc:
        raise RuntimeError(
            "当前 macOS 未检测到可用 Git；不安装 Git 将无法支持历史回溯和版本管理。"
            f"Lingxi Portable Git 需要写入当前用户目录 {PORTABLE_GIT_INSTALL_ROOT}；"
            "请先向用户说明用途并获得授权，再以提升权限重新执行当前命令。"
            "该操作不需要管理员或 root 权限"
        ) from exc


def _command_name(name: str) -> str:
    """Resolve Windows command shims without invoking a shell."""
    if name == "git":
        return _resolve_git()
    candidates = [name]
    if os.name == "nt":
        candidates = [f"{name}.cmd", f"{name}.exe", name]
    for candidate in candidates:
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise RuntimeError(f"未找到可执行命令: {name}")


def cmd_git_path(_args: argparse.Namespace) -> None:
    print(json.dumps({"git_path": _resolve_git()}, ensure_ascii=False))


def _resolve_project_dir(project_dir: str, *, require_package_json: bool = False) -> Path:
    project_path = Path(project_dir).expanduser().resolve()
    hint = "请直接使用 create-app 返回的 project_path；若当前目录就是项目目录，请传 ."
    if not project_path.is_dir():
        raise RuntimeError(f"项目目录不存在: {project_path}。{hint}")
    if require_package_json and not (project_path / "package.json").is_file():
        raise RuntimeError(f"项目目录缺少 package.json: {project_path}。{hint}")
    _assert_npm_project(project_path)
    return project_path


def _init_project(project_dir: str) -> tuple[Path, str]:
    project_path = Path(project_dir).expanduser().resolve()
    if project_path.exists() and not project_path.is_dir():
        raise RuntimeError(f"项目路径不是目录: {project_path}")
    if not project_path.parent.is_dir():
        raise RuntimeError(f"项目父目录不存在: {project_path.parent}")
    try:
        project_path.mkdir(exist_ok=True)
    except OSError as exc:
        raise RuntimeError(f"无法创建项目目录: {project_path}") from exc
    _assert_npm_project(project_path)
    git_path = _command_name("git")
    try:
        result = subprocess.run(
            [git_path, "init", "."],
            cwd=str(project_path),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise RuntimeError("无法初始化项目 Git 仓库") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(f"无法初始化项目 Git 仓库: {detail}")
    return project_path, git_path


def _run_tool(args: list[str], cwd: Path, env: dict) -> int:
    """Run a tool directly; shell=True breaks Windows/sandbox execution."""
    try:
        result = subprocess.run(
            args,
            cwd=str(cwd),
            env=env,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        print(f"命令启动失败: {args[0]}: {exc}", file=sys.stderr)
        return 1
    return result.returncode


def _run_supervised(args: list[str], cwd: Path, env: dict) -> int:
    """Run a long-lived child and forward termination signals to it."""
    try:
        process = subprocess.Popen(args, cwd=str(cwd), env=env)
    except OSError as exc:
        print(f"命令启动失败: {args[0]}: {exc}", file=sys.stderr)
        return 1

    shutdown_deadline: float | None = None
    previous_handlers = {}

    def forward(signum, _frame) -> None:
        nonlocal shutdown_deadline
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                process.terminate()
            else:
                process.send_signal(signum)
        except OSError:
            return
        if shutdown_deadline is None:
            shutdown_deadline = time.monotonic() + 5

    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            previous_handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, forward)
        except (OSError, ValueError):
            pass

    try:
        while True:
            try:
                return process.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                if shutdown_deadline is not None and time.monotonic() >= shutdown_deadline:
                    process.kill()
                    return process.wait()
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def _npm_command(*args: str) -> list[str]:
    """Run npm through Node so Windows does not need cmd.exe /c npm.cmd."""
    node = shutil.which("node")
    npm = shutil.which("npm")
    if node is None or npm is None:
        raise SystemExit("未找到 Node.js 或 npm")

    npm_dir = Path(npm).resolve().parent
    candidates = [
        npm_dir / "node_modules" / "npm" / "bin" / "npm-cli.js",
        Path(node).resolve().parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
    ]
    for npm_cli in candidates:
        if npm_cli.is_file():
            return [node, str(npm_cli), *args]

    if os.name == "nt":
        raise SystemExit(f"未找到 npm CLI: {npm_dir}")
    return [npm, *args]


def _parse_safe_vite_build(script: str) -> list[list[str]] | None:
    """Recognize generated Vite build scripts that can run without a shell."""
    steps = [step.strip() for step in script.split("&&") if step.strip()]
    if not steps or len(steps) > 2:
        return None

    parsed: list[list[str]] = []
    for step in steps:
        if re.search(r'''["'`;|&<>$()]''', step):
            return None
        parsed.append(step.split())

    if len(parsed) == 2 and parsed[0][0] != "tsc":
        return None
    vite = parsed[-1]
    if len(vite) < 2 or vite[:2] != ["vite", "build"]:
        return None

    # The programmatic runner currently needs only the options emitted by the
    # generated projects. Preserve uncommon/custom scripts via npm fallback.
    index = 2
    while index < len(vite):
        option = vite[index]
        if option in {"--mode", "--config"}:
            if index + 1 >= len(vite):
                return None
            index += 2
        elif option.startswith("--mode=") or option.startswith("--config="):
            index += 1
        else:
            return None
    return parsed


def _run_vite_build_without_config_bundle(project_dir: Path, env: dict) -> int | None:
    """Run common Vite builds without Vite 5/esbuild scanning parent dirs."""
    try:
        package = json.loads((project_dir / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    steps = _parse_safe_vite_build(package.get("scripts", {}).get("build", ""))
    node = shutil.which("node")
    vite_entry = project_dir / "node_modules" / "vite" / "dist" / "node" / "index.js"
    if steps is None or node is None or not vite_entry.is_file():
        return None

    for step in steps:
        if step[0] == "tsc":
            tsc_entry = project_dir / "node_modules" / "typescript" / "bin" / "tsc"
            if not tsc_entry.is_file():
                return None
            result = _run_tool([node, str(tsc_entry), *step[1:]], cwd=project_dir, env=env)
        else:
            runner = Path(__file__).with_name("vite_build.mjs")
            result = _run_tool(
                [node, str(runner), "--project", str(project_dir), *step[2:]],
                cwd=project_dir,
                env=env,
            )
        if result != 0:
            return result
    return 0


def _assert_npm_project(project_dir: Path) -> None:
    unsupported = ("pnpm-lock.yaml", "pnpm-workspace.yaml", "yarn.lock", ".yarnrc", ".yarnrc.yml", ".pnp.cjs", ".pnp.js")
    for name in unsupported:
        if (project_dir / name).exists():
            raise RuntimeError(f"Web Builder 目前仅支持 npm，检测到 {name}；不会自动转换项目或删除锁文件")
    manifest = project_dir / "package.json"
    if not manifest.is_file():
        return
    try:
        package = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError("无法读取项目 package.json") from exc
    if not isinstance(package, dict):
        raise RuntimeError("项目 package.json 必须是对象")
    if "packageManager" in package:
        manager = package["packageManager"]
        if not isinstance(manager, str) or not re.match(r"^npm(?:@|$)", manager):
            raise RuntimeError("Web Builder 目前仅支持 npm；不会自动转换 packageManager 配置")
    engines = package.get("devEngines", {})
    engines = engines.get("packageManager") if isinstance(engines, dict) else None
    for engine in engines if isinstance(engines, list) else [engines] if engines is not None else []:
        if not isinstance(engine, dict) or engine.get("name") != "npm":
            raise RuntimeError("Web Builder 目前仅支持 npm，devEngines.packageManager 配置不受支持")
    if "pnpm" in package:
        raise RuntimeError("Web Builder 目前仅支持 npm，检测到 pnpm 专用配置")


def _run_package_manager(project_dir: Path, action: str, env: dict) -> int:
    _assert_npm_project(project_dir)
    args = ["install", "--no-audit", "--no-fund", "--legacy-peer-deps"] if action == "install" else ["run", action]
    return _run_tool(_npm_command(*args), project_dir, env)


def _ensure_rollup_native(project_dir: Path, env: dict) -> int:
    """Repair npm's omitted platform-specific Rollup optional dependency."""
    _assert_npm_project(project_dir)
    script = Path(__file__).with_name("staticize-react.mjs")
    return _run_tool(
        [
            _command_name("node"),
            str(script),
            "--ensure-rollup-native",
            "--project",
            str(project_dir),
        ],
        project_dir,
        env,
    )


def cmd_install(args: argparse.Namespace) -> None:
    project_dir = _resolve_project_dir(args.project_dir, require_package_json=True)
    env = _build_env()
    print("安装前端依赖 ...")
    result = _run_package_manager(project_dir, "install", env)
    if result != 0:
        sys.exit(result)
    result = _ensure_rollup_native(project_dir, env)
    if result != 0:
        sys.exit(result)

    print("依赖安装完成")


def cmd_build(args: argparse.Namespace) -> None:
    project_dir = _resolve_project_dir(args.project_dir, require_package_json=True)
    env = _build_env()

    print(f"构建 ({project_dir}) ...")
    result = _ensure_rollup_native(project_dir, env)
    if result != 0:
        sys.exit(result)
    result = _run_vite_build_without_config_bundle(project_dir, env)
    if result is None:
        result = _run_package_manager(project_dir, "build", env)
    if result != 0:
        sys.exit(result)

    print("构建完成")


def _get_free_port() -> int:
    for _ in range(10):
        port = random.randint(10000, 65535)
        if _port_is_available(port):
            return port
    return 5173


def _port_is_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def cmd_start(args: argparse.Namespace) -> None:
    project_dir = _resolve_project_dir(args.project_dir, require_package_json=True)
    port = args.port or _get_free_port()
    if args.port and not _port_is_available(args.port):
        port = _get_free_port()
        print(f"端口 {args.port} 已被占用，自动改用端口 {port}", file=sys.stderr, flush=True)

    vite_entry = project_dir / "node_modules" / "vite" / "dist" / "node" / "index.js"
    if not vite_entry.is_file():
        raise RuntimeError(f"项目依赖中缺少 Vite，请先执行 install: {project_dir}")

    print(f"启动中: http://localhost:{port}/", file=sys.stderr, flush=True)
    result = _run_supervised(
        [
            _command_name("node"),
            str(Path(__file__).with_name("vite_build.mjs")),
            "--serve",
            "--project",
            str(project_dir),
            "--port",
            str(port),
            "--host",
            "0.0.0.0",
        ],
        project_dir,
        _build_env(),
    )
    raise SystemExit(result)


def cmd_staticize(args: argparse.Namespace) -> None:
    """Build a Vite/React project into a file://-safe static artifact."""
    project_dir = _resolve_project_dir(args.project_dir, require_package_json=True)
    dist_dir = Path(args.out).resolve() if args.out else project_dir / "dist"
    script = Path(__file__).with_name("staticize-react.mjs")
    command = [_command_name("node"), str(script), "--project", str(project_dir)]
    if args.out:
        command.extend(["--out", str(dist_dir)])
    # ZIP is created by the Python stdlib below. The Node helper used to call
    # the external `zip` executable, which is unavailable on Windows and in
    # restricted sandboxes.
    result = _run_tool(command, project_dir, _build_env())
    if result != 0:
        sys.exit(result)
    entry = dist_dir / "index.html"
    if not entry.is_file():
        raise RuntimeError(f"静态化成功但入口不存在: {entry}")
    zip_path = None
    if args.zip:
        zip_path = Path(args.zip).resolve()
        _zip_directory(dist_dir, zip_path)
    # The Node helper may emit build diagnostics and its own result. Keep the
    # last JSON object as the CLI contract after every requested artifact exists.
    print(json.dumps({
        "project": str(project_dir),
        "out": str(dist_dir),
        "file_path": str(entry),
        "entry": "index.html",
        "zip": str(zip_path) if zip_path else None,
    }, ensure_ascii=False))


def cmd_package(args: argparse.Namespace) -> None:
    import zipfile

    project_dir = Path(args.project_dir).resolve()
    out = Path(args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    # 默认排除列表
    _EXCLUDE_DIRS = {".git", ".web_builder", "__pycache__", ".cache", ".vite", ".next", ".nuxt"}
    _EXCLUDE_FILES = {".DS_Store", "Thumbs.db"}
    _EXCLUDE_PREFIXES = (".web-builder-vite-config-",)
    if not args.include_node_modules:
        _EXCLUDE_DIRS.add("node_modules")

    def _should_skip(rel: Path) -> bool:
        for part in rel.parts:
            if part in _EXCLUDE_DIRS or part in _EXCLUDE_FILES:
                return True
        if rel.name.startswith(_EXCLUDE_PREFIXES):
            return True
        if rel.name == ".env" or (rel.name.startswith(".env.") and rel.name != ".env.example"):
            return True
        return False

    _zip_directory(project_dir, out, should_skip=_should_skip)


def _zip_directory(root: Path, output: Path, should_skip=None, quiet: bool = False) -> None:
    import zipfile

    root = root.resolve()
    output = output.resolve()
    if not root.is_dir():
        raise RuntimeError(f"打包目录不存在: {root}")
    output.parent.mkdir(parents=True, exist_ok=True)
    files = []
    for file in sorted(root.rglob("*")):
        if not file.is_file() or file.resolve() == output:
            continue
        rel = file.relative_to(root)
        if should_skip and should_skip(rel):
            continue
        files.append((file, rel))
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=f".{output.name}.", suffix=".tmp", dir=output.parent, delete=False
        ) as temp_file:
            temp_path = Path(temp_file.name)
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file, rel in files:
                zf.write(file, rel)
        os.replace(temp_path, output)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    if not quiet:
        size_kb = output.stat().st_size // 1024
        print(f"已打包 {len(files)} 个文件 → {output}（{size_kb} KB）")


def _require_auth() -> str:
    sid = os.environ.get("TMP_LX_UUID", "").strip()
    if not sid:
        raise RuntimeError("当前未登录，无法调用应用托管接口")
    return sid


def _hosting_url(path: str) -> str:
    url = APP_HOSTING_API_ORIGIN.rstrip("/") + path
    region = os.environ.get("CC_REGION", "").strip()
    if region:
        separator = "&" if "?" in url else "?"
        url += separator + urllib.parse.urlencode({"x_cc_region": region})
    return url


def _hosting_ssl_context() -> ssl.SSLContext:
    has_explicit_ca = any(
        os.environ.get(name, "").strip()
        for name in ("SSL_CERT_FILE", "SSL_CERT_DIR")
    )
    if sys.platform == "darwin" and not has_explicit_ca and MACOS_SYSTEM_CA_FILE.is_file():
        return ssl.create_default_context(cafile=str(MACOS_SYSTEM_CA_FILE))
    return ssl.create_default_context()


def _safe_api_error(data: bytes, status: int) -> RuntimeError:
    message = "应用托管接口调用失败"
    try:
        payload = json.loads(data.decode("utf-8"))
        candidate = payload.get("msg") or payload.get("hint")
        if isinstance(candidate, str) and candidate.strip():
            message = candidate.strip()[:500]
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        pass
    return RuntimeError(f"{message}（HTTP {status}）")


def _decode_api_response(data: bytes) -> dict:
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("应用托管接口返回了无效响应") from exc
    if not isinstance(payload, dict) or payload.get("v7code") != 0 or payload.get("result") != "ok":
        raise _safe_api_error(data, 200)
    result = payload.get("data")
    if not isinstance(result, dict):
        raise RuntimeError("应用托管接口响应缺少 data")
    return result


def _request_hosting_json(path: str, *, method: str = "POST", json_body=None, multipart_path: Path | None = None,
                          content_type: str | None = None) -> dict:
    sid = _require_auth()
    body = None
    opened_body = None
    headers = {
        "Accept": "application/json",
        "Cookie": f"wps_sid={sid}",
        "X-Client-Type": "lingxi_claw",
    }
    if json_body is not None:
        body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif multipart_path is not None:
        opened_body = multipart_path.open("rb")
        body = opened_body
        headers["Content-Type"] = content_type or "application/octet-stream"
        headers["Content-Length"] = str(multipart_path.stat().st_size)
    request = urllib.request.Request(_hosting_url(path), data=body, headers=headers, method=method)
    try:
        opener = urllib.request.build_opener(
            _RejectRedirects(),
            urllib.request.HTTPSHandler(context=_hosting_ssl_context()),
        )
        with opener.open(request, timeout=120) as response:
            data = response.read(MAX_API_RESPONSE_BYTES + 1)
            if len(data) > MAX_API_RESPONSE_BYTES:
                raise RuntimeError("应用托管接口响应过大")
            return _decode_api_response(data)
    except urllib.error.HTTPError as exc:
        data = exc.read(MAX_API_RESPONSE_BYTES + 1)
        raise _safe_api_error(data, exc.code) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLCertVerificationError):
            raise RuntimeError(f"应用托管服务 TLS 证书校验失败: {exc.reason}") from None
        raise RuntimeError("无法连接应用托管服务") from exc
    finally:
        if opened_body is not None:
            opened_body.close()


def _positive_id(value, label: str) -> str:
    # bool is an int subclass; floats/null must not be coerced into identities.
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise RuntimeError(f"{label} 必须是正整数")
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]+", text) or int(text) <= 0:
        raise RuntimeError(f"{label} 必须是正整数")
    return str(int(text))


def _project_app_id(project_path: Path) -> str | None:
    binding = project_path / ".web_builder" / "project.json"
    try:
        data = json.loads(binding.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"无法读取项目绑定文件: {binding}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"项目绑定文件格式错误: {binding}")
    return _positive_id(data.get("app_id"), "项目绑定 app_id")


def _save_project_app_id(project_path: Path, app_id: str) -> None:
    binding = project_path / ".web_builder" / "project.json"
    temporary = None
    try:
        binding.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=".project-", suffix=".tmp",
            dir=binding.parent, delete=False,
        ) as target:
            temporary = Path(target.name)
            json.dump({"app_id": app_id}, target, ensure_ascii=False)
            target.write("\n")
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, binding)
        temporary = None
    except OSError as exc:
        raise RuntimeError(
            f"云端 App {app_id} 已创建，但项目绑定写入失败: {binding}。"
            "请修复目录权限并恢复该 app_id 的绑定后重试，不要重复创建 App"
        ) from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def cmd_list_versions(args: argparse.Namespace) -> None:
    app_id = _positive_id(args.app_id, "app_id")
    if not 1 <= args.limit <= 100:
        raise RuntimeError("--limit 必须在 1–100 之间")
    query = {"limit": args.limit}
    if args.cursor:
        query["cursor"] = args.cursor
    result = _request_hosting_json(
        f"{APP_HOSTING_API_PATH}/{app_id}/versions?{urllib.parse.urlencode(query)}", method="GET",
    )
    print(json.dumps(result, ensure_ascii=False))


def cmd_get_app(args: argparse.Namespace) -> None:
    app_id = _positive_id(args.app_id, "app_id")
    result = _request_hosting_json(f"{APP_HOSTING_API_PATH}/{app_id}", method="GET")
    print(json.dumps(result, ensure_ascii=False))


def cmd_get_publish(args: argparse.Namespace) -> None:
    app_id = _positive_id(args.app_id, "app_id")
    result = _request_hosting_json(f"{APP_HOSTING_API_PATH}/{app_id}/publish", method="GET")
    print(json.dumps(result, ensure_ascii=False))


def cmd_publish(args: argparse.Namespace) -> None:
    app_id = _positive_id(args.app_id, "app_id")
    version_id = _positive_id(args.version_id, "version_id")
    result = _request_hosting_json(
        f"{APP_HOSTING_API_PATH}/{app_id}/publish", json_body={"version_id": version_id},
    )
    url = result.get("publish_url")
    if (result.get("app_id") != app_id or result.get("publish_status") != 1
            or result.get("published_version_id") != version_id
            or not isinstance(url, str) or not url.strip()):
        raise RuntimeError("发布结果未确认指定版本，请使用 get-publish 核对实际发布状态")
    print(json.dumps(result, ensure_ascii=False))


def cmd_unpublish(args: argparse.Namespace) -> None:
    app_id = _positive_id(args.app_id, "app_id")
    result = _request_hosting_json(f"{APP_HOSTING_API_PATH}/{app_id}/publish", method="DELETE")
    print(json.dumps(result, ensure_ascii=False))


def cmd_create_app(args: argparse.Namespace) -> None:
    project_path, git_path = _init_project(args.project_dir)
    _ensure_project_repository(project_path)
    bound_id = _project_app_id(project_path)
    if bound_id is not None:
        print(json.dumps({
            "app_id": bound_id, "git_path": git_path,
            "project_path": str(project_path), "reused": True,
        }, ensure_ascii=False))
        return
    name = args.name.strip()
    if not name:
        raise RuntimeError("应用名称不能为空")
    session_id = args.session_id
    if session_id is None:
        session_id = os.environ.get("SESSION_ID", "")
    payload = {"name": name, "app_type": APP_TYPE_WEB}
    if session_id.strip():
        payload["session_id"] = session_id.strip()
    result = _request_hosting_json(APP_HOSTING_API_PATH, json_body=payload)
    app_id = _positive_id(result.get("id"), "创建 App 响应 id")
    _save_project_app_id(project_path, app_id)
    print(json.dumps({
        "app_id": app_id,
        "git_path": git_path,
        "project_path": str(project_path),
        "response": result,
    }, ensure_ascii=False))


def _request_iab_cdp(port: int, session_id: str, method: str, params: dict) -> dict:
    body = json.dumps({
        "id": uuid.uuid4().hex, "session_id": session_id,
        "method": method, "params": params,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/cdp", data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirects())
        with opener.open(request, timeout=30) as response:
            result = json.loads(response.read(MAX_API_RESPONSE_BYTES))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"IAB {method} 请求失败: {exc}") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"IAB {method} 响应格式错误")
    if result.get("error"):
        raise RuntimeError(f"IAB {method} 失败: {result['error']}")
    if not isinstance(result.get("result"), dict):
        raise RuntimeError(f"IAB {method} 缺少结果")
    return result["result"]


def cmd_open(args: argparse.Namespace) -> None:
    app_id = _positive_id(args.app_id, "app_id")
    port_text = os.environ.get("BROWSER_IN_APP_PORT", "").strip()
    session_id = os.environ.get("SESSION_ID", "").strip()
    if os.environ.get("BROWSER_PLUGIN_MODE", "").strip() == "extension" or not port_text or not session_id:
        raise RuntimeError("打开应用标签需要宿主提供 IAB 环境（BROWSER_IN_APP_PORT、SESSION_ID）")
    if not port_text.isdecimal() or not 1 <= int(port_text) <= 65535:
        raise RuntimeError("BROWSER_IN_APP_PORT 无效")
    url = args.url.strip()
    if urllib.parse.urlsplit(url).scheme not in {"file", "http", "https"}:
        raise RuntimeError("应用入口必须是 file://、http:// 或 https:// URL")
    port = int(port_text)
    _request_iab_cdp(port, session_id, "session_start", {
        "brief": os.environ.get("BROWSER_BRIEF", ""),
    })
    result = _request_iab_cdp(port, session_id, "Target.createTarget", {
        "url": url, "app_id": app_id,
    })
    target_id = str(result.get("targetId", ""))
    if not target_id.isdecimal() or int(target_id) <= 0 or result.get("appId") != app_id:
        raise RuntimeError("IAB 未确认应用标签身份，请更新客户端；不要改用普通网页标签")
    print(json.dumps({"app_id": app_id, "target_id": target_id, "url": url}, ensure_ascii=False))


def _run_git(project_path: Path, *args: str, check: bool = True, input_text: str | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            [
                _command_name("git"),
                "-c", f"safe.directory={project_path.as_posix()}",
                "-C", str(project_path),
                *args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8" if input_text is None else None,
            errors="replace" if input_text is None else None,
            check=False,
            env=env,
            # Keep object headers and NUL-delimited pathspecs exact. Windows
            # text-mode stdin would translate LF to CRLF (including filenames).
            input=input_text.encode("utf-8") if input_text is not None else None,
        )
    except OSError as exc:
        raise RuntimeError("无法执行 Git") from exc
    if input_text is not None:
        result.stdout = result.stdout.decode("utf-8", errors="replace")
        result.stderr = result.stderr.decode("utf-8", errors="replace")
    if check and result.returncode != 0:
        messages = [line.strip() for line in result.stderr.splitlines() if line.strip()]
        primary = next(
            (line for line in messages if line.lower().startswith(("fatal:", "error:"))),
            messages[-1] if messages else "未知错误",
        )
        detail = primary[:300]
        raise RuntimeError(f"Git 操作失败: {detail}")
    return result


def _ensure_project_repository(project_path: Path) -> None:
    probe = _run_git(project_path, "rev-parse", "--show-toplevel", check=False)
    existing_root = Path(probe.stdout.strip()).resolve() if probe.returncode == 0 else None
    if existing_root != project_path:
        _run_git(project_path, "init")
    _ensure_project_exclusions(project_path)


def _ensure_project_exclusions(project_path: Path) -> None:
    exclude_result = _run_git(project_path, "rev-parse", "--git-path", "info/exclude")
    exclude_path = Path(exclude_result.stdout.strip())
    if not exclude_path.is_absolute():
        exclude_path = (project_path / exclude_path).resolve()
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    lines = [
        "# Lingxi Web Builder local exclusions",
        "node_modules/", ".cache/", ".vite/", ".next/", ".nuxt/",
        ".web_builder/tmp/", ".web_builder/version-preview/",
        ".env", ".env.*", "!.env.example",
    ]
    missing = [line for line in lines if line not in existing.splitlines()]
    if missing:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        prefix = existing.rstrip("\n")
        addition = "\n".join(missing) + "\n"
        exclude_path.write_text((prefix + "\n" if prefix else "") + addition, encoding="utf-8")


def _commit_project(project_path: Path, resource_dir: Path, message: str, delivery_files: list[str] | None = None, restore_paths: list[str] | None = None) -> tuple[str, str, int]:
    if not message.strip():
        raise RuntimeError("commit message 不能为空")
    if len(message) > 512:
        raise RuntimeError("commit message 不能超过 512 个字符")
    _ensure_project_repository(project_path)
    if restore_paths is not None:
        restored = set(restore_paths)
        indexed = _run_git(project_path, "ls-files", "-z").stdout.split("\x00")
        # With core.ignorecase, git add -u may retain the previous spelling even
        # after the disk entry has been renamed. Remove only stale index aliases;
        # the restored target paths are explicitly staged below.
        aliases = [name for name in indexed if name and name not in restored
                   and _restore_disk_name(project_path, name) in restored]
        for offset in range(0, len(aliases), 200):
            _run_git(project_path, "update-index", "--force-remove", "--", *aliases[offset:offset + 200])
    _run_git(project_path, "add", "-u" if restore_paths is not None else "-A", "--", ".")
    resource_files = []
    candidates = (resource_dir / name for name in delivery_files) if delivery_files is not None else sorted(resource_dir.rglob("*"))
    for file in candidates:
        if not file.is_file() or _deployment_skip(file.relative_to(resource_dir)):
            continue
        if file.is_symlink():
            raise RuntimeError(f"静态产物不能包含符号链接: {file}")
        resource_files.append(file.relative_to(project_path).as_posix())
    if restore_paths is not None:
        resource_files = sorted(set(resource_files + restore_paths))
    for offset in range(0, len(resource_files), 200):
        _run_git(project_path, "add", "-f", "--", *resource_files[offset:offset + 200])
    for metadata in ("plan.md", "project.json", "snapshot.json"):
        if (project_path / ".web_builder" / metadata).is_file():
            _run_git(project_path, "add", "-f", "--", f".web_builder/{metadata}")
    staged = _run_git(project_path, "diff", "--cached", "--quiet", check=False)
    if staged.returncode not in (0, 1):
        raise RuntimeError("无法检查 Git 暂存区")
    if staged.returncode == 1:
        _run_git(
            project_path,
            "-c", "user.name=Lingxi Web Builder",
            "-c", "user.email=web-builder@lingxi.local",
            "commit", "-m", message,
        )
    head = _run_git(project_path, "rev-parse", "HEAD", check=False)
    if head.returncode != 0:
        raise RuntimeError("项目没有可用于创建 Version 的 Git commit")
    commit_id = head.stdout.strip()
    committed_at_text = _run_git(project_path, "show", "-s", "--format=%ct", "HEAD").stdout.strip()
    committed_message = _run_git(project_path, "show", "-s", "--format=%B", "HEAD").stdout.strip()
    return commit_id, committed_message, int(committed_at_text) * 1000


def _resolve_resource_dir(project_path: Path, value: str | None) -> Path:
    if value:
        candidate = Path(value).expanduser()
        resource_dir = candidate.resolve() if candidate.is_absolute() else (project_path / candidate).resolve()
    else:
        dist = project_path / "dist"
        resource_dir = dist if (dist / "index.html").is_file() else project_path
    try:
        resource_dir.relative_to(project_path)
    except ValueError as exc:
        raise RuntimeError("静态产物目录必须位于项目目录内") from exc
    if not resource_dir.is_dir():
        raise RuntimeError(f"静态产物目录不存在: {resource_dir}")
    return resource_dir


def _normalize_entry(resource_dir: Path, value: str) -> str:
    entry = Path(value.replace("\\", "/"))
    if entry.is_absolute() or ".." in entry.parts or entry.suffix.lower() not in (".html", ".htm"):
        raise RuntimeError("入口必须是静态产物目录内的 HTML 相对路径")
    normalized = entry.as_posix()
    if not (resource_dir / entry).is_file():
        raise RuntimeError(f"静态入口不存在: {resource_dir / entry}")
    return normalized


def _deployment_skip(rel: Path) -> bool:
    excluded_dirs = {".git", ".web_builder", "node_modules", "__pycache__", ".cache", ".vite", ".next", ".nuxt"}
    if any(part in excluded_dirs for part in rel.parts):
        return True
    if rel.name in {".DS_Store", "Thumbs.db"}:
        return True
    return rel.name == ".env" or (rel.name.startswith(".env.") and rel.name != ".env.example")


def _write_multipart(output: Path, fields: dict[str, str], file_path: Path) -> str:
    boundary = "----lingxi-webdev-" + uuid.uuid4().hex
    with output.open("wb") as target:
        for name, value in fields.items():
            target.write(f"--{boundary}\r\n".encode())
            target.write(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
            target.write(value.encode("utf-8"))
            target.write(b"\r\n")
        target.write(f"--{boundary}\r\n".encode())
        target.write(b'Content-Disposition: form-data; name="frontend_resource"; filename="frontend.zip"\r\n')
        target.write(b"Content-Type: application/zip\r\n\r\n")
        with file_path.open("rb") as source:
            shutil.copyfileobj(source, target)
        target.write(b"\r\n")
        target.write(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}"


def cmd_create_version(args: argparse.Namespace) -> None:
    project_path = _resolve_project_dir(args.project_dir)
    _ensure_project_repository(project_path)
    with _version_lock(project_path):
        result = _create_version(args, project_path)
    print(json.dumps(result, ensure_ascii=False))


def _create_version(args: argparse.Namespace, project_path: Path) -> dict:
    app_id = _project_app_id(project_path)
    if app_id is None:
        raise RuntimeError(
            "项目缺少 .web_builder/project.json 绑定。新项目请先执行 create-app；"
            "已有项目请核实原 App ID 并恢复绑定，不要重新创建 App"
        )
    if args.app_id is not None and _positive_id(args.app_id, "app_id") != app_id:
        raise RuntimeError("app_id 与项目绑定不一致，已拒绝创建 Version")
    retry_commit = getattr(args, "commit_id", None)
    if retry_commit:
        commit_id = _version_commit(project_path, retry_commit)
        manifest = _version_manifest(project_path, commit_id)
        commit_message = _run_git(project_path, "show", "-s", "--format=%B", commit_id).stdout.strip()
        committed_at = int(_run_git(project_path, "show", "-s", "--format=%ct", commit_id).stdout.strip()) * 1000
    else:
        resource_dir = _resolve_resource_dir(project_path, args.resource_dir)
        entry = _normalize_entry(resource_dir, args.entry)
        manifest = getattr(args, "snapshot_manifest", None)
        if manifest is None:
            manifest = _save_snapshot_manifest(project_path, resource_dir, entry)
        else:
            _write_snapshot_manifest(project_path, manifest)
        commit_id, commit_message, committed_at = _commit_project(project_path, resource_dir, args.message, manifest["files"], getattr(args, "restore_paths", None))
    entry = manifest["entry"]
    with tempfile.TemporaryDirectory(prefix="lingxi-webdev-") as temp_dir:
        archive = Path(temp_dir) / "frontend.zip"
        _zip_version(project_path, commit_id, manifest, archive)
        digest_builder = hashlib.sha256()
        with archive.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest_builder.update(chunk)
        digest = digest_builder.hexdigest()
        multipart = Path(temp_dir) / "request.multipart"
        content_type = _write_multipart(multipart, {
            "commit_id": commit_id,
            "committed_at": str(committed_at),
            "commit_message": commit_message,
            "frontend_index_path": entry,
            "frontend_resource_hash": digest,
        }, archive)
        try:
            result = _request_hosting_json(
                f"{APP_HOSTING_API_PATH}/{app_id}/versions",
                multipart_path=multipart,
                content_type=content_type,
            )
        except RuntimeError as exc:
            raise VersionError("VERSION_UPLOAD_FAILED", "本地快照已保存，云端版本未确认；使用 commit_id 重试", app_id=app_id, commit_id=commit_id) from exc
    try:
        version_id = _positive_id(result.get("id"), "创建 Version 响应 id")
    except RuntimeError as exc:
        raise VersionError("INVALID_VERSION_RESPONSE", str(exc), commit_id=commit_id) from exc
    version_no = result.get("version_no")
    if version_no is not None and (type(version_no) is not int or not 0 < version_no <= 4294967295):
        raise VersionError("INVALID_VERSION_RESPONSE", "云端 version_no 无效", commit_id=commit_id, version_id=version_id)
    if result.get("commit_id", commit_id) != commit_id or result.get("app_id", app_id) != app_id or result.get("frontend_index_path", entry) != entry or result.get("frontend_resource_hash", digest) != digest:
        raise VersionError("INVALID_VERSION_RESPONSE", "云端版本身份与本地快照不一致", commit_id=commit_id, version_id=version_id)
    output = {
        "app_id": app_id,
        "version_id": version_id,
        "commit_id": str(result.get("commit_id") or commit_id),
        "commit_message": result.get("commit_message", commit_message),
        "committed_at": result.get("committed_at", committed_at),
        "frontend_index_path": result.get("frontend_index_path", entry),
        "frontend_resource_hash": result.get("frontend_resource_hash", digest),
        "project_path": str(project_path),
    }
    if version_no is not None:
        output["version_no"] = version_no
        warning = _save_version_tag(project_path, output)
        if warning:
            output["warnings"] = [warning]
    return output


def _version_tag_metadata(result: dict) -> dict:
    keys = ("app_id", "version_id", "version_no", "commit_id", "commit_message",
            "committed_at", "frontend_index_path", "frontend_resource_hash")
    return {"schema_version": 1, **{key: result[key] for key in keys}}


def _read_version_tag(project: Path, version_no: int) -> tuple[str, dict]:
    tag = f"lingxi/v{version_no}"
    oid = _run_git(project, "rev-parse", "--verify", f"refs/tags/{tag}").stdout.strip()
    commit = _run_git(project, "rev-parse", "--verify", f"{oid}^{{commit}}").stdout.strip()
    if _run_git(project, "cat-file", "-t", oid).stdout.strip() == "commit":
        return oid, {"app_id": _project_app_id(project), "version_no": version_no,
                     "commit_id": commit, "metadata_missing": True}
    try:
        body = _run_git(project, "cat-file", "tag", oid).stdout.split("\n\n", 1)[1]
        metadata = json.loads(body)
        if (not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int or
                metadata["schema_version"] != 1 or type(metadata.get("version_no")) is not int or
                metadata["version_no"] != version_no or metadata.get("commit_id") != commit or
                _positive_id(metadata.get("app_id"), "app_id") != _project_app_id(project)):
            raise ValueError()
        _positive_id(metadata.get("version_id"), "version_id")
    except (IndexError, ValueError, RuntimeError) as exc:
        raise RuntimeError(f"本地版本标签元数据无效: {tag}；请查询云端版本列表核对") from exc
    return oid, metadata


def _save_version_tag(project: Path, result: dict) -> dict | None:
    tag = f"lingxi/v{result['version_no']}"
    ref = f"refs/tags/{tag}"
    expected = "0" * len(result["commit_id"])
    try:
        existing = _run_git(project, "rev-parse", "--verify", ref, check=False)
        metadata = _version_tag_metadata(result)
        if existing.returncode == 0:
            expected = existing.stdout.strip()
            try:
                oid, saved = _read_version_tag(project, result["version_no"])
            except RuntimeError:
                return {"code": "VERSION_TAG_CONFLICT", "tag": tag}
            if oid != expected or saved["commit_id"] != result["commit_id"]:
                return {"code": "VERSION_TAG_CONFLICT", "tag": tag}
            if not saved.get("metadata_missing"):
                return None if saved == metadata else {"code": "VERSION_TAG_CONFLICT", "tag": tag}
        # Build an annotated tag object, then install it with compare-and-swap.
        # Legacy lightweight tags may gain metadata only at the same commit.
        # No tagger configuration, signing prompt, or project temp file is needed.
        body = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        raw = (f"object {result['commit_id']}\ntype commit\ntag {tag}\n"
               f"tagger Lingxi Web Builder <web-builder@lingxi.local> {result['committed_at'] // 1000} +0000\n\n{body}\n")
        oid = _run_git(project, "mktag", input_text=raw).stdout.strip()
        updated = _run_git(project, "update-ref", ref, oid, expected, check=False)
        if updated.returncode != 0:
            current = _run_git(project, "rev-parse", "--verify", ref, check=False)
            code = "VERSION_TAG_CONFLICT" if current.returncode == 0 and current.stdout.strip() != expected else "VERSION_TAG_WRITE_FAILED"
            return {"code": code, "tag": tag}
    except (RuntimeError, KeyError, TypeError, ValueError):
        return {"code": "VERSION_TAG_WRITE_FAILED", "tag": tag}
    return None


def cmd_get_local_version(args: argparse.Namespace) -> None:
    project = Path(args.project_dir).expanduser().resolve()
    if _project_app_id(project) is None:
        raise RuntimeError("项目缺少 .web_builder/project.json 绑定")
    root = _run_git(project, "rev-parse", "--show-toplevel").stdout.strip()
    if Path(root).resolve() != project:
        raise RuntimeError("项目根目录缺少独立 Git 仓库")
    number = args.version_no
    if number is None:
        tags = _run_git(project, "tag", "--points-at", "HEAD", "--list", "lingxi/v*").stdout.splitlines()
        numbers = [int(match.group(1)) for tag in tags if (match := re.fullmatch(r"lingxi/v([1-9][0-9]*)", tag))]
        if not numbers:
            raise RuntimeError("当前 HEAD 没有本地版本标签，请查询云端版本列表核对")
        number = max(numbers)
    if not 0 < number <= 4294967295:
        raise RuntimeError("--version-no 必须在 1–4294967295 之间")
    _oid, metadata = _read_version_tag(project, number)
    print(json.dumps(metadata, ensure_ascii=False))


class VersionError(RuntimeError):
    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.detail = {"code": code, "message": message, **details}


@contextlib.contextmanager
def _version_lock(project: Path):
    root = _run_git(project, "rev-parse", "--show-toplevel", check=False)
    if root.returncode != 0 or Path(root.stdout.strip()).resolve() != project.resolve():
        raise VersionError("PROJECT_REPOSITORY_NOT_FOUND", "项目根目录缺少独立 Git 仓库")
    lock_path = Path(_run_git(project, "rev-parse", "--git-path", "lingxi-version.lock").stdout.strip())
    if not lock_path.is_absolute():
        lock_path = project / lock_path
    with _preview_file_lock(lock_path):
        yield


@contextlib.contextmanager
def _preview_file_lock(lock_path: Path):
    if lock_path.is_symlink():
        raise VersionError("INVALID_PREVIEW_PATH", "预览锁不能是符号链接")
    with lock_path.open("a+b") as lock:
        # Windows byte-range locks prohibit reads by other handles as well.
        # Inspect the size without reading the byte we are about to lock.
        if os.fstat(lock.fileno()).st_size == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise VersionError("PROJECT_BUSY", "项目正在执行版本操作，请稍后重试") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _version_rel(value: str, *, root: bool = False) -> str:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value or "\x00" in value:
        raise VersionError("INVALID_SNAPSHOT", "快照包含无效相对路径")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or ".git" in path.parts or (str(path) == "." and not root):
        raise VersionError("INVALID_SNAPSHOT", "快照路径超出项目范围")
    return path.as_posix()


def _version_commit(project: Path, value: str) -> str:
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", value or ""):
        raise VersionError("INVALID_COMMIT_ID", "commit_id 必须是 Git 提交哈希")
    result = _run_git(project, "rev-parse", "--verify", f"{value}^{{commit}}", check=False)
    if result.returncode != 0:
        raise VersionError("LOCAL_COMMIT_NOT_FOUND", "本地缺少目标 Git 快照")
    return result.stdout.strip()


def _save_snapshot_manifest(project: Path, resource: Path, entry: str) -> dict:
    if _deployment_skip(resource.relative_to(project)):
        raise VersionError("INVALID_SNAPSHOT", "不能将内部状态或依赖目录作为静态交付目录")
    files = []
    for file in sorted(resource.rglob("*")):
        rel = file.relative_to(resource)
        if _deployment_skip(rel):
            continue
        if file.is_symlink():
            raise VersionError("INVALID_SNAPSHOT", "静态产物不能包含符号链接")
        if file.is_file():
            files.append(_version_rel(rel.as_posix()))
    manifest = {"schema_version": 1, "resource_dir": resource.relative_to(project).as_posix(), "entry": entry, "files": files}
    _write_snapshot_manifest(project, manifest)
    return manifest


def _write_snapshot_manifest(project: Path, manifest: dict) -> None:
    metadata = project / ".web_builder" / "snapshot.json"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def _version_manifest(project: Path, commit: str, entry: str | None = None) -> dict:
    data = _run_git(project, "show", f"{commit}:.web_builder/snapshot.json", check=False)
    if data.returncode == 0:
        try:
            manifest = json.loads(data.stdout)
            if not isinstance(manifest, dict) or manifest.get("schema_version") != 1:
                raise ValueError()
            manifest["resource_dir"] = _version_rel(manifest["resource_dir"], root=True)
            if _deployment_skip(Path(manifest["resource_dir"])):
                raise ValueError()
            manifest["entry"] = _version_rel(manifest["entry"])
            files = manifest["files"]
            if not isinstance(files, list) or not files or len(files) != len(set(files)):
                raise ValueError()
            for file in files:
                _version_rel(file)
                if _deployment_skip(Path(file)):
                    raise ValueError()
            if manifest["entry"] not in files:
                raise ValueError()
            return manifest
        except (ValueError, KeyError, TypeError) as exc:
            raise VersionError("INVALID_SNAPSHOT", "历史交付清单损坏") from exc
    # 兼容版本管理上线前已存在的 commit；自定义入口由云端 Version 提供。
    files = _version_tree(project, commit)
    main = _version_rel(entry or "index.html")
    resource = next((directory for directory in ("dist", "frontend/dist") if f"{directory}/{main}" in files), ".")
    prefix = "" if resource == "." else resource + "/"
    delivered = [name[len(prefix):] for name in files if name.startswith(prefix) and not _deployment_skip(Path(name[len(prefix):]))]
    if main not in delivered:
        raise VersionError("VERSION_ENTRY_NOT_FOUND", "历史快照缺少入口，请传入该版本的 entry")
    return {"schema_version": 1, "resource_dir": resource, "entry": main, "files": sorted(delivered)}


def _version_tree(project: Path, commit: str) -> dict[str, str]:
    tree = _run_git(project, "ls-tree", "-rz", "--full-tree", commit).stdout
    files = {}
    for record in tree.split("\x00"):
        if not record:
            continue
        metadata, name = record.split("\t", 1)
        mode, kind, _oid = metadata.split()
        _version_rel(name)
        if kind != "blob" or mode not in ("100644", "100755"):
            raise VersionError("INVALID_SNAPSHOT", "项目快照不支持符号链接或子模块")
        files[name] = mode
    return files


@contextlib.contextmanager
def _commit_archive(project: Path, commit: str):
    with tempfile.TemporaryFile() as stream:
        process = subprocess.run(
            [_command_name("git"), "-c", f"safe.directory={project.as_posix()}", "-C", str(project), "archive", "--format=zip", commit],
            stdout=stream, stderr=subprocess.PIPE, check=False,
        )
        if process.returncode != 0:
            raise VersionError("SNAPSHOT_EXPORT_FAILED", "无法导出 Git 快照")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            yield archive


def _zip_version(project: Path, commit: str, manifest: dict, output: Path) -> None:
    prefix = "" if manifest["resource_dir"] == "." else manifest["resource_dir"] + "/"
    tree = _version_tree(project, commit)
    with _commit_archive(project, commit) as source, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as target:
        available = set(source.namelist())
        for name in sorted(manifest["files"]):
            full = prefix + name
            if full not in tree or full not in available:
                raise VersionError("INVALID_SNAPSHOT", "Git 快照缺少交付文件；请检查 export-ignore 属性")
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | (0o755 if tree[full] == "100755" else 0o644)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with source.open(full) as src, target.open(info, "w") as dst:
                shutil.copyfileobj(src, dst)


def _version_binding(project: Path, app_id: str | None) -> str:
    bound = _project_app_id(project)
    if bound is None or (app_id is not None and _positive_id(app_id, "app_id") != bound):
        raise VersionError("PROJECT_APP_MISMATCH", "app_id 与项目绑定不一致")
    return bound


_DIAGNOSTIC_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_DIAGNOSTIC_JSON_SECRET_RE = re.compile(
    r'(?i)("(?:access[_-]?token|refresh[_-]?token|wps[_-]?sid|authorization|cookie|set-cookie|api[_-]?key|apikey|secret|password|passwd|token|sid)"\s*:\s*)"(?:[^"\\]|\\.)*"'
)
_DIAGNOSTIC_URL_USERINFO_RE = re.compile(r"(?i)(https?://)[^/@\s]+@")
_DIAGNOSTIC_URL_QUERY_RE = re.compile(r"(?i)(https?://[^\s?#]+)\?[^\s#]*")
_DIAGNOSTIC_BEARER_RE = re.compile(r"(?i)\bBearer\s+[^\s,;]+")
_DIAGNOSTIC_KV_SECRET_RE = re.compile(
    r"(?i)(authorization|cookie|set-cookie|wps[_-]?sid|access[_-]?token|refresh[_-]?token|api[_-]?key|secret|password|passwd)(\s*[=:]\s*)([^\s,;}&]+)"
)


def _sanitize_build_diagnostic(text: str, max_chars: int = 800) -> str:
    cleaned = _DIAGNOSTIC_ANSI_RE.sub("", text)
    cleaned = _DIAGNOSTIC_JSON_SECRET_RE.sub(r'\1"[REDACTED]"', cleaned)
    cleaned = _DIAGNOSTIC_URL_USERINFO_RE.sub(r"\1[REDACTED]@", cleaned)
    cleaned = _DIAGNOSTIC_URL_QUERY_RE.sub(r"\1", cleaned)
    cleaned = _DIAGNOSTIC_BEARER_RE.sub("Bearer [REDACTED]", cleaned)
    cleaned = _DIAGNOSTIC_KV_SECRET_RE.sub(r"\1\2[REDACTED]", cleaned)
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    if not lines:
        return ""
    excerpt = "\n".join(lines[-12:])
    if len(excerpt) > max_chars:
        excerpt = "...[truncated] " + excerpt[-max_chars:]
    return excerpt


def _read_build_log_tail(log_file, max_bytes: int = 4096) -> str:
    try:
        log_file.flush()
        size = log_file.seek(0, os.SEEK_END)
        overflow = size > max_bytes
        if overflow:
            log_file.seek(size - max_bytes, os.SEEK_SET)
        else:
            log_file.seek(0, os.SEEK_SET)
        raw = log_file.read(max_bytes)
    except OSError:
        return ""
    text = raw.decode("utf-8", errors="replace")
    if overflow:
        idx = text.find("\n")
        if idx < 0 or idx + 1 >= len(text):
            return ""
        text = text[idx + 1:]
    return _sanitize_build_diagnostic(text)


def _preview_build(root: Path) -> Path:
    candidates = [root, root / "frontend"]
    source = next((p for p in candidates if (p / "package.json").is_file()), None)
    if source is None:
        raise VersionError("PREVIEW_SOURCE_NOT_FOUND", "预览产物及可构建的项目源码缺失")
    if not source.resolve().is_relative_to(root.resolve()) or (source / "dist").is_symlink():
        raise VersionError("INVALID_PREVIEW_PATH", "构建路径超出项目或使用符号链接")
    diagnostic = ""
    try:
        _assert_npm_project(source)
        package = json.loads((source / "package.json").read_text(encoding="utf-8"))
        if not isinstance(package, dict) or not isinstance(package.get("scripts"), dict) or not package["scripts"].get("build"):
            raise RuntimeError("package.json 缺少 build 命令")
        command = [_command_name("node"), str(Path(__file__).with_name("staticize-react.mjs")), "--project", str(source)]
        # Keep build diagnostics out of the JSON stdout response, and bound memory usage.
        with tempfile.TemporaryFile() as log:
            try:
                result = subprocess.run(command, cwd=source, env={k: v for k, v in _build_env().items() if k not in ("TMP_LX_UUID", "LINGXI_WPS_SID", "SESSION_ID")}, stdout=log, stderr=log, timeout=240, check=False)
            except subprocess.TimeoutExpired as exc:
                tail = _read_build_log_tail(log)
                diagnostic = f"构建超时 (240s): {tail}" if tail else "构建超时 (240s)"
                raise exc
            if result.returncode != 0:
                tail = _read_build_log_tail(log)
                diagnostic = f"静态构建失败 (exit={result.returncode}): {tail}" if tail else f"静态构建失败 (exit={result.returncode})"
                raise RuntimeError(diagnostic)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        reason = diagnostic or _sanitize_build_diagnostic(f"{type(exc).__name__}: {exc}")
        details = {"diagnostic": reason} if reason else {}
        raise VersionError("PREVIEW_BUILD_FAILED", "预览构建失败，请检查项目构建配置、依赖和源码", **details) from exc
    output = source / "dist"
    if not output.resolve().is_relative_to(root.resolve()) or not (output / "index.html").resolve().is_relative_to(output.resolve()):
        raise VersionError("INVALID_PREVIEW_PATH", "构建产物超出项目目录")
    if not (output / "index.html").is_file():
        raise VersionError("VERSION_ENTRY_NOT_FOUND", "构建完成但未生成 dist/index.html")
    return output


def cmd_current_preview(args: argparse.Namespace) -> None:
    project = Path(args.project_dir).expanduser().resolve()
    if not project.is_dir():
        raise VersionError("PREVIEW_SOURCE_NOT_FOUND", "项目目录不存在")
    if (project / ".git").exists():
        lock = _version_lock(project)
    else:
        state = project / ".web_builder"
        if state.resolve() != state:
            raise VersionError("INVALID_PREVIEW_PATH", "预览状态目录不能包含符号链接")
        state.mkdir(parents=True, exist_ok=True)
        lock = _preview_file_lock(state / "current-preview.lock")
    with lock:
        _current_preview(args, project)


def _current_preview(args: argparse.Namespace, project: Path) -> None:
    # Legacy managed projects may predate Git and .web_builder bindings.
    if args.app_id:
        binding = project / ".web_builder" / "project.json"
        try:
            if binding.exists():
                bound = json.loads(binding.read_text(encoding="utf-8")).get("app_id")
            else:
                platform = json.loads((project / ".lingxi" / "app.json").read_text(encoding="utf-8")).get("platform", {})
                bound = platform.get("appId") if platform.get("mode") == "managed" else None
        except (OSError, ValueError, AttributeError):
            bound = None
        if bound != args.app_id:
            raise VersionError("PROJECT_APP_MISMATCH", "app_id 与项目绑定不一致或绑定缺失")
    entry = _version_rel(args.entry or "index.html")
    candidates = []
    if args.file_path:
        requested = Path(args.file_path)
        requested = requested if requested.is_absolute() else project / requested
        if not requested.resolve().is_relative_to(project):
            raise VersionError("INVALID_PREVIEW_PATH", "预览入口超出项目目录")
        candidates.append(requested)
    candidates += [project / "dist" / entry, project / "frontend" / "dist" / entry, project / entry]
    file = next((p for p in candidates if p.is_file() and p.resolve().is_relative_to(project)
                 and p.suffix.lower() in (".html", ".htm")
                 and not (p.parent / "package.json").is_file()), None)
    if file is None:
        file = _preview_build(project) / entry
        if not file.resolve().is_relative_to(project):
            raise VersionError("INVALID_PREVIEW_PATH", "构建入口超出项目目录")
        if not file.is_file():
            raise VersionError("VERSION_ENTRY_NOT_FOUND", "构建产物缺少指定入口")
    print(json.dumps({"mode": "legacy_current", "app_id": args.app_id or "", "project_path": str(project),
                      "file_path": str(file.resolve()), "preview_root": str(file.parent.resolve()), "entry": file.name}))


def _build_snapshot_preview(project: Path, commit: str, stage: Path) -> dict:
    tree = _version_tree(project, commit)
    with tempfile.TemporaryDirectory(prefix="lingxi-preview-source-") as temp:
        source = Path(temp)
        with _commit_archive(project, commit) as archive:
            available = set(archive.namelist())
            for name, mode in tree.items():
                if _deployment_skip(Path(name)):
                    continue
                if name not in available:
                    raise VersionError("PREVIEW_SOURCE_NOT_FOUND", "目标快照缺少源码文件")
                file = source / name
                file.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as src, file.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                file.chmod(0o755 if mode == "100755" else 0o644)
        output = _preview_build(source)
        # Validate generated paths before copying them into the persistent cache.
        manifest = _save_snapshot_manifest(source, output, "index.html")
        manifest["resource_dir"] = "dist"
        for name in manifest["files"]:
            target = stage / "dist" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(output / name, target)
        return manifest


def _verify_version_identity(project: Path, app_id: str, version_id: str, commit: str, version_no=None) -> dict:
    version_id = _positive_id(version_id, "version_id")
    if version_no is not None and (type(version_no) is not int or not 0 < version_no <= 4294967295):
        raise VersionError("VERSION_IDENTITY_MISMATCH", "目标版本号无效")

    def check(record):
        number = record.get("version_no")
        if (str(record.get("app_id")) != app_id or str(record.get("version_id", record.get("id"))) != version_id
                or record.get("commit_id") != commit or type(number) is not int or not 0 < number <= 4294967295
                or (version_no is not None and number != version_no)):
            raise VersionError("VERSION_IDENTITY_MISMATCH", "App、版本 ID、版本号与 commit 不对应")
        return record

    # Prefer offline receipts. A caller-supplied number is checked against its
    # actual tag; otherwise locate the receipt by the cloud Version ID.
    tags = _run_git(project, "tag", "--list", "lingxi/v*").stdout.splitlines()
    for tag in tags:
        match = re.fullmatch(r"lingxi/v([1-9][0-9]*)", tag)
        if not match or (version_no is not None and int(match.group(1)) != version_no):
            continue
        try:
            _oid, record = _read_version_tag(project, int(match.group(1)))
        except RuntimeError:
            if version_no is not None:
                raise VersionError("VERSION_IDENTITY_UNVERIFIED", "本地版本凭据损坏，请核对云端版本") from None
            continue
        if not record.get("metadata_missing") and (version_no is not None or record.get("version_id") == version_id):
            return check(record)

    # Legacy lightweight/missing tags require an authenticated cloud record.
    cursor = None
    seen = set()
    try:
        while True:
            query = {"limit": 100}
            if cursor:
                query["cursor"] = cursor
            page = _request_hosting_json(f"{APP_HOSTING_API_PATH}/{app_id}/versions?{urllib.parse.urlencode(query)}", method="GET")
            for record in page.get("items", []):
                if str(record.get("id")) == version_id:
                    return check(record)
            cursor = page.get("next_cursor")
            if not cursor or cursor in seen:
                break
            seen.add(cursor)
    except VersionError:
        raise
    except (RuntimeError, OSError, ValueError, TypeError, AttributeError) as exc:
        raise VersionError("VERSION_IDENTITY_UNVERIFIED", "无法确认目标云端版本，请检查登录态和版本记录") from exc
    raise VersionError("VERSION_IDENTITY_MISMATCH", "未找到对应的目标云端版本")


def cmd_version_preview(args: argparse.Namespace) -> None:
    project = Path(args.project_dir).expanduser().resolve()
    with _version_lock(project):
        app_id = _version_binding(project, args.app_id)
        commit = _version_commit(project, args.commit_id)
        rebuild = False
        try:
            manifest = _version_manifest(project, commit, args.entry)
            tree = _version_tree(project, commit)
            prefix = "" if manifest["resource_dir"] == "." else manifest["resource_dir"] + "/"
            # A saved delivery manifest is authoritative, including native HTML
            # projects that also carry package.json. Broken declared deliveries
            # are rejected by _zip_version rather than silently rebuilt.
            if ".web_builder/snapshot.json" not in tree:
                rebuild = any(prefix + name not in tree for name in manifest["files"])
                # Only infer a source SPA entry for legacy commits without a manifest.
                rebuild = rebuild or (prefix + "package.json" in tree and manifest["resource_dir"] in (".", "frontend"))
        except VersionError as exc:
            if exc.detail["code"] != "VERSION_ENTRY_NOT_FOUND":
                raise
            manifest, rebuild = None, True
        cache = project / ".web_builder" / "version-preview"
        if cache.is_symlink() or cache.resolve() != cache:
            raise VersionError("INVALID_PREVIEW_PATH", "历史预览缓存目录不能包含符号链接")
        # Upgrade repositories created before preview caches were introduced,
        # including cache hits, without initializing a repository or changing HEAD.
        _ensure_project_exclusions(project)
        destination = cache / commit
        if rebuild:
            try:
                saved = json.loads((destination / ".complete.json").read_text(encoding="utf-8"))
                if isinstance(saved, dict) and saved.get("commit_id") == commit and saved.get("rebuilt") is True:
                    manifest = saved["manifest"]
                    if manifest["resource_dir"] != "dist" or manifest["entry"] != "index.html":
                        raise ValueError()
                    if not isinstance(manifest["files"], list) or "index.html" not in manifest["files"]:
                        raise ValueError()
                    for name in manifest["files"]:
                        _version_rel(name)
                else:
                    manifest = None
            except (OSError, ValueError, KeyError, TypeError):
                manifest = None
            if manifest is None:
                manifest = {"schema_version": 1, "resource_dir": "dist", "entry": "index.html", "files": ["index.html"]}
        root = destination / manifest["resource_dir"]
        file = root / manifest["entry"]
        marker = destination / ".complete.json"
        if destination.is_symlink():
            raise VersionError("INVALID_PREVIEW_PATH", "历史预览缓存不能是符号链接")
        expected = {"commit_id": commit, "manifest": manifest}
        if rebuild:
            expected["rebuilt"] = True
        try:
            complete = not marker.is_symlink() and json.loads(marker.read_text(encoding="utf-8")) == expected and all((root / name).is_file() and not (root / name).is_symlink() and (root / name).resolve().is_relative_to(destination) for name in manifest["files"])
        except (OSError, ValueError):
            complete = False
        if not complete:
            if destination.exists():
                raise VersionError("PREVIEW_CACHE_INVALID", "历史预览缓存不完整，请关闭预览并清理该缓存后重试")
            staging = cache / ".staging"
            if staging.is_symlink():
                raise VersionError("INVALID_PREVIEW_PATH", "预览 staging 目录不能是符号链接")
            staging.mkdir(parents=True, exist_ok=True)
            # Keep the archive in the OS temp directory, where the managed
            # Python policy permits cleanup. The project-local staging tree
            # itself is atomically renamed, so success needs no local delete.
            with tempfile.TemporaryDirectory(prefix="lingxi-version-preview-") as temp:
                stage = Path(tempfile.mkdtemp(dir=staging))
                bundle = Path(temp) / "delivery.zip"
                try:
                    if rebuild:
                        manifest = _build_snapshot_preview(project, commit, stage)
                        expected["manifest"] = manifest
                        root = destination / manifest["resource_dir"]
                        file = root / manifest["entry"]
                    else:
                        stage_root = stage / manifest["resource_dir"]
                        stage_root.mkdir(parents=True, exist_ok=True)
                        _zip_version(project, commit, manifest, bundle)
                        with zipfile.ZipFile(bundle) as archive:
                            archive.extractall(stage_root)
                    (stage / ".complete.json").write_text(json.dumps(expected, ensure_ascii=False), encoding="utf-8")
                    os.replace(stage, destination)
                finally:
                    if stage.exists():
                        shutil.rmtree(stage, ignore_errors=True)
        os.utime(marker, None)
        _prune_version_previews(cache, {commit, *getattr(args, "protected_commit_ids", [])})
        result = {"mode": "historical", "app_id": app_id, "version_id": args.version_id, "commit_id": commit, "preview_root": str(root), "file_path": str(file), "entry": manifest["entry"]}
        if getattr(args, "version_no", None) is not None:
            result["version_no"] = args.version_no
    print(json.dumps(result, ensure_ascii=False))


def _prune_version_previews(cache: Path, protected: set[str]) -> None:
    entries = []
    for directory in cache.iterdir():
        marker = directory / ".complete.json"
        if directory.is_symlink() or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", directory.name) or not marker.is_file():
            continue
        size = sum(file.stat().st_size for file in directory.rglob("*") if file.is_file() and not file.is_symlink())
        entries.append((marker.stat().st_mtime_ns, directory, size))
    count, size = len(entries), sum(item[2] for item in entries)
    for _access, directory, amount in sorted(entries):
        if count <= 5 and size <= 200 * 1024 * 1024:
            break
        if directory.name not in protected:
            try:
                shutil.rmtree(directory)
            except PermissionError:
                # Managed Python may require recoverable deletion outside
                # the OS temp directory. Keep that policy for project caches.
                try:
                    from send2trash import send2trash
                    send2trash(str(directory))
                except (ImportError, OSError):
                    continue
            except OSError:
                continue
            count, size = count - 1, size - amount


def _restore_git(project: Path, index: Path, *args: str, input_text: str | None = None) -> subprocess.CompletedProcess:
    # Work only on a disposable index. A failed restore must leave HEAD and the
    # real staging area unchanged, including when Git restore partially succeeds.
    try:
        return _run_git(project, "--literal-pathspecs", *args, input_text=input_text,
                        env={**os.environ, "GIT_INDEX_FILE": str(index)})
    except RuntimeError as exc:
        raise OSError(str(exc)) from exc


def _restore_worktree(project: Path, index: Path, commit: str, names: list[str]) -> None:
    if names:
        # Git handles additions, updates and removals natively.
        # NUL-delimited literal paths avoid globs, quoting and argv limits.
        _restore_git(project, index, "restore", f"--source={commit}", "--worktree",
                     "--ignore-skip-worktree-bits",
                     "--pathspec-from-file=-", "--pathspec-file-nul",
                     input_text="\0".join(names) + "\0")


def _restore_existing_child(parent: Path, name: str) -> Path:
    desired = parent / name
    if desired.exists() and parent.is_dir():
        entries = list(parent.iterdir())
        exact = next((entry for entry in entries if entry.name == name), None)
        if exact is not None:
            return exact
        # Ask the actual filesystem whether this is an alias. Do not casefold
        # all paths: Linux and case-sensitive macOS volumes can hold both names.
        for entry in entries:
            try:
                if entry.samefile(desired):
                    return entry
            except FileNotFoundError:
                # An unrelated dangling symlink is not the requested file.
                continue
    return desired


def _restore_disk_name(project: Path, name: str) -> str:
    file = project
    for part in PurePosixPath(name).parts:
        file = _restore_existing_child(file, part)
    return file.relative_to(project).as_posix()


def _restore_path_case(project: Path, file: Path) -> None:
    parent = project
    for part in file.relative_to(project).parts:
        existing = _restore_existing_child(parent, part)
        desired = parent / part
        if existing.name != part:
            # A two-step rename reliably changes spelling on Windows/macOS,
            # including nonempty directories containing preserved local files.
            temporary = parent / f".lingxi-restore-case-{uuid.uuid4().hex}"
            existing.rename(temporary)
            try:
                temporary.rename(desired)
            except OSError:
                try:
                    temporary.rename(existing)
                except OSError as exc:
                    raise VersionError("RESTORE_ROLLBACK_FAILED", "大小写重命名失败且未能回滚，请检查项目文件") from exc
                raise
        parent = desired


def _restore_version_tree(project: Path, commit: str) -> list[str]:
    if _run_git(project, "status", "--porcelain", "--untracked-files=all").stdout:
        raise VersionError("WORKTREE_DIRTY", "工作区有未提交修改，暂不能恢复")
    head = _run_git(project, "rev-parse", "HEAD").stdout.strip()
    if commit == head:
        raise VersionError("ALREADY_CURRENT_VERSION", "目标已经是当前版本")
    current = _version_tree(project, head)
    target = _version_tree(project, commit)
    # 项目云端身份及运行时内容不参与历史恢复。
    def managed(name):
        return (name != ".web_builder/project.json" and not _deployment_skip(Path(name))) or name in (".web_builder/plan.md", ".web_builder/snapshot.json")
    current = {name: mode for name, mode in current.items() if managed(name)}
    target = {name: mode for name, mode in target.items() if managed(name)}
    current_disk = {_restore_disk_name(project, name) for name in current}

    def is_tracked(file):
        return _restore_disk_name(project, file.relative_to(project).as_posix()) in current_disk

    for name in target:
        file = project / name
        for parent in file.parents:
            if parent == project:
                break
            if parent.is_symlink():
                raise VersionError("RESTORE_PATH_CONFLICT", "目标目录包含符号链接")
            if parent.is_file() and not is_tracked(parent):
                raise VersionError("RESTORE_PATH_CONFLICT", "目标路径被本地文件占用")
        if file.is_symlink() or (file.is_file() and not is_tracked(file)):
            raise VersionError("RESTORE_PATH_CONFLICT", "目标路径存在未纳入快照的本地文件")
        if file.is_dir() and any(p.is_symlink() or (p.is_file() and not is_tracked(p)) for p in file.rglob("*")):
            raise VersionError("RESTORE_PATH_CONFLICT", "目标路径存在本地目录内容，不能覆盖")
    with tempfile.TemporaryDirectory(prefix="lingxi-restore-") as temp:
        backup, index = Path(temp) / "backup", Path(temp) / "index"
        for name in current:
            file = backup / name
            file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(project / name, file)
        try:
            _restore_git(project, index, "read-tree", head)
            obsolete = sorted(current.keys() - target.keys())
            if obsolete:
                # Remove obsolete leaf paths against an empty Git tree first:
                # they may otherwise conflict with a target file/directory swap.
                empty_tree = _restore_git(project, index, "mktree", input_text="").stdout.strip()
                _restore_worktree(project, index, empty_tree, obsolete)
            for name in target:
                _restore_path_case(project, project / name)
            _restore_worktree(project, index, commit, sorted(target))
        except OSError as exc:
            # 写入失败时尽力恢复原文件；不移动 HEAD，不丢弃现有提交。
            try:
                # Seed target-only paths so Git removes files written before a
                # failure. Restore the original spelling before worktree edits.
                _restore_git(project, index, "read-tree", commit)
                added = sorted(name for name in target.keys() - current.keys() if (project / name).is_file())
                if added:
                    empty_tree = _restore_git(project, index, "mktree", input_text="").stdout.strip()
                    _restore_worktree(project, index, empty_tree, added)
                for name in current:
                    _restore_path_case(project, project / name)
                _restore_worktree(project, index, head, sorted(current))
                # Preserve original worktree bytes and metadata (e.g. CRLF or
                # filters) rather than relying only on Git's checkout output.
                for name in current:
                    file = project / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(backup / name, file)
            except OSError as rollback_error:
                raise VersionError("RESTORE_ROLLBACK_FAILED", "恢复写入失败，原工作区未完整回滚，请检查项目文件") from rollback_error
            raise VersionError("RESTORE_WRITE_FAILED", "恢复写入失败，已还原原工作区") from exc
    return list(target)


def cmd_version_restore(args: argparse.Namespace) -> None:
    project = Path(args.project_dir).expanduser().resolve()
    with _version_lock(project):
        app_id = _version_binding(project, args.app_id)
        commit = _version_commit(project, args.commit_id)
        receipt = _verify_version_identity(project, app_id, args.version_id, commit, args.version_no)
        manifest = _version_manifest(project, commit, args.entry)
        old_head = _run_git(project, "rev-parse", "HEAD").stdout.strip()
        retry = getattr(args, "retry_commit_id", None)
        restored_paths = None
        message = ""
        if not retry:
            tags = _run_git(project, "tag", "--points-at", old_head, "--list", "lingxi/v*").stdout.splitlines()
            numbers = [int(match.group(1)) for tag in tags if (match := re.fullmatch(r"lingxi/v([1-9][0-9]*)", tag))]
            source = f"V{max(numbers)}" if numbers else "当前版本"
            target = f"V{receipt['version_no']}"
            message = f"从 {source} 恢复至 {target} 的内容"
            restored_paths = _restore_version_tree(project, commit)
        else:
            retry = _version_commit(project, retry)
            if _run_git(project, "rev-parse", "HEAD").stdout.strip() != retry:
                raise VersionError("RESTORE_HEAD_CHANGED", "本地已继续修改，请勿重试旧恢复操作")
            changes = _run_git(project, "diff", "--name-only", "-z", commit, retry, "--").stdout.split("\x00")
            if any(name and name not in (".web_builder/snapshot.json", ".web_builder/project.json") for name in changes):
                raise VersionError("RESTORE_HEAD_CHANGED", "重试 commit 与目标恢复内容不一致")
        create = argparse.Namespace(project_dir=str(project), app_id=app_id, resource_dir=manifest["resource_dir"], entry=manifest["entry"], message=message, commit_id=retry, snapshot_manifest=manifest, restore_paths=restored_paths)
        try:
            result = _create_version(create, project)
        except VersionError as exc:
            exc.detail["local_restored"] = True
            raise
        except RuntimeError as exc:
            head = _run_git(project, "rev-parse", "HEAD").stdout.strip()
            raise VersionError("RESTORE_COMMIT_FAILED", "本地文件已恢复，创建版本失败，请检查工作区", local_restored=True, commit_id=head if head != old_head else "") from exc
        result["restored_from_commit_id"] = commit
    print(json.dumps(result, ensure_ascii=False))


PREVIEW_DIR = Path(tempfile.gettempdir()) / "lingxi-web-builder-previews"


def _preview_meta_path(preview_id: str) -> Path:
    return PREVIEW_DIR / f"{preview_id}.json"


def _kill_pid(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=False)
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


class _PreviewHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, directory=None, **kwargs):
        self._server_state = kwargs.pop("server_state")
        super().__init__(*args, directory=str(directory), **kwargs)

    def _touch(self):
        self._server_state["last_request"] = time.monotonic()

    def send_head(self):
        self._touch()
        path = Path(self.translate_path(self.path.split("?", 1)[0]))
        if not path.exists() and not Path(self.path.split("?", 1)[0]).suffix:
            path = Path(self.directory) / "index.html"
            self.path = "/index.html"
        return super().send_head()

    def log_message(self, fmt, *args):
        return


def _serve_preview(
    root: Path,
    port: int,
    idle_timeout: int,
    max_lifetime: int,
    *,
    preview_id: str | None = None,
    announce: bool = False,
) -> None:
    state = {"last_request": time.monotonic()}
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", port),
        lambda *handler_args: _PreviewHandler(*handler_args, directory=root, server_state=state),
    )
    server.daemon_threads = True
    actual_port = int(server.server_address[1])
    if announce:
        print(f"url: http://localhost:{actual_port}/", flush=True)
        print(f"root: {root}", flush=True)
    started = time.monotonic()
    stop = threading.Event()

    def watchdog():
        while not stop.wait(1):
            now = time.monotonic()
            if now - started >= max_lifetime or now - state["last_request"] >= idle_timeout:
                server.shutdown()
                return

    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        stop.set()
        server.server_close()
        if preview_id:
            _preview_meta_path(preview_id).unlink(missing_ok=True)


def _run_preview_server(args: argparse.Namespace) -> None:
    _serve_preview(
        Path(args.root).resolve(),
        args.port,
        args.idle_timeout,
        args.max_lifetime,
        preview_id=args.preview_id,
    )


def _reap_preview_metadata() -> None:
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    for meta in PREVIEW_DIR.glob("*.json"):
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            pid = int(data.get("pid", 0))
            os.kill(pid, 0)
        except (FileNotFoundError, ProcessLookupError, ValueError, OSError, json.JSONDecodeError):
            meta.unlink(missing_ok=True)


def cmd_preview(args: argparse.Namespace) -> None:
    _reap_preview_metadata()
    if args.preview_action == "serve":
        project = Path(args.project_dir).resolve()
        root = Path(args.root).resolve() if args.root else project
        if not root.is_dir():
            raise RuntimeError(f"预览目录不存在: {root}")
        _serve_preview(
            root,
            args.port,
            args.idle_timeout,
            args.max_lifetime,
            announce=True,
        )
        return
    if args.preview_action == "start":
        project = Path(args.project_dir).resolve()
        root = Path(args.root).resolve() if args.root else project
        if not root.is_dir():
            raise RuntimeError(f"预览目录不存在: {root}")
        port = args.port or _get_free_port()
        preview_id = uuid.uuid4().hex[:16]
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        meta_path = _preview_meta_path(preview_id)
        command = [
            sys.executable, str(Path(__file__).resolve()), "preview-server",
            "--root", str(root), "--port", str(port), "--preview-id", preview_id,
            "--idle-timeout", str(args.idle_timeout), "--max-lifetime", str(args.max_lifetime),
        ]
        kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        process = subprocess.Popen(command, **kwargs)
        meta_path.write_text(json.dumps({
            "preview_id": preview_id, "pid": process.pid, "port": port,
            "project_path": str(project), "root": str(root), "started_at": time.time(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    print(f"preview_id: {preview_id}")
                    print(f"url: http://localhost:{port}/")
                    print(f"root: {root}")
                    return
            time.sleep(0.1)
        _kill_pid(process.pid)
        meta_path.unlink(missing_ok=True)
        raise RuntimeError("临时预览服务启动超时")
    if args.preview_action == "stop":
        meta_path = _preview_meta_path(args.preview_id)
        if not meta_path.exists():
            print(f"preview_id 不存在或已结束: {args.preview_id}")
            return
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        _kill_pid(int(data.get("pid", 0)))
        meta_path.unlink(missing_ok=True)
        print(f"已停止预览服务: {args.preview_id}")
        return
    if args.preview_action == "cleanup":
        project = str(Path(args.project_dir).resolve())
        for meta_path in PREVIEW_DIR.glob("*.json"):
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                meta_path.unlink(missing_ok=True)
                continue
            if data.get("project_path") == project:
                _kill_pid(int(data.get("pid", 0)))
                meta_path.unlink(missing_ok=True)
        print(f"已清理项目预览服务: {project}")


def _add_preview_parsers(sub):
    p_preview = sub.add_parser("preview", help="启动可自动回收的临时 HTTP 预览服务")
    preview_sub = p_preview.add_subparsers(dest="preview_action", required=True)
    p_preview_serve = preview_sub.add_parser("serve", help="以前台阻塞方式运行 localhost 服务")
    p_preview_serve.add_argument("project_dir")
    p_preview_serve.add_argument("--root", help="服务目录，默认项目根目录")
    p_preview_serve.add_argument("--port", type=int, default=0)
    p_preview_serve.add_argument("--idle-timeout", type=int, default=120)
    p_preview_serve.add_argument("--max-lifetime", type=int, default=900)
    p_preview_start = preview_sub.add_parser("start", help="启动临时 localhost 服务")
    p_preview_start.add_argument("project_dir")
    p_preview_start.add_argument("--root", help="服务目录，默认项目根目录")
    p_preview_start.add_argument("--port", type=int, default=0)
    p_preview_start.add_argument("--idle-timeout", type=int, default=120)
    p_preview_start.add_argument("--max-lifetime", type=int, default=900)
    p_preview_stop = preview_sub.add_parser("stop", help="停止临时预览服务")
    p_preview_stop.add_argument("preview_id")
    p_preview_cleanup = preview_sub.add_parser("cleanup", help="清理项目残留预览服务")
    p_preview_cleanup.add_argument("project_dir")
    p_server = sub.add_parser("preview-server", help=argparse.SUPPRESS)
    p_server.add_argument("--root", required=True)
    p_server.add_argument("--port", type=int, required=True)
    p_server.add_argument("--preview-id", required=True)
    p_server.add_argument("--idle-timeout", type=int, required=True)
    p_server.add_argument("--max-lifetime", type=int, required=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_builder_cli.py",
        description="Web Builder 常用操作封装",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_install = sub.add_parser("install", help="安装 npm 依赖")
    p_install.add_argument("project_dir", help="项目根目录")

    p_build = sub.add_parser("build", help="构建项目")
    p_build.add_argument("project_dir", help="项目根目录")

    p_start = sub.add_parser("start", help="启动 Vite 开发服务器")
    p_start.add_argument("project_dir", help="Vite 项目根目录")
    p_start.add_argument("--port", type=int, default=0, help="端口（默认随机）")

    sub.add_parser("git-path", help="探测并返回可用 Git 的绝对路径")

    p_create_app = sub.add_parser("create-app", aliases=["create_app"], help="创建云端静态应用")
    p_create_app.add_argument("project_dir", help="项目根目录")
    p_create_app.add_argument("--name", required=True, help="应用名称")
    p_create_app.add_argument("--session-id", help="关联会话；默认使用当前 SESSION_ID")

    p_open = sub.add_parser("open", help="在 IAB 中打开带 App ID 的应用标签，返回验证用 TargetId")
    p_open.add_argument("--url", required=True, help="最终入口 URL")
    p_open.add_argument("--app-id", required=True, help="create-app 返回的真实 App ID")

    p_create_version = sub.add_parser("create-version", aliases=["create_version"], help="提交 Git 快照并创建云端 Version")
    p_create_version.add_argument("project_dir", help="项目根目录")
    p_create_version.add_argument("--app-id", help="可选；必须与项目绑定的 App ID 一致")
    p_create_version.add_argument("--resource-dir", help="静态产物目录；默认优先使用 dist，否则使用项目根目录")
    p_create_version.add_argument("--entry", default="index.html", help="产物目录内的入口 HTML")
    p_create_version.add_argument("--message", required=True, help="本次修改摘要，同时作为 Git commit message")
    p_create_version.add_argument("--commit-id", help="重试上传指定快照，不读取或提交当前工作区")

    p_list_versions = sub.add_parser("list-versions", aliases=["list_versions"], help="查询云端版本列表")
    p_list_versions.add_argument("--app-id", required=True)
    p_list_versions.add_argument("--limit", type=int, default=20, help="每页条数，范围 1–100")
    p_list_versions.add_argument("--cursor", help="原样传入上一页返回的 next_cursor")

    p_get_local_version = sub.add_parser("get-local-version", help="读取 Git 标签中的版本信息，默认当前 HEAD")
    p_get_local_version.add_argument("project_dir", help="项目根目录")
    p_get_local_version.add_argument("--version-no", type=int, help="指定历史版本号；省略时查询当前 HEAD")

    p_get_app = sub.add_parser("get-app", help="查询已有云端 App，不修改本地绑定")
    p_get_app.add_argument("--app-id", required=True)

    p_get_publish = sub.add_parser("get-publish", aliases=["get_publish"], help="查询发布状态与最新版本")
    p_get_publish.add_argument("--app-id", required=True)

    p_publish = sub.add_parser("publish", help="发布应用的指定版本，服务端仅接受最新版本")
    p_publish.add_argument("--app-id", required=True)
    p_publish.add_argument("--version-id", required=True)

    p_unpublish = sub.add_parser("unpublish", help="取消发布，保留 App 和历史版本")
    p_unpublish.add_argument("--app-id", required=True)

    p_current = sub.add_parser("current-preview", help="预览当前项目，缺少产物时自动构建")
    p_current.add_argument("project_dir")
    p_current.add_argument("--app-id")
    p_current.add_argument("--file-path")
    p_current.add_argument("--entry")

    for name, help_text in (("version-preview", "导出 Git 历史版本供 file:// 预览"), ("version-restore", "恢复 Git 历史版本并创建新的云端 Version")):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("project_dir")
        command.add_argument("--app-id", required=True)
        command.add_argument("--commit-id", required=True)
        command.add_argument("--version-id", required=True)
        command.add_argument("--entry", help="旧快照的自定义入口；新快照使用 commit 内的交付清单")
        command.add_argument("--version-no", type=int, help="可选；提供时必须与目标版本一致")
        if name == "version-preview":
            command.add_argument("--protected-commit-ids", nargs="*", default=[], help="客户端当前打开的预览，不参与缓存清理")
        else:
            command.add_argument("--retry-commit-id", help="上传失败后重试的本地恢复 commit")

    p_staticize = sub.add_parser(
        "staticize", help="构建为可离线预览的静态产物"
    )
    p_staticize.add_argument("project_dir", help="项目根目录")
    p_staticize.add_argument("--out", help="兼容参数；仅允许显式指定项目目录/dist")
    p_staticize.add_argument("--zip", help="同时输出静态产物 zip")

    p_pkg = sub.add_parser("package", help="打包项目为 zip 文件交付")
    p_pkg.add_argument("project_dir", help="项目根目录")
    p_pkg.add_argument("-o", "--output", required=True, help="输出 zip 文件路径")
    p_pkg.add_argument("--include-node-modules", action="store_true",
                       help="包含 node_modules（默认排除）")

    _add_preview_parsers(sub)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    commands = {
        "install": cmd_install,
        "build": cmd_build,
        "start": cmd_start,
        "git-path": cmd_git_path,
        "create-app": cmd_create_app,
        "create_app": cmd_create_app,
        "open": cmd_open,
        "create-version": cmd_create_version,
        "create_version": cmd_create_version,
        "list-versions": cmd_list_versions,
        "list_versions": cmd_list_versions,
        "get-local-version": cmd_get_local_version,
        "get-app": cmd_get_app,
        "get-publish": cmd_get_publish,
        "get_publish": cmd_get_publish,
        "publish": cmd_publish,
        "unpublish": cmd_unpublish,
        "current-preview": cmd_current_preview,
        "version-preview": cmd_version_preview,
        "version-restore": cmd_version_restore,
        "staticize": cmd_staticize,
        "package": cmd_package,
        "preview": cmd_preview,
        "preview-server": _run_preview_server,
    }
    try:
        commands[args.command](args)
    except VersionError as exc:
        print(json.dumps({"error": exc.detail}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from None
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
