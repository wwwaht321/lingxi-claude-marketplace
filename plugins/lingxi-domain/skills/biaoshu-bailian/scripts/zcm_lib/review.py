"""Bind an authorized review to its tender job and the exact local bid files."""
from contextlib import closing
import json
import os
import re

from .files import MAX_BID_MB, MAX_TENDER_MB, check_size, check_total_size, encode_multipart
from .history import signature
from .roles import verify_upload


def project_id(value):
    if not isinstance(value, (str, int)) or isinstance(value, bool) or not re.fullmatch(r"[\w-]+", str(value)):
        raise SystemExit("未取得有效的已解读项目，请核对招标文件和项目编号。")
    return str(value)


def review_upload(paths, fields):
    if not 1 <= len(paths) <= 100:
        raise SystemExit("废标项检查需提供 1 至 100 份投标文件。")
    for path in paths:
        check_size(path, MAX_BID_MB, "投标文件")
    check_total_size(paths, 2048, "待检查文件")
    return encode_multipart(fields, [("bid_files", path) for path in paths])


def prepare(args, local_file):
    if args.tender_file and (len(args.tender_file) != 1 or not args.tender_file[0].strip()):
        raise SystemExit("每次检查只使用一份招标文件，请确认对应项目。")
    tender = args.tender_file[0] if args.tender_file else None
    pid = None if tender else project_id(args.files[0])
    bids = args.files if tender else args.files[1:]
    if not 1 <= len(bids) <= 100:
        raise SystemExit("请提供 1 至 100 份投标文件，招标文件请单独指定。")
    if tender and tender in bids:
        raise SystemExit("招标文件不能同时作为投标文件，请确认文件用途。")
    fields = {"is_blind_bid": str(args.blind).lower(),
              "is_electronic_bid": str(args.electronic).lower()}
    if args.sibling_unit_names:
        fields["sibling_unit_names"] = args.sibling_unit_names
    if args.no_semantic_review:
        fields["semantic_review"] = "false"
    if tender:
        source = local_file(tender, MAX_TENDER_MB, "招标文件")
        check_size(source, MAX_TENDER_MB, "招标文件")
    paths = [os.path.abspath(local_file(f, MAX_BID_MB, "投标文件")) for f in bids]
    body, ctype = review_upload(paths, fields)
    if not tender:
        verify_upload(args, body.identity[1:])
        return pid, body, ctype, None
    # The two requests have separate multipart bodies. Never send a tender as a bid.
    upload, kind = encode_multipart(None, [("file", source)])
    verify_upload(args, upload.identity[1:] + body.identity[1:])
    if any(entry[2] == upload.identity[1][2] for entry in body.identity[1:]):
        raise SystemExit("招标文件和投标文件内容相同，请确认文件用途。")
    plan = dict(paths=paths, fields=fields, digest=signature("review", None, body),
                tender=os.path.basename(args.name or source), report=args.report or "html")
    return None, upload, kind, plan


def save_plan(ledger, job, plan):
    # Keep private inputs out of history output. Never replace the first selection on replay.
    with closing(ledger.connect()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS review_plans(job TEXT PRIMARY KEY, plan TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO review_plans VALUES (?,?)", (job, json.dumps(plan)))
        original = json.loads(db.execute("SELECT plan FROM review_plans WHERE job=?", (job,)).fetchone()[0])
        if original["digest"] != plan["digest"]:
            raise SystemExit("原任务对应另一组投标文件或选项，请核对原任务。")
    return original


def forget_plan(ledger, job):
    with closing(ledger.connect()) as db, db:
        db.execute("DELETE FROM review_plans WHERE job=?", (job,))


def resume_upload(ledger, job, saved, data):
    result = data.get("result")
    if (data.get("job_id", job) != job or data.get("service", "interpretation") != "interpretation" or
            data.get("status") not in (None, "completed", "succeeded") or
            not isinstance(result, dict) or result.get("status") not in (None, "completed", "succeeded")):
        raise SystemExit("招标文件解读未完成，未提交废标项检查。")
    pid = project_id(result.get("project_id"))
    if saved.get("project_id") and str(saved["project_id"]) != pid:
        raise SystemExit("解读项目发生变化，未提交废标项检查。")
    with closing(ledger.connect()) as db:
        row = db.execute("SELECT plan FROM review_plans WHERE job=?", (job,)).fetchone()
    if not row:
        raise SystemExit("原检查文件记录不可用，请核对原任务并复用已解读项目。")
    plan = json.loads(row[0])
    body, ctype = review_upload(plan["paths"], plan["fields"])
    if signature("review", None, body) != plan["digest"]:
        raise SystemExit("投标文件内容已变化，未提交检查。请核对文件后复用已解读项目。")
    return pid, body, ctype
