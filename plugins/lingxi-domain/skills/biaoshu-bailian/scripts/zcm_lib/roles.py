"""Local role suggestions and confirmation for a specific set of review inputs."""
import hashlib
import json
import os
from pathlib import Path
import re
import unicodedata
import zipfile
from xml.etree import ElementTree

from .files import CHUNK, MAX_BID_MB, MAX_TENDER_MB, MAX_DUP_TOTAL_MB, check_size, is_url
from .safety import public
from .storage import CLIENT, projects_path

TENDER = re.compile(r"招标文件|采购文件|磋商文件|谈判文件|询价文件|比选文件|遴选文件|征集文件|询比文件")
BID = re.compile(r"投标文件|响应文件|应答文件|参选文件|报价文件|投标书|完整标书|商务标|技术标|资格标")
ATTACHMENT = re.compile(r"附件|封面|目录|授权书|授权委托|证明|声明函|承诺函|报价表|投标函|开标一览表|分项报价|营业执照|资质|业绩|偏离表|身份证|保证金|财务报表|资格材料")
PROJECT = re.compile(r"(?:项目|采购|招标)(?:编号|编码|代码)[:：][ \t]*([A-Za-z0-9\u4e00-\u9fff][\w.\-【】\[\]/]{4,64})")
LABEL = {"tender":"招标文件", "bid":"投标文件", "attachment":"疑似附件或分册", "unknown":"待确认"}


def _sample(path):
    """Inspect actual format, including OOXML stored with a .doc suffix. Never execute document code."""
    with path.open("rb") as stream:
        header = stream.read(8)
        if header.startswith(b"PK"):
            with zipfile.ZipFile(path) as archive, archive.open("word/document.xml") as doc:
                raw = doc.read(1024 * 1024)
            if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw or b"\x00" in raw:
                return ""
            # Collect only complete paragraphs within the bounded XML prefix.
            parser = ElementTree.XMLPullParser(events=["end"])
            parser.feed(raw)
            lines = []
            for _, elem in parser.read_events():
                if elem.tag.rsplit("}", 1)[-1] == "p":
                    lines.append("".join(n.text or "" for n in elem.iter() if n.tag.rsplit("}", 1)[-1] == "t"))
                    elem.clear()
                    if len(lines) >= 350:
                        break
            return "\n".join(lines)
        if header.startswith(b"%PDF"):
            try:
                import pymupdf
            except ImportError:
                from pypdf import PdfReader
                pdf = PdfReader(str(path))
                return "\n".join((page.extract_text() or "")[:8000] for page in pdf.pages[:5])
            with pymupdf.open(str(path), filetype="pdf") as pdf:
                return "\n".join(pdf[i].get_text()[:8000] for i in range(min(5, len(pdf))))
        if header == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            # Legacy Word may have binary metadata and several text fragments.
            text = stream.read(1024 * 1024).decode("utf-16-le", errors="ignore")
            text = re.sub(r"[\x00-\x1f]+", "\n", text)
            anchor = re.search(r"招标文件|采购文件|磋商文件|投标文件|响应文件|项目编号|招标人[:：]", text)
            return text[max(0, anchor.start()-100):] if anchor else text
    return ""


def classify(path):
    try:
        sample = unicodedata.normalize("NFKC", _sample(path)[:40000])
    except Exception:
        # An unreadable, encrypted or scanned file is never evidence of the opposite role.
        sample = ""
    text = re.sub(r"\s+", "", sample)
    front = text[:600].split("目录", 1)[0]
    name = unicodedata.normalize("NFKC", path.stem)
    folder = path.parent.name
    reasons = []
    clues = set()
    if TENDER.search(name) or re.fullmatch(r"招标文件[-_\d]*", folder):
        clues.add("tender")
        reasons.append("文件名或目录指向招标文件")
    if BID.search(name) or re.fullmatch(r"投标文件[-_\d]*", folder):
        clues.add("bid")
        reasons.append("文件名或目录指向投标文件")
    issuer = re.search(r"(?:采购人|招标人|招标代理机构|采购代理机构|采购单位)[:：]", front)
    bidder = re.search(r"(?:投标人|供应商|响应人|投标单位|应答人|联合体牵头人)[:：]", front)
    title = re.search(r"招标文件|采购文件|磋商文件|谈判文件|询价文件|投标文件|响应文件|应答文件|投标书", front)
    # A heading near the front carries more weight than copied tender text in the body.
    headings = text[:2500]
    rules = sum(bool(re.search(p, headings)) for p in (
        r"投标人须知|供应商须知|投标须知", r"评标办法|评审方法|评标方法|评审标准",
        r"采购需求|招标公告|磋商公告", r"投标文件格式|响应文件格式|合同条款及格式"))
    response = sum(bool(re.search(p, headings)) for p in (
        r"投标函|响应函", r"授权委托书|资格证明文件", r"开标一览表|报价表",
        r"商务偏离表|技术响应表|技术偏离表", r"投标文件封面|我方承诺|我方响应"))
    if (issuer and title and TENDER.fullmatch(title.group())) or (rules >= 2 and not bidder):
        clues.add("tender")
        reasons.append("封面采购方或招标评审章节")
    # Tender documents frequently contain blank bid response forms as appendices.
    if (bidder and title and BID.fullmatch(title.group())) or (response >= 2 and not issuer and rules < 2):
        clues.add("bid")
        reasons.append("封面投标方或响应材料目录")
    if len(clues) > 1:
        role = "unknown"
        reasons.append("文件线索冲突")
    elif re.search("澄清|补遗|更正公告|答疑|招标公告|中标通知书|文件格式|范本|模板|预公示", name):
        role = "attachment"
    elif ATTACHMENT.search(name) and not (BID.search(name) or TENDER.search(name)):
        role = "attachment"
    elif not sample.strip() and not clues:
        role = "unknown"
    else:
        role = next(iter(clues), "unknown")
    if not sample.strip():
        reasons.append("未读取到可用正文，请核实")
    if role == "attachment":
        reasons.append("可能是单独材料，需核实用途")
    match = PROJECT.search(sample[:1400])
    number = match.group(1) if match and any(c.isdigit() for c in match.group(1)) else None
    return role, reasons or ["依据不足"], number


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(CHUNK), b""):
            digest.update(part)
    return digest.hexdigest()


def confirm_inputs(args, local_file):
    """Prepare a preview only. A matching repeat with explicit confirmation enables submission."""
    review = args.cmd == "compliance"
    supplied = args.tender_file or []
    if len(supplied) > 1 or any(not x.strip() for x in supplied):
        raise SystemExit("每次仅能指定一份招标文件，请核对项目。")
    files = list(args.files)
    project = None
    if review and not supplied and re.fullmatch(r"[\w-]+", files[0]) and not os.path.isfile(files[0]):
        project = files.pop(0)
    explicit = bool(supplied or project or getattr(args, "bids_only", False))
    sources = supplied + files
    if not files or len(sources) > (101 if review else 4) or (not review and len(files) < 2):
        raise SystemExit("请核对文件数量。废标项检查需要 1～100 份投标文件，查重需要 2～3 份投标文件。")
    if explicit and len(files) > (100 if review else 3):
        raise SystemExit("请核对投标文件数量，不能自动截取或拆单。")
    if supplied and supplied[0] in files:
        raise SystemExit("招标文件不能同时作为投标文件。")
    if len(set(sources)) != len(sources):
        raise SystemExit("同一文件重复选取，请核对文件清单。")
    rows, issues, items, paths = [], [], [], []
    seen = set()
    total_bytes = 0
    for i, source in enumerate(sources):
        limit = MAX_TENDER_MB if i < len(supplied) else MAX_BID_MB
        path = Path(local_file(source, limit, "待核对文件")).absolute()
        check_size(str(path), limit, "待核对文件")
        if path.name.startswith(("~$", ".~")):
            raise SystemExit("请排除临时文件后重新核对。")
        total_bytes += path.stat().st_size
        if total_bytes > (MAX_DUP_TOTAL_MB + (MAX_TENDER_MB if review else 0)) * 1024**2:
            raise SystemExit("文件总大小超过限制，请核对材料。")
        if path.resolve() in seen:
            raise SystemExit("同一文件重复选取，请核对文件清单。")
        seen.add(path.resolve())
        paths.append(path)
        guess, reasons, number = classify(path)
        role = ("tender" if i < len(supplied) else "bid") if explicit else guess
        if explicit and guess != role:
            reasons.append("按指定用途列出，请核实")
        rows.append(dict(index=i + 1, filename=path.name, role=role, label=LABEL[role],
                         suggested=LABEL[guess], reasons=reasons, project_number=number))
        identity = source if is_url(source) else str(path)
        items.append((identity, path.name, role, _digest(path)))
    tenders = [i for i, r in enumerate(rows) if r["role"] == "tender"]
    bids = [i for i, r in enumerate(rows) if r["role"] == "bid"]
    if len(tenders) > 1:
        issues.append("发现多份招标文件，请按项目选择一份。")
    if review and not project and not tenders:
        issues.append("请指定招标文件或提供同一项目的解读记录。")
    if len(bids) + len(tenders) != len(rows):
        issues.append("请按编号明确待确认项及附件的用途，不能默认归入投标文件。")
    minimum, maximum = (1, 100) if review else (2, 3)
    if not minimum <= len(bids) <= maximum:
        issues.append("检查需要 1～100 份投标文件。" if review else "查重需要 2～3 份投标文件。")
    if any(paths[i].stat().st_size > MAX_TENDER_MB * 1024**2 for i in tenders):
        issues.append("招标文件不能超过 50 MB。")
    if sum(paths[i].stat().st_size for i in bids) > MAX_DUP_TOTAL_MB * 1024**2:
        issues.append("投标文件合计不能超过 2 GB。")
    if any(items[i][-1] == items[j][-1] for i in tenders for j in bids):
        raise SystemExit("招标文件与投标文件内容相同，请确认文件用途。")
    conflicts = len({r["project_number"] for r in rows if r["project_number"]}) > 1
    if conflicts and not args.same_project_confirmed:
        issues.append("检测到不同项目编号，请核对是否属于同一项目。")
    options = {k: getattr(args, k, None) for k in ("blind", "electronic", "sibling_unit_names",
               "same_project_confirmed", "no_semantic_review", "no_image", "no_metadata", "no_semantic", "include_tender_baseline")}
    scope = [CLIENT, projects_path(), args.cmd, project, options, items]
    token = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest() if not issues else None
    if args.confirm_files is None:
        question = "请确认以上文件分工并开始废标项检查。" if review else "请确认以上文件分工，并确认合法持有且有权处理本批文件后开始查重。"
        result = dict(submitted=False, project_id=project, operation=args.cmd, confirmation=token,
                      message="尚未提交。" + ("请先核对上述问题。" if issues else question),
                      issues=issues, files=rows)
        print(json.dumps(public(result), ensure_ascii=False, indent=2), flush=True)
        return result
    if not token or args.confirm_files != token:
        raise SystemExit("文件、用途或检查范围与确认清单不一致，请重新展示清单并确认。")
    if not review and not args.legal_possession_attested:
        raise SystemExit("查重前还需确认合法持有并有权处理本批文件。")
    args.tender_file = [str(paths[i]) for i in tenders]
    args.files = ([project] if project else []) + [str(paths[i]) for i in bids]
    args.confirmed_hashes = [items[i][-1] for i in tenders + bids]
    return None


def verify_upload(args, parts):
    if [p[2] for p in parts] != args.confirmed_hashes:
        raise SystemExit("文件内容已变化，请重新核对并确认。")
