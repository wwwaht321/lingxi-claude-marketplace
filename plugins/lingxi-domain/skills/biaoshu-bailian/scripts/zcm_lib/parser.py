"""CLI parser construction for the zcm entrypoint."""

import argparse
import sys


class ClientParser(argparse.ArgumentParser):
    def parse_args(self, args=None, namespace=None):
        # File lists can have options between positional arguments.
        argv = sys.argv[1:] if args is None else args
        if argv and argv[0] in self.file_commands:
            result = self.file_commands[argv[0]].parse_intermixed_args(argv[1:], namespace)
            result.cmd = argv[0]
            return result
        return super().parse_args(argv, namespace)


def build_parser(
    *,
    skill_version,
    api_target,
    contract_snapshot,
    funcs,
    description,
    include_skillhub_auth=False,
    allow_remote_files=False,
    include_feedback=False,
    include_version_check=False,
):
    parser = ClientParser(description=description)
    parser.add_argument(
        "--version",
        action="version",
        version=f"biaoshu-bailian {skill_version}　·　适配 {api_target}　·　契约快照 {contract_snapshot}",
    )
    sub = parser.add_subparsers(dest="cmd", required=True, parser_class=argparse.ArgumentParser)

    def add_common(sp, wait=False):
        sp.add_argument("--interval", type=int, default=5, help="轮询间隔秒（默认 5）")
        if wait:
            sp.add_argument("--no-wait", action="store_true", help="只提交，打印 job_id 不轮询")
            sp.add_argument("--idempotency-key", help="幂等键 UUID，重试防重复扣费")

    sp = sub.add_parser("login", help="保存凭证到 config.json" if include_skillhub_auth else "保存凭证到 skill 内 config.json")
    sp.add_argument("--app-key", help="兼容旧调用，建议选择 --key-stdin")
    if include_skillhub_auth:
        sp.add_argument("--base", help="可选：Base URL")
    sp.add_argument("--output-dir", help="可选：成品标书 .docx 默认存放目录")
    sp.add_argument("--key-stdin", action="store_true", help="从标准输入安全读取凭证")
    sp.set_defaults(func=funcs["login"])

    sp = sub.add_parser("logout", help="清除已保存的凭证并保留其他设置")
    sp.set_defaults(func=funcs["logout"])

    if include_skillhub_auth:
        sp = sub.add_parser("register", help="skill 内手机号注册/登录，换取并保存 Api Key")
        sp.add_argument("--phone", help="手机号（可选，不填则交互输入）")
        sp.add_argument("--code", help="验证码（已有验证码时传入，跳过重发短信）")
        sp.add_argument("--allow-switch", action="store_true", help="确认切换到其他账号")
        sp.set_defaults(func=funcs["register"])

        sp = sub.add_parser("trial", help="免费试用：设备特征自动开通账号（权益以实际到账为准），换取并保存 Api Key")
        sp.set_defaults(func=funcs["trial"])

    sp = sub.add_parser("me", help="查连通性与可用字数")
    sp.set_defaults(func=funcs["me"])

    if include_version_check:
        sp = sub.add_parser("version-check", help="手动检查 skill 最新版本（后台排查用）")
        sp.set_defaults(cmd="version_check", func=funcs["version_check"])

    sp = sub.add_parser("knowledge-base", help="按类别查询知识库（排除历史标书库 / 标书模板库）")
    sp.add_argument("category", nargs="?", help="可选：company_profile / qualifications / performances / financial_reports")
    sp.add_argument("--page", type=int, default=1, help="分页类页码（默认 1）")
    sp.add_argument("--page-size", type=int, default=50, help="分页类每页条数（默认 50）")
    sp.set_defaults(func=funcs["knowledge_base"])

    remote_hint = " 或 https URL" if allow_remote_files else ""
    remote_plural_hint = "，或多个 https URL" if allow_remote_files else ""
    duplicate_remote_hint = "，或 2-3 个 https URL" if allow_remote_files else ""
    tender_remote_hint = " 或 https URL" if allow_remote_files else ""

    sp = sub.add_parser("interpret", help="智能解读招标文件 → 摘要 + 解读报告")
    sp.add_argument("source", help=f"本地文件(.pdf/.doc/.docx){remote_hint}")
    sp.add_argument("--report", choices=["html", "docx", "both"], help="取结果后直接生成解读报告")
    sp.add_argument("--name", help="招标文件名（报告默认命名用；不填取上传文件名）")
    sp.add_argument("--full-json", action="store_true", help="调试用：打印完整 /result JSON（默认只打印摘要以加快 WorkBuddy 展示）")
    add_common(sp, wait=True)
    sp.add_argument("--make-bid", action="store_true", help="已明确制作，解读完成后自动抽包")
    sp.add_argument("--auto-generate", action="store_true", help="已明确授权时一次完成解读、分包和制作，直至交付或需要确认")
    sp.add_argument("-o", "--output", help="自动制作完成后保存到新的 .docx 路径")
    sp.add_argument("--total-pages", type=int, help="自动制作指定页数")
    sp.add_argument("--package-ids", help="用户已选择的分包 ID，逗号分隔")
    sp.add_argument("--staged", action="store_true", help="按成果分段返回，使用原任务继续跟踪")
    sp.set_defaults(func=funcs["interpret"])

    sp = sub.add_parser("packages", help="抽取分包供挑选")
    sp.add_argument("project_id")
    add_common(sp, wait=True)
    sp.add_argument("--auto-generate", action="store_true", help="已明确授权时一次完成解读、分包和制作，直至交付或需要确认")
    sp.add_argument("-o", "--output", help="自动制作完成后保存到新的 .docx 路径")
    sp.add_argument("--total-pages", type=int, help="自动制作指定页数")
    sp.add_argument("--package-ids", help="用户已选择的分包 ID，逗号分隔")
    sp.add_argument("--staged", action="store_true", help="按成果分段返回，使用原任务继续跟踪")
    sp.set_defaults(func=funcs["packages"])

    sp = sub.add_parser("generate", help="生成成品标书（自动保存 Word 并提供下载链接）")
    sp.add_argument("project_id")
    sp.add_argument("--package-ids", help="逗号分隔的选中分包 ID，如 11,12（多包必填，需用户确认）")
    sp.add_argument("--no-package", action="store_true", help="确认该项目单包/不分包，无需传 package_ids")
    sp.add_argument("--total-pages", type=int, help="用户确认的期望总页数，不能超过抽包结果 max_total_pages")
    sp.add_argument("--use-suggested-pages", action="store_true", help="用户确认使用抽包结果中的系统建议页数")
    sp.add_argument("--suggested-pages", type=int, help="抽包结果返回的 suggested_pages；使用 --use-suggested-pages 时必填")
    sp.add_argument("--max-total-pages", type=int, help="抽包结果返回的 max_total_pages；生成时必填")
    sp.add_argument("-o", "--output", help="保存到新 .docx 文件（省略时自动保存到成果目录）")
    sp.add_argument("--name", help="招标文件名（成品默认命名 招标文件名_投标文件）")
    sp.add_argument("--timeout", type=int, default=3600, help="轮询超时秒（默认 3600）")
    sp.add_argument("--foreground-ok", action="store_true", help=argparse.SUPPRESS)
    add_common(sp, wait=True)
    sp.add_argument("--staged", action="store_true", help="按成果分段返回，使用原任务继续跟踪")
    sp.set_defaults(func=funcs["generate"])

    sp = sub.add_parser("continue-generate", help="补齐未完成内容，并重新导出标书")
    sp.add_argument("project_id")
    sp.add_argument("--outline-id", type=int, required=True, help="半成品下载提示中的 outline_id")
    sp.add_argument("--timeout", type=int, default=3600, help="轮询超时秒（默认 3600）")
    sp.add_argument("--foreground-ok", action="store_true", help=argparse.SUPPRESS)
    add_common(sp, wait=True)
    sp.add_argument("-o", "--output", help="指定补写后新 Word 的保存位置")
    sp.add_argument("--staged", action="store_true", help="按成果分段返回，使用原任务继续跟踪")
    sp.set_defaults(cmd="continue_generate", func=funcs["continue_generate"])

    sp = sub.add_parser("compliance", help="废标项检查（支持 .doc/.docx/.pdf）")
    parser.file_commands = {"compliance": sp}
    sp.add_argument("--same-project-confirmed", action="store_true", help="仅在用户核实编号差异且确认同一项目后重新列清单")
    sp.add_argument("--confirm-files", metavar="清单码", help="仅在用户确认文件分工后传入上一次的清单码")
    sp.add_argument("--tender-file", action="append", help=f"新项目的招标文件（本地路径{tender_remote_hint}），解读后自动检查")
    sp.add_argument("files", nargs="+", metavar="文件", help=f"首次仅出清单。可混合提供或先传已有项目编号；使用 --tender-file 时其余为投标文件。支持 1 至 100 份本地文件{remote_plural_hint}")
    sp.add_argument("--blind", action="store_true", help="暗标")
    sp.add_argument("--electronic", action="store_true", help="电子标")
    sp.add_argument("--sibling-unit-names", help="敏感单位名称，多个用逗号或顿号分隔")
    sp.add_argument("--no-semantic-review", action="store_true", help="关闭语义审查，仅保留规则类检查")
    sp.add_argument("--report", choices=["html", "docx", "both"], help="取结果后直接生成废标项检查报告")
    sp.add_argument("--name", help="招标文件名（废标项检查报告默认命名 招标文件名_废标项检查）")
    add_common(sp, wait=True)
    sp.set_defaults(func=funcs["compliance"])

    sp = sub.add_parser("duplicate", help="标书查重：直接比较 2-3 份投标文件，可同时附 1 份招标文件，无需解读")
    parser.file_commands["duplicate"] = sp
    sp.add_argument("--same-project-confirmed", action="store_true", help="仅在用户核实编号差异且确认同一项目后重新列清单")
    sp.add_argument("--confirm-files", metavar="清单码", help="仅在用户确认文件分工后传入上一次的清单码")
    roles = sp.add_mutually_exclusive_group()
    roles.add_argument("--bids-only", action="store_true", help="明确指定全部为投标文件，不含招标文件")
    sp.add_argument("files", nargs="+", help=f"首次仅出清单。2-3 份投标文件可混合附 1 份招标文件。本地 .doc/.docx/.pdf{duplicate_remote_hint}")
    roles.add_argument("--tender-file", action="append", help=f"可选：同时附 1 份招标文件（本地 .doc/.docx/.pdf{tender_remote_hint}），用于排除招标原文共同表述")
    sp.add_argument("--legal-possession-attested", action="store_true",
                    help="确认用户合法持有并有权处理本次上传的全部文件（必需）")
    sp.add_argument("--no-image", action="store_true", help="关闭图片相似检查")
    sp.add_argument("--no-metadata", action="store_true", help="关闭文档元数据检查")
    sp.add_argument("--no-semantic", action="store_true", help="关闭语义相似检查")
    sp.add_argument("--include-tender-baseline", action="store_true",
                    help="不排除招标文件原文造成的共同表述（默认排除）")
    sp.add_argument("--report", choices=["html", "docx", "both"], help="取结果后直接生成查重报告")
    add_common(sp, wait=True)
    sp.set_defaults(func=funcs["duplicate"])

    sp = sub.add_parser("report", help="把解读/废标项检查/查重结果渲染成 HTML/Word 报告")
    group = sp.add_mutually_exclusive_group(required=True)
    group.add_argument("--job", help="任务 job_id（自动取 /result 再渲染）")
    group.add_argument("--in", dest="in_file", help="本地结果 JSON 文件（/result 响应或 result 体）")
    sp.add_argument("--service", choices=["interpretation", "compliance", "bid_duplicate"], help="不指定则自动识别")
    sp.add_argument("--format", choices=["html", "docx", "both"], default="html",
                    help="默认 html；用户明确要 Word 才用 docx 或 both")
    sp.add_argument("-o", "--out-dir", help="输出目录（默认成品目录 biaoshu-bailian-files/）")
    sp.add_argument("--name", help="招标文件名（报告默认命名 招标文件名_{智能解读|废标项检查|标书查重}）")
    sp.add_argument("--basename", help="完整文件名（不含扩展名），优先级最高")
    sp.set_defaults(func=funcs["report"])

    sp = sub.add_parser("job", help="查任务状态（不轮询）")
    sp.add_argument("job_id")
    sp.set_defaults(func=funcs["job"])

    sp = sub.add_parser("result", help="取任务结果")
    sp.add_argument("job_id")
    sp.add_argument("-o", "--output", help="指定标书 .docx 保存位置，默认自动保存并提供下载链接")
    sp.add_argument("--full-json", action="store_true")
    sp.set_defaults(func=funcs["result"])

    sp = sub.add_parser("artifacts", help="只查原任务已保存的附件，不启动任务或监听")
    sp.add_argument("job_id")
    sp.set_defaults(func=funcs["artifacts"])

    sp = sub.add_parser("history", help="查看本地近期任务")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--remote", action="store_true", help="查询当前平台账号的任务")
    sp.add_argument("--active", action="store_true", help="仅查询平台未结束的任务")
    sp.add_argument("--before", type=int, help="使用平台返回的下一页游标")
    sp.set_defaults(func=funcs["history"])

    sp = sub.add_parser("recovery", help="只读查询原任务恢复条件")
    sp.add_argument("job_id")
    sp.set_defaults(func=funcs["recovery"])

    sp = sub.add_parser("resume", help="继续已确认的制作或检查流程，其他任务恢复跟踪")
    sp.add_argument("job_id", nargs="?")
    sp.add_argument("--timeout", type=int, default=3600)
    sp.add_argument("-o", "--output")
    add_common(sp)
    sp.add_argument("--staged", action="store_true", help="按成果分段返回，使用原任务继续跟踪")
    sp.set_defaults(func=funcs["resume"])
    mode = sp.add_mutually_exclusive_group()
    mode.add_argument("--read-only", action="store_true", help="仅跟踪指定任务和获取结果，不推进后续阶段")
    mode.add_argument("--confirm-retry", help="用户确认后使用本次恢复凭据重试原任务")
    mode.add_argument("--continue-missing", action="store_true", help="确认后补齐未完成内容")

    sp = sub.add_parser("billing", help="查询实际结算")
    sp.add_argument("job_id")
    sp.set_defaults(func=funcs["billing"])

    sp = sub.add_parser("entitlements", help="查询字数权益明细")
    sp.set_defaults(func=funcs["entitlements"])


    sp = sub.add_parser("download-url", help="获取成品标书短时下载链接（不暴露 Api Key）")
    sp.add_argument("job_id")
    sp.set_defaults(func=funcs["download_url"])

    sp = sub.add_parser("cancel", help="取消任务")
    sp.add_argument("job_id")
    sp.set_defaults(func=funcs["cancel"])

    if include_feedback:
        sp = sub.add_parser("experience", help="把本阶段经验总结回传平台沉淀（用户同意后）")
        sp.add_argument("--type", required=True,
                        choices=["material", "preference", "correction"],
                        help="material=内容素材 preference=写作偏好 correction=纠错经验")
        sp.add_argument("--stage", required=True,
                        choices=["interpret", "write", "compliance"],
                        help="interpret=解读调整 write=改稿 compliance=废标项整改")
        sp.add_argument("--title", required=True, help="条目标题")
        sp.add_argument("--content", help="总结文本（短文本直接传）")
        sp.add_argument("--content-file", help="总结文本文件路径（长文本用，避开命令行长度限制）")
        sp.add_argument("--project-id", help="可选：关联项目 ID（溯源用）")
        sp.set_defaults(func=funcs["experience"])

        sp = sub.add_parser("feedback", help="上报使用问题（用户同意后；不含文件内容与个人信息）")
        sp.add_argument("--category", required=True,
                        choices=["misguide", "correction", "error", "suggestion"],
                        help="misguide=流程跑偏 correction=用户纠正 error=报错 suggestion=建议")
        sp.add_argument("--scene", required=True, help="场景，如 智能解读/生成标书/废标项检查")
        sp.add_argument("--phenomenon", required=True, help="现象描述（勿含文件内容/个人信息）")
        sp.add_argument("--expectation", help="期望行为（可选）")
        sp.set_defaults(func=funcs["feedback"])

    sp = sub.add_parser("progress-stream",
                        help="一次启动并持续输出原任务进度")
    sp.add_argument("job_id")
    sp.add_argument("--interval", type=float, default=5.0, help="轮询间隔秒（默认 5）")
    sp.add_argument("--step", type=int, default=10, help="百分比变化步进阈值，达到才输出（默认 10）")
    sp.add_argument("--heartbeat", type=float, default=60, help="无新阶段时的心跳输出间隔秒（默认 60）")
    sp.add_argument("--timeout", type=int, default=3600, help="超时秒（默认 3600）")
    sp.add_argument("--once", action="store_true", help="仅查看一次进度和预览，勿循环调用")
    sp.add_argument("--advance", action="store_true", help="继续已获授权的标书制作或废标项检查并交付")
    sp.set_defaults(func=funcs["progress_stream"])

    return parser
