"""Local task ledger. Keep request identity across lost replies and restarts."""
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import time
import uuid

from .safety import public
from .completion import COUNT_KEYS

CLIENT = "skillhub"


class History:
    def __init__(self, directory, endpoint, key):
        # A rotated key gets a fresh namespace. Never store a credential or a URL.
        scope = hashlib.sha256((endpoint + "\0" + key).encode()).hexdigest()
        self.output_dir = os.path.abspath(directory)
        folder = os.path.join(directory, ".tasks", CLIENT, scope)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        self.path = os.path.join(folder, "history.db")
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks(
                    job TEXT PRIMARY KEY, metadata TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS pending(
                    signature TEXT PRIMARY KEY, request_id TEXT NOT NULL, created REAL NOT NULL);
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def reserve(self, signature, supplied=None):
        """Reuse only unresolved submissions. Explicit operation IDs take precedence."""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT request_id FROM pending WHERE signature=?", (signature,)).fetchone()
            key = supplied or (row[0] if row else str(uuid.uuid4()))
            db.execute("INSERT OR REPLACE INTO pending VALUES (?,?,?)", (signature, key, time.time()))
            return key

    def forget(self, signature, key):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM pending WHERE signature=? AND request_id=?", (signature, key))

    def record(self, job, *, parent_job=None, **fields):
        if not job:
            return
        allowed = {*COUNT_KEYS, "service", "phase", "project_id", "outline_id", "package_ids", "total_pages",
                   "tender", "status", "partial", "completion", "continue_available", "error_code",
                   "suggested_pages", "max_total_pages", "estimated_words_per_page",
                   "estimate_reserve_factor", "suggested_estimated_words", "intent", "report",
                   "preview_version", "preview_generated", "preview_total",
                   "legacy_count", "reported_count", "preview_warned", "preview_final", "preview_word_sha256",
                    "preview_revision", "preview_seen", "preview_path", "preview_notice", "stage_output", "requested_pages", "requested_packages",
                   "word_path", "word_sha256", "word_partial",
                   "next_job", "delivered", "report_done", "stop_reason", "is_multi_package", "available_package_ids"}
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT metadata FROM tasks WHERE job=?", (job,)).fetchone()
            info = json.loads(row[0]) if row else {"job_id": job}
            # A retried job may reuse its ID. Never retain the previous attempt's
            # missing counts, stop reason or permission after a new snapshot.
            if "partial" in fields or (fields.get("status") in ("queued", "running")
                                       and info.get("status") in ("failed", "succeeded")):
                for key in (*COUNT_KEYS, "completion", "stop_reason", "continue_available", "partial"):
                    info.pop(key, None)
            info.update(public({k: v for k, v in fields.items() if k in allowed and v is not None}))
            db.execute("""INSERT INTO tasks VALUES(?,?,?)
                ON CONFLICT(job) DO UPDATE SET metadata=excluded.metadata""",
                       (job, json.dumps(info, ensure_ascii=False), time.time()))

            # The new task and its link must survive an interruption together.
            if parent_job:
                parent = db.execute("SELECT metadata FROM tasks WHERE job=?", (parent_job,)).fetchone()
                if not parent or parent_job == job:
                    raise SystemExit("无法关联原任务，请核对任务记录，勿重复提交。")
                previous = json.loads(parent[0])
                if previous.get("next_job") not in (None, job):
                    raise SystemExit("原任务已有不同的后续任务，请核对任务记录。")
                if (previous.get("project_id") is not None and info.get("project_id") is not None
                        and str(previous["project_id"]) != str(info["project_id"])):
                    raise SystemExit("项目不一致，请核对原任务。")
                previous["next_job"] = job
                db.execute("UPDATE tasks SET metadata=? WHERE job=?",
                           (json.dumps(previous, ensure_ascii=False), parent_job))

    @staticmethod
    def choices(tasks):
        names = {"interpretation":"智能解读","bid_document":"完整标书制作",
                 "compliance":"废标项检查","bid_duplicate":"标书查重"}
        for i, task in enumerate(tasks,1):
            kind = names.get(task.get("service"), "任务")
            if task.get("intent") == "auto_review":
                kind = "废标项检查（解读阶段）"
            name = task.get("tender") or task.get("filename") or task.get("project_id") or ""
            date = task.get("created") or task.get("created_at") or ""
            yield f"{i}. {kind} {name} {date} {task.get('status','')} {task['job_id']}"

    def active_task(self):
        """Never let a bare 'continue' guess between projects or authorize a new action."""
        tasks = self.recent(limit=None)
        linked = {r["next_job"] for r in tasks if r.get("next_job")}
        leaves = [r for r in tasks if not r.get("next_job") and (
            r.get("status") in ("queued", "running") or
            (r.get("status") == "succeeded" and r.get("intent") in ("auto_generate","auto_review")
             and r.get("phase") in ("interpretations", "packages")) or
            (r.get("status") == "succeeded" and r.get("phase") in ("generate", "continue_generate")
             and not r.get("delivered") and (r["job_id"] in linked or "delivered" in r)))]
        if len(leaves) > 1 or (not leaves and len(tasks) > 1):
            choices = list(self.choices(leaves or tasks[:20]))
            raise SystemExit("\n".join(choices + ["有多条任务记录，请按文件名和时间核对要继续的任务。"]))
        return (leaves or tasks or [{}])[0]

    def latest_step(self, task):
        seen = set()
        while task.get("next_job"):
            seen.add(task["job_id"])
            child = self.get(task["next_job"])
            if (not child or child["job_id"] in seen or
                    (task.get("project_id") is not None and child.get("project_id") is not None
                     and str(task["project_id"]) != str(child["project_id"]))):
                raise SystemExit("任务关联缺失或项目不一致，请核对原任务，勿重复提交。")
            task = child
        return task

    def recent(self, limit=20, job=None, project=None, phase=None):
        query = "SELECT metadata, created FROM tasks"
        params = ()
        if job:
            query += " WHERE job=?"
            params = (job,)
        result = []
        with closing(self.connect()) as db:
            for raw, created in db.execute(query + " ORDER BY created DESC", params):
                info = json.loads(raw)
                if project is not None and str(info.get("project_id")) != str(project):
                    continue
                if phase and phase != info.get("phase"):
                    continue
                info["created"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created))
                result.append(info)
                if limit is not None and len(result) >= limit:
                    break
        return result

    def get(self, job=None, **criteria):
        rows = self.recent(1, job, **criteria)
        return rows[0] if rows else {}


def signature(path, body, upload):
    ident = getattr(upload, "identity", None)
    return hashlib.sha256(json.dumps([path, body, ident], sort_keys=True).encode()).hexdigest()
