"""Supported auxiliary commands; no browser, model or environment installation."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from pdf_workflow import action, synchronize


def report_summary(path):
    report = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict) or report.get("command") != "build":
        raise ValueError("Expected a build report JSON")
    synchronize(report)
    return {"ok": action(report)["action"] == "deliver", "command": "report",
            "skillVersion": report.get("skillVersion"), "pdf": report.get("pdf"),
            "backend": report.get("source", {}).get("backend"),
            "published": report.get("published") is True,
            "publicationVerified": report.get("publication", {}).get("verified") is True,
            "pageCount": report.get("validation", {}).get("pageCount"),
            "qualityAccepted": report.get("quality", {}).get("accepted") is True,
            "qualityCounts": report.get("quality", {}).get("counts"),
            "issues": [c for c in report.get("quality", {}).get("checks", [])
                       if c.get("status") in ("fail", "unknown") and c.get("severity") != "warning"],
            "advisories": report.get("advisories", []), "errors": report.get("errors", []),
            "warnings": report.get("warnings", []),
            "stage":report.get('stage'), "errorCode":report.get('errorCode'),
            "error":report.get('error'), "details":report.get('details',{}),
            "recoveryBudget":report.get('recoveryBudget'), "reportPath":str(Path(path).absolute()),
            "agentAction": report['agentAction'], "suggestedAction": report['suggestedAction']}


def prepare_images(path, max_width=1600, quality=84):
    from PIL import Image, ImageOps
    manifest = Path(path).absolute()
    entries = json.loads(manifest.read_text(encoding="utf-8-sig"))["images"]
    if not isinstance(entries, list) or not entries or not 1 <= max_width <= 20000 or not 1 <= quality <= 95:
        raise ValueError("Invalid images, width or JPEG quality")
    jobs = []
    targets = set()
    for item in entries:
        source, target = (manifest.parent / item["source"]).absolute(), (manifest.parent / item["output"]).absolute()
        if not source.is_file() or target.suffix.lower() not in (".jpg", ".jpeg"):
            raise ValueError("Expected an existing raster source and a JPEG output")
        if os.path.lexists(target) or str(target).casefold() in targets:
            raise FileExistsError(f"Refusing existing/duplicate image output: {target}")
        targets.add(str(target).casefold())
        jobs.append((source, target))
    result = []
    for source, target in jobs:
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
            if image.width > max_width:
                resized = image.resize((max_width, max(1, round(image.height * max_width / image.width))), Image.Resampling.LANCZOS)
                image.close()
                image = resized
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with target.open("xb") as output:
                    image.save(output, "JPEG", quality=quality, optimize=True, progressive=True)
                result.append({"output": str(target), "width": image.width, "height": image.height,
                               "byteLength": target.stat().st_size})
            finally:
                image.close()
    return {"ok": True, "command": "prepare-images", "images": result}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    summary = sub.add_parser("report")
    summary.add_argument("report")
    images = sub.add_parser("prepare-images")
    images.add_argument("manifest")
    images.add_argument("--max-width", type=int, default=1600)
    images.add_argument("--quality", type=int, default=84)
    sub.add_parser("runtime-info")
    args = parser.parse_args()
    try:
        if args.command == "report":
            result = report_summary(args.report)
        elif args.command == "prepare-images":
            result = prepare_images(args.manifest, args.max_width, args.quality)
        else:
            result = {"ok": True, "command": args.command, "executable": sys.executable,
                      "launcher": os.environ.get("PDF_SKILL_PYTHON_LAUNCHER"),
                      "libraryBin": os.environ.get("PDF_SKILL_PYTHON_LIBRARY_BIN")}
    except Exception as exc:
        result = {"ok": False, "command": args.command, "errorType": type(exc).__name__, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
