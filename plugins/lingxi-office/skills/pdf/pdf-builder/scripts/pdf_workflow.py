"""Agent-facing decisions: a verified build is terminal, warnings do not reopen it."""


def action(report):
    quality = report.get("quality", {})
    blockers = [c for c in quality.get("checks", [])
                if c.get("status") in ("fail", "unknown") and c.get("severity") != "warning"]
    deliver = (report.get("command") == "build" and report.get("ok") is True
               and report.get("published") is True
               and report.get("publication", {}).get("verified") is True
               and quality.get("accepted") is True and quality.get("scope") == "full"
               and not blockers and not report.get("failures") and not report.get("errors"))
    unknown = any(c.get("status") == "unknown" for c in blockers)
    path_repair = report.get('errorCode') == 'SOURCE_PATH_OUTSIDE_WORKSPACE'
    repair = (report.get("command") == "build" and not deliver and not unknown
              and not report.get('recoveryExhausted')
              and report.get("stage") in ("source_preflight", "render", "validation")
              and any(c.get("status") == "fail" and c.get("severity") != "warning"
                      for c in quality.get("checks", [])))
    return {
        "action": "deliver" if deliver else "repair_source" if repair else "stop",
        "terminal": not repair,
        "message": ("脚本验收和发布完成，直接交付；告警只报告，不再渲染、看图或美化重建。" if deliver else
                    ("仅将本任务生成的源文件及资源复制到已授权工作区，不覆盖输入、不扩大权限；确认引用后重建，计入三轮修复。" if path_repair else
                     "仅按结构化 fail 证据定点修复 HTML，最多三轮；不调用模型检查 PDF 页图。") if repair else
                    "停止并报告具体原因；unknown 不通过模型看图补判，不盲目重试环境或发布。"),
        "forbiddenActions": ["view_pdf_pages_with_model", "aesthetic_rebuild", "ignore_required_unknown"],
        "warningsPolicy": "report_only",
    }


def synchronize(report):
    """One decision owns every actionable field; preserve original error evidence."""
    if report.get('command') != 'build':
        return report
    decision = action(report)
    report['agentAction'] = decision
    report['suggestedAction'] = decision['message']
    for error in report.get('errors', []):
        error['suggestedAction'] = decision['message']
    return report
