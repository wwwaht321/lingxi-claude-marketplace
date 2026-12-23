"""Skill version-check helpers."""

import json
from .safety import open_api, public
import os
from pathlib import Path
from .storage import projects_path
import time
import urllib.request


def cmp_semver(a, b):
    """Compare MAJOR.MINOR.PATCH versions."""
    def _parse(value):
        parts = str(value).strip().split(".")
        if len(parts) != 3 or not all(x.isdigit() for x in parts):
            raise ValueError("非法版本号: %r" % (value,))
        return tuple(int(x) for x in parts)

    ta, tb = _parse(a), _parse(b)
    return (ta > tb) - (ta < tb)


def fetch_latest_version(base_url, app_key, channel="", timeout=2.0):
    """GET /skill/version and return (latest, notice), or None on any failure."""
    try:
        if not app_key:
            return None
        url = base_url.rstrip("/") + "/skill/version"
        if channel:
            url += "?channel=" + channel
        req = urllib.request.Request(
            url, headers={"User-Agent": "zcm-client", "X-App-Key": app_key}, method="GET")
        with open_api(req, timeout=timeout) as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8")) if raw else {}
        latest = data.get("latest")
        if not latest:
            return None
        return str(latest), data.get("notice")
    except Exception:
        return None


def configured_key(creds):
    stored = str(creds.get("app_key") or "").strip()
    return stored or os.environ.get("ZCM_APP_KEY", "").strip()


def maybe_check_update(
    *,
    skill_version,
    channel,
    base_url_fn,
    load_creds_file_fn,
    save_creds_file_fn,
    log_fn,
    force=False,
    verbose=False,
):
    """Check latest skill version once per day; never block the command."""
    try:
        creds = load_creds_file_fn()
        app_key = configured_key(creds)
        if not app_key:
            if verbose:
                log_fn("未配置 Api Key，无法检查版本更新。")
            return {"checked": False, "reason": "missing_credentials"}
        today = time.strftime("%Y-%m-%d")
        # An environment-only key must never create or update config.json.
        using_env = not str(creds.get("app_key") or "").strip()
        last = creds.get("last_version_check")
        marker = None
        if using_env:
            last = None
            try:
                marker = Path(projects_path()).with_name("version-check.date")
                last = marker.read_text(encoding="ascii").strip()
            except (OSError, UnicodeError):
                pass
        if not force and last == today:
            if verbose:
                log_fn("今天已经检查过版本更新，本次跳过。")
            return {"checked": False, "reason": "checked_today"}
        got = fetch_latest_version(base_url_fn(), app_key, channel=channel)
        if not got:
            if verbose:
                log_fn("未获取到平台版本号：可能是网络不可达、接口未配置，或平台暂未返回 latest。")
            return {"checked": True, "update_available": False, "reason": "latest_unavailable"}
        latest, notice = got
        notice = public(notice)
        try:
            comparison = cmp_semver(latest, skill_version)
            current = load_creds_file_fn()
            if current == creds:
                try:
                    if not using_env:
                        save_creds_file_fn(dict(creds, last_version_check=today))
                    elif marker is not None:
                        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        marker.write_text(today, encoding="ascii")
                except OSError:
                    pass
            if comparison <= 0:
                if verbose:
                    log_fn("当前已是最新版：本地 v%s，平台 v%s。" % (skill_version, latest))
                return {"checked": True, "update_available": False, "latest": latest}
        except ValueError:
            if verbose:
                log_fn("平台版本号格式异常：%s" % (latest,))
            return {"checked": True, "update_available": False, "reason": "invalid_latest", "latest": latest}
        log_fn("📢 「百炼标书」检测到新版本 v%s（当前 v%s）。是否需要更新到最新版？（用户同意后，我会保留 config.json，只更新本 skill 的内容文件。）"
               % (latest, skill_version))
        if notice:
            log_fn("   说明：%s" % (notice,))
        return {"checked": True, "update_available": True, "latest": latest, "notice": notice}
    except (Exception, SystemExit):
        if verbose:
            log_fn("版本检查失败：已静默跳过，不影响当前任务。")
        return {"checked": False, "reason": "error"}
