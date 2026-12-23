"""Current user's memory-space source files. Never send rendered HTML back."""
import json
import os
from pathlib import Path
from urllib.parse import urlencode

from lingxi_http import CLIError, api_base, json_object, json_output, request, session_cookie


SECTIONS = ("profile", "work", "updates", "rules", "lessons", "people")
MAX_BYTES = 1 << 20
ERRORS = {
    400: "页面路径、格式或引用无效，请核对页面规范和文档来源",
    403: "无权修改或记忆开关已关闭，不能自动开启",
    404: "找不到指定页面或当前服务不支持编辑「我的灵犀」",
    409: "页面已变化、已存在或正在整理，请先重新读取，勿直接覆盖",
    413: "页面过大，单页正文不超过 1 MiB",
}


def register(commands):
    parser = commands.add_parser("memory-space", help="查询、创建、修改或删除「我的灵犀」中的页面")
    parser.set_defaults(group_help=parser.print_help, run=run)
    actions = parser.add_subparsers(dest="action")
    for name, help_text in (("list", "列出栏目页面"), ("read", "读取可编辑原文"),
                            ("create", "新建页面"), ("update", "更新页面"), ("delete", "删除单页")):
        sub = actions.add_parser(name, help=help_text)
        sub.add_argument("--json", action="store_true")
        if name == "list":
            sub.add_argument("section", choices=SECTIONS)
            sub.add_argument("--cursor", default="")
            continue
        sub.add_argument("path", help="如 rules/协作/评审.md")
        if name in ("create", "update"):
            source = sub.add_mutually_exclusive_group(required=True)
            source.add_argument("--file", help="UTF-8 页面源文件")
            source.add_argument("--content", help="完整页面原文")
            if name == "update":
                source.add_argument("--old-text", help="精确匹配一次的原文")
                sub.add_argument("--new-text", help="替换文本，空字符串表示删掉该片段")


def call(query=None, edit=None):
    params = dict(query or {})
    region = os.getenv("CC_REGION", "").strip()
    if region:
        params["x_cc_region"] = region
    url = api_base() + "/api/public/v1/memory-space/" + ("edit" if edit else "source")
    if params:
        url += "?" + urlencode(params)
    headers = {"X-Client-Type": "lingxi_claw", "Cookie": session_cookie()}
    body = None
    if edit:
        headers["Content-Type"] = "application/json"
        body = json.dumps(edit, ensure_ascii=False).encode("utf-8")
    response = json_object(request(url, headers=headers, body=body, timeout=50, errors=ERRORS))
    data = response.get("data")
    if (response.get("v7code") or response.get("code", 0)) != 0 or response.get("result") != "ok" or not isinstance(data, dict):
        raise CLIError(5, "「我的灵犀」请求未确认成功，请先查询最新页面")
    return data


def read(path):
    data = call({"path": path})
    if data.get("path") != path or not isinstance(data.get("content"), str):
        raise CLIError(5, "「我的灵犀」页面原文缺失")
    return data


def prepare_edit(args):
    edit = {"operation": args.action, "path": args.path}
    partial = args.action == "update" and (args.old_text is not None or args.new_text is not None)
    if partial and (not args.old_text or args.new_text is None):
        raise CLIError(2, "局部修改需提供非空 --old-text 和 --new-text（可为空字符串）")

    # Use one fresh snapshot for both the replacement and the server's write guard.
    if args.action != "create":
        page = read(args.path)
        version = page.get("version")
        if not isinstance(version, str) or not version.strip():
            raise CLIError(5, "页面信息不完整，已取消写入")
        edit["version"] = version
    if args.action == "delete":
        return edit
    if partial:
        if page["content"].count(args.old_text) != 1:
            raise CLIError(5, "原文没有唯一匹配，请重新读取")
        text = page["content"].replace(args.old_text, args.new_text, 1)
    elif args.file is not None:
        with Path(args.file).open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise CLIError(2, ERRORS[413])
        text = raw.decode("utf-8-sig")
    else:
        text = args.content
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise CLIError(2, ERRORS[413])
    if not text.strip():
        raise CLIError(2, "页面内容不能为空，删除整页请使用 delete")
    edit["content"] = text
    return edit


def run(args):
    if args.action == "list":
        query = {"section": args.section}
        if args.cursor:
            query["cursor"] = args.cursor
        data = call(query)
        if not isinstance(data.get("entries"), list):
            raise CLIError(5, "「我的灵犀」列表格式异常")
        if args.json:
            return json_output(data)
        for entry in data["entries"]:
            print(entry["path"], entry["title"], sep="\t")
        if not data["entries"]:
            print("本页无条目")
        if data.get("next_cursor"):
            print("next_cursor:", data["next_cursor"])
        return
    if args.action == "read":
        page = read(args.path)
        if args.json:
            return json_output({"path": args.path, "content": page["content"]})
        print(page["content"])
        return

    data = call(edit=prepare_edit(args))
    if data.get("operation") != args.action or data.get("path") != args.path or not data.get("version"):
        raise CLIError(5, "写入结果未确认，请先重新读取")
    if args.json:
        return json_output({"operation": args.action, "path": args.path})
    print({"create": "已新建", "update": "已更新", "delete": "已删除"}[args.action], args.path)
