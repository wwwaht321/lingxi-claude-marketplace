#!/usr/bin/env python3
"""Thin wrapper for the lbo-cli xlsx renderer.

Resolution order:
  1. LBO_CLI_PATH
  2. skills/xlsx/bin/lbo-cli-<os>-<arch> (or lbo-cli)
  3. <repo>/tools/lbo-cli/bin/lbo-cli-<os>-<arch>
  4. user cache: LBO_CLI_CACHE_DIR, ~/Library/Caches/lingxi/lbo-cli (macOS),
     %LOCALAPPDATA%/lingxi/lbo-cli (Windows), or ~/.cache/lingxi/lbo-cli (Linux)
  5. download from the built-in KS3 base, or LBO_CLI_DOWNLOAD_URL /
     LBO_CLI_DOWNLOAD_BASE when set. The default URL is
     https://solution.ks3-cn-beijing.ksyuncs.com/tools/xlsx/lbo-cli-<os>-<arch>.

Usage:
  python lbo_cli.py render input.xlsx --outdir preview
  python lbo_cli.py render input.xlsx --options-file options.json
  python lbo_cli.py capabilities
  python lbo_cli.py path
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

VERSION = "0.3.3"
DEFAULT_FEATURES = "basic,condfmt,images,theme"
BUNDLED_NAME = "lbo-cli"
DOWNLOAD_URL_ENV = "LBO_CLI_DOWNLOAD_URL"
DOWNLOAD_BASE_ENV = "LBO_CLI_DOWNLOAD_BASE"
VERSION_ENV = "LBO_CLI_VERSION"
PATH_ENV = "LBO_CLI_PATH"
CACHE_ENV = "LBO_CLI_CACHE_DIR"
REQUIRE_SIGNATURE_ENV = "LBO_CLI_REQUIRE_SIGNATURE"
DEFAULT_DOWNLOAD_BASE = "https://solution.ks3-cn-beijing.ksyuncs.com/tools/xlsx"


class LboError(RuntimeError):
    pass


CA_CANDIDATES = (
    "/etc/ssl/cert.pem",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/certs/ca-certificates.crt",
    "/opt/homebrew/etc/openssl@3/cert.pem",
    "/usr/local/etc/openssl@3/cert.pem",
)


def _open_url(url: str, timeout: int):
    try:
        return urllib.request.urlopen(url, timeout=timeout)
    except urllib.error.URLError as exc:
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            raise
        for cafile in CA_CANDIDATES:
            if os.path.isfile(cafile):
                context = ssl.create_default_context(cafile=cafile)
                return urllib.request.urlopen(url, timeout=timeout, context=context)
        raise


def _os_name() -> str:
    system = platform.system().lower()
    return {"darwin": "darwin", "windows": "windows", "linux": "linux"}.get(system, system)


def _arch() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return machine


def _exe_name() -> str:
    return BUNDLED_NAME + (".exe" if _os_name() == "windows" else "")


def _skill_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _repo_root() -> Path:
    return _skill_root().parent.parent


def _candidate_paths() -> list[Path]:
    os_name, arch = _os_name(), _arch()
    candidates: list[Path] = []
    configured = (os.environ.get(PATH_ENV) or "").strip()
    if configured:
        candidates.append(Path(configured).expanduser())
    suffix = ".exe" if os_name == "windows" else ""
    skill_bin = _skill_root() / "bin"
    candidates.append(skill_bin / f"{BUNDLED_NAME}-{os_name}-{arch}{suffix}")
    candidates.append(skill_bin / _exe_name())
    repo_bin = _repo_root() / "tools" / "lbo-cli" / "bin"
    candidates.append(repo_bin / f"{BUNDLED_NAME}-{os_name}-{arch}{suffix}")
    candidates.append(repo_bin / _exe_name())
    return candidates


def _cache_root() -> Path:
    configured = (os.environ.get(CACHE_ENV) or "").strip()
    if configured:
        return Path(configured).expanduser()
    system = _os_name()
    if system == "windows":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    elif system == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    return base / "lingxi" / "lbo-cli"


def _cache_roots() -> list[Path]:
    return [
        _cache_root(),
        Path(tempfile.gettempdir()) / "lingxi" / "lbo-cli",
    ]


def _writable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.touch()
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _pick_cache_dir(version: str) -> Path:
    for root in _cache_roots():
        candidate = root / version
        if _writable_dir(candidate):
            return candidate
    raise LboError("no writable cache directory for lbo-cli")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sidecar(path: Path) -> Path:
    return Path(str(path) + ".sha256")


def _verify_cached(path: Path) -> None:
    side = _sidecar(path)
    if not side.is_file():
        raise LboError(f"cached binary has no checksum: {side}; remove the cache and retry")
    expected = side.read_text(encoding="utf-8").strip().split()
    if not expected or not re.fullmatch(r"[0-9a-fA-F]{64}", expected[0]):
        raise LboError(f"invalid checksum file: {side}")
    actual = _sha256_file(path)
    if actual.lower() != expected[0].lower():
        raise LboError(f"cached binary checksum mismatch: {path}; remove the cache and retry")


def _download(url: str, version: str) -> Path:
    dest_dir = _pick_cache_dir(version)
    dest = dest_dir / _exe_name()
    if dest.is_file():
        return dest

    fd, tmp_name = tempfile.mkstemp(prefix="lbo-cli-", suffix=".tmp", dir=str(dest_dir))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with _open_url(url, 60) as response, tmp.open("wb") as output:
            shutil.copyfileobj(response, output)
        if tmp.stat().st_size == 0:
            raise LboError("download produced an empty file")
        expected = _fetch_sha256(url + ".sha256")
        digest = _sha256_file(tmp)
        if digest.lower() != expected.lower():
            raise LboError("sha256 mismatch")
        if _env_bool(REQUIRE_SIGNATURE_ENV):
            _verify_signature(tmp)
        os.replace(tmp, dest)
        dest.chmod(0o755)
        _sidecar(dest).write_text(expected + "\n", encoding="utf-8")
        return dest
    finally:
        tmp.unlink(missing_ok=True)


def _fetch_sha256(url: str) -> str:
    try:
        with _open_url(url, 15) as response:
            data = response.read().decode("utf-8").strip().split()
    except Exception as exc:
        raise LboError(f"cannot fetch checksum {url}: {exc}") from exc
    if not data or not re.fullmatch(r"[0-9a-fA-F]{64}", data[0]):
        raise LboError(f"invalid checksum from {url}")
    return data[0].lower()


def _download_urls() -> list[str]:
    direct = (os.environ.get(DOWNLOAD_URL_ENV) or "").strip()
    if direct:
        return [direct]
    base = (os.environ.get(DOWNLOAD_BASE_ENV) or DEFAULT_DOWNLOAD_BASE).strip().rstrip("/")
    suffix = ".exe" if _os_name() == "windows" else ""
    return [f"{base}/{BUNDLED_NAME}-{_os_name()}-{_arch()}{suffix}"]


def _download_version() -> str:
    return (os.environ.get(VERSION_ENV) or VERSION).strip()


def _env_bool(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes")


def _verify_signature(path: Path) -> None:
    system = _os_name()
    if system == "darwin":
        result = subprocess.run(
            ["codesign", "--verify", "--strict", str(path)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise LboError("codesign verification failed: " + (result.stderr or "").strip())
    elif system == "windows":
        script = f"(Get-AuthenticodeSignature '{path}').Status"
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
        )
        if "Valid" not in (result.stdout or ""):
            raise LboError("Authenticode verification failed")


def resolve_cli(download: bool = True) -> Path:
    for candidate in _candidate_paths():
        if candidate.is_file():
            return candidate
    for root in _cache_roots():
        try:
            candidate = root / _download_version() / _exe_name()
            if candidate.is_file():
                _verify_cached(candidate)
                return candidate
        except OSError:
            continue
    if not download:
        raise LboError("lbo-cli binary is not installed yet; run render to download it")
    urls = _download_urls()
    if urls:
        return _download(urls[0], _download_version())
    raise LboError(
        "lbo-cli not found; set LBO_CLI_PATH, or place it in skills/xlsx/bin/"
    )


def _run(cli: Path, args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(cli), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def cmd_path(_: argparse.Namespace) -> int:
    print(resolve_cli())
    return 0


def cmd_capabilities(_: argparse.Namespace) -> int:
    result: dict[str, Any] = {
        "success": False,
        "data": {
            "version": VERSION,
            "input": ["xlsx"],
            "output": ["png"],
            "features": ["basic", "condfmt", "images", "theme", "charts"],
            "page_modes": ["single", "chunk"],
            "commands": ["render", "capabilities", "path"],
            "binary_available": False,
        },
    }
    try:
        cli = resolve_cli(download=False)
        proc = _run(cli, ["--version"], 10)
        result["success"] = True
        result["data"]["binary_available"] = True
        result["data"]["binary"] = proc.stdout.strip() or str(cli)
    except Exception as exc:
        result["error"] = str(exc)
        result["data"]["binary_error"] = str(exc)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["success"] else 1


def cmd_render(args: argparse.Namespace) -> int:
    options: dict[str, Any] = {}
    if args.options_file:
        options = json.loads(Path(args.options_file).read_text(encoding="utf-8"))
    if args.scale is not None:
        options["Scale"] = {"type": "double", "value": str(args.scale)}
    if args.sheets:
        options["Sheets"] = {"type": "string", "value": args.sheets}
    if args.page_mode:
        options["PageMode"] = {"type": "string", "value": args.page_mode}
    if args.chunk_rows is not None:
        options["ChunkRows"] = {"type": "long", "value": str(args.chunk_rows)}
    if args.features is not None:
        options["Features"] = {"type": "string", "value": args.features}
    elif "Features" not in options:
        options["Features"] = {"type": "string", "value": DEFAULT_FEATURES}
    if args.json_path:
        options["Json"] = {"type": "string", "value": args.json_path}

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="lbo-options-", suffix=".json")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        tmp.write_text(json.dumps(options, ensure_ascii=False), encoding="utf-8")
        cli = resolve_cli()
        proc = _run(
            cli,
            ["--headless", "--file", str(tmp), "--outdir", str(outdir), args.input],
            args.timeout,
        )
    finally:
        tmp.unlink(missing_ok=True)

    json_option = (options.get("Json") or {}).get("value")
    manifest_path = Path(json_option) if json_option else outdir / "preview.json"
    manifest: Any = None
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if proc.returncode != 0:
        print(
            json.dumps(
                {
                    "success": False,
                    "error": (proc.stderr or proc.stdout or "").strip() or f"lbo-cli exit {proc.returncode}",
                    "exit_code": proc.returncode,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    images = [
        str(outdir / chunk["file"])
        for sheet in (manifest or {}).get("sheets", [])
        for chunk in sheet.get("chunks", [])
    ]
    print(
        json.dumps(
            {
                "success": True,
                "data": {
                    "manifest": str(manifest_path) if manifest is not None else None,
                    "images": images,
                    "sheets": (manifest or {}).get("sheets", []),
                },
                "message": proc.stdout.strip(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lbo_cli.py", description="lbo-cli wrapper")
    sub = parser.add_subparsers(dest="command", required=True)

    render = sub.add_parser("render", help="render xlsx to PNG")
    render.add_argument("input")
    render.add_argument("--outdir", default="preview")
    render.add_argument("--options-file")
    render.add_argument("--scale", type=float)
    render.add_argument("--sheets")
    render.add_argument("--page-mode", choices=("single", "chunk"))
    render.add_argument("--chunk-rows", type=int)
    render.add_argument("--features")
    render.add_argument("--json-path", dest="json_path")
    render.add_argument("--timeout", type=int, default=180)
    render.set_defaults(func=cmd_render)

    caps = sub.add_parser("capabilities", help="print supported capabilities")
    caps.set_defaults(func=cmd_capabilities)

    path_cmd = sub.add_parser("path", help="print resolved lbo-cli path")
    path_cmd.set_defaults(func=cmd_path)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return args.func(args)
    except LboError as exc:
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    except subprocess.TimeoutExpired:
        print(json.dumps({"success": False, "error": "lbo-cli timed out"}, ensure_ascii=False, indent=2))
        return 1
    except Exception as exc:
        print(json.dumps({"success": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
