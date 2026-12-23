"""Stage per-pet edits, serialize writers, preserve backups and roll back failures."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid
from types import SimpleNamespace
import argparse
import sys

from bootstrap import default_environment_dir
from pipeline_lock import RunLock

_ACTIVE = ContextVar("pet_transaction", default=None)


def transaction_storage(user):
    key = hashlib.sha256(os.path.normcase(str(Path(user).resolve())).encode()).hexdigest()
    override = os.environ.get("LINGXI_PET_TRANSACTION_DIR", "").strip()
    base = Path(override).expanduser() if override else default_environment_dir().parents[1] / "transactions"
    return base.resolve() / key


def history_root(user):
    return transaction_storage(user) / "history"


def transaction_info(info):
    active = _ACTIVE.get()
    if not active:
        return info
    user, stage = active
    result = dict(info)
    for key, value in result.items():
        if isinstance(value, (str, Path)):
            try:
                relative = Path(value).resolve().relative_to(user)
            except ValueError:
                continue
            result[key] = str(stage / relative)
    return result


def atomic_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    temporary.write_bytes(data)
    # A successful replace consumes the temporary name.  Do not issue an
    # unconditional unlink: restricted hosts can reject even a no-op cleanup.
    # A failed replace leaves an inspectable, uniquely named recovery file.
    os.replace(temporary, path)


def retire_path(path, archive_root, relative=None):
    """Remove a file from its live location by recoverably moving it aside."""
    path = Path(path)
    if not path.exists():
        return None
    relative = Path(relative) if relative is not None else Path(path.name)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("归档路径非法：" + str(relative))
    target = Path(archive_root) / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target = target.with_name(target.name + f".{uuid.uuid4().hex}.retired")
    os.replace(path, target)
    return target


def _files(root):
    result = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("事务目录不支持符号链接：" + str(path))
        if path.is_file():
            result[path.relative_to(root)] = path.read_bytes()
    return result


def _restore_paths(value, stage, user):
    if isinstance(value, str):
        return value.replace(str(stage), str(user))
    if isinstance(value, dict):
        return {key: _restore_paths(item, stage, user) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore_paths(item, stage, user) for item in value]
    return value


@contextmanager
def staged_directory(user):
    user = Path(user).resolve()
    user.mkdir(parents=True, exist_ok=True)
    active = _ACTIVE.get()
    if active:
        if active[0] != user:
            raise ValueError("一次事务不能修改不同宠物")
        yield SimpleNamespace(stage=active[1], backupPath=None)
        return
    storage = transaction_storage(user)
    with RunLock(storage):
        before = _files(user)
        staging = storage / "staging"
        staging.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="edit-", dir=staging))
        stage = directory / "user"
        try:
            shutil.copytree(user, stage)
            session = SimpleNamespace(stage=stage, backupPath=None, cleanupPath=str(directory), cleanupPending=True)
            token = _ACTIVE.set((user, stage))
            try:
                yield session
            finally:
                _ACTIVE.reset(token)
            after = _files(stage)
            for name, data in after.items():
                if name.suffix == ".json" and not isinstance(json.loads(data), dict):
                    raise ValueError("配置 JSON 顶层须为对象：" + str(name))
            if _files(user) != before:
                raise RuntimeError("宠物文件被其他写者修改，已取消提交；请重新读取后重试")
            changed = [name for name in before.keys() | after.keys() if before.get(name) != after.get(name)]
            backup = storage / "history" / uuid.uuid4().hex
            if changed:
                backup.mkdir(parents=True)
                for name in changed:
                    if name in before:
                        target = backup / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(before[name])
                (backup / "transaction.json").write_text(json.dumps({"userDir": str(user), "created": [str(n) for n in changed if n not in before], "changed": [str(n) for n in changed]}, ensure_ascii=False), encoding="utf-8")
                session.backupPath = str(backup)
            committed = []
            try:
                for name in sorted(changed, key=lambda n: (n.suffix == ".json", str(n))):
                    committed.append(name)
                    if name in after:
                        atomic_bytes(user / name, after[name])
                    else:
                        retire_path(user / name, backup / "retired", name)
            except BaseException:
                for name in reversed(committed):
                    if name in before:
                        atomic_bytes(user / name, before[name])
                    else:
                        retire_path(user / name, backup / "rollback-retired", name)
                raise
        except BaseException:
            # Staging is deliberately retained for diagnosis/recovery.  Never
            # let sandbox cleanup policy hide the original business failure.
            raise


def transactional_pet(func):
    signature = inspect.signature(func)
    @wraps(func)
    def wrapped(*args, **kwargs):
        pet_id = signature.bind(*args, **kwargs).arguments["pet_id"]
        info = func.__globals__["ensure_user_dir"](pet_id)
        user = Path(info.get("userDir") or Path(info["patch"]).parent).resolve()
        with staged_directory(user) as session:
            result = func(*args, **kwargs)
        result = _restore_paths(result, session.stage, user)
        if isinstance(result, dict) and session.backupPath:
            result["backupPath"] = session.backupPath
        if isinstance(result, dict) and getattr(session, "cleanupPending", False):
            result["transactionCleanup"] = {"pending": True, "path": session.cleanupPath}
        return result
    return wrapped


def list_history(user):
    root = history_root(user)
    entries = []
    if root.is_dir():
        for item in root.iterdir():
            manifest = item / "transaction.json"
            if not manifest.is_file():
                continue
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            entries.append({"id": item.name, "path": str(item), "changed": data.get("changed", []),
                            "created": data.get("created", []), "modifiedAt": manifest.stat().st_mtime})
    return sorted(entries, key=lambda item: item["modifiedAt"], reverse=True)


def restore_history(user, history_id):
    if not re_full_uuid(history_id):
        raise ValueError("history id 不合法")
    root = history_root(user)
    backup = root / history_id
    manifest_path = backup / "transaction.json"
    if not manifest_path.is_file():
        raise FileNotFoundError("找不到事务备份：" + history_id)
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    changed = [Path(name) for name in data.get("changed", []) if isinstance(name, str)]
    created = {Path(name) for name in data.get("created", []) if isinstance(name, str)}
    with staged_directory(user) as session:
        for name in changed:
            if name.is_absolute() or ".." in name.parts:
                raise ValueError("备份包含非法路径：" + str(name))
            destination = session.stage / name
            source = backup / name
            if source.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
            elif name in created:
                retire_path(destination, session.stage.parent / "retired", name)
            else:
                raise ValueError("备份缺少原文件：" + str(name))
    return {"ok": True, "restored": history_id, "backupPath": session.backupPath}


def prune_history(user, keep):
    if keep < 0:
        raise ValueError("--keep 不得为负")
    entries = list_history(user)
    removed = []
    retired_root = transaction_storage(user) / "retired-history"
    for entry in entries[keep:]:
        retire_path(entry["path"], retired_root, entry["id"])
        removed.append(entry["id"])
    return {"ok": True, "kept": len(entries) - len(removed), "archived": removed}


def re_full_uuid(value):
    try:
        parsed = uuid.UUID(str(value))
        return str(value) in {str(parsed), parsed.hex}
    except (ValueError, AttributeError):
        return False


def main():
    parser = argparse.ArgumentParser(description="查看、恢复或清理桌宠事务备份")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "restore", "prune"):
        command = sub.add_parser(name)
        command.add_argument("--pet-id", required=True)
        if name == "restore":
            command.add_argument("--history-id", required=True)
        if name == "prune":
            command.add_argument("--keep", required=True, type=int)
    args = parser.parse_args()
    from paths import ensure_user_dir
    user = Path(ensure_user_dir(args.pet_id)["userDir"])
    if args.command == "list":
        report = {"ok": True, "entries": list_history(user)}
    elif args.command == "restore":
        report = restore_history(user, args.history_id)
    else:
        report = prune_history(user, args.keep)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1)
