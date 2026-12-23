import os
from urllib.parse import quote, urlencode

from lingxi_http import CLIError, json_object, json_output, request


DOCS_URL = "https://lingxi.cn/docs_search"


def register(commands):
    parser = commands.add_parser("docs", help="查询公开产品文档")
    actions = parser.add_subparsers(dest="action")
    parser.set_defaults(run=run, group_help=parser.print_help)
    search = actions.add_parser("search")
    search.add_argument("words", nargs="+")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--json", action="store_true")
    actions.add_parser("read").add_argument("path")
    actions.add_parser("index")
    for action in ("tree", "price"):
        actions.add_parser(action).add_argument("--json", action="store_true")


def run(args):
    headers = {}
    for env, key in (("LINGXI_SESSION_ID", "X-Cc-Session-Id"), ("LINGXI_GROUP_ID", "X-Cc-Run-Id")):
        if os.getenv(env):
            headers[key] = os.environ[env]
    if args.action in ("read", "index"):
        path = args.path.lstrip("/") if args.action == "read" else "index.md"
        if path.startswith("content/"):
            path = path[len("content/"):]
        if not path or ".." in path or "\\" in path:
            raise CLIError(2, "需要有效的文档相对路径")
        text = request(DOCS_URL + "/raw/" + quote(path), headers=headers, timeout=8).decode("utf-8")
        print(text, end="" if not text or text.endswith("\n") else "\n")
        return
    url = DOCS_URL + "/api/" + args.action
    if args.action == "search":
        query = " ".join(args.words).strip()
        if not query or args.limit < 1:
            raise CLIError(2, "请输入查询词和正整数 limit")
        url += "?" + urlencode({"q": query, "limit": args.limit})
    response = json_object(request(url, headers=headers, timeout=8))
    # Keep the CLI envelope independent of service-side search metadata.
    if args.action == "search":
        data = {"results": response["results"] or []}
    elif args.action == "tree":
        topics = []
        for topic in response["topics"] or []:
            pages = [{"path": p["path"], "title": p["title"]} for p in topic["pages"] or []]
            topics.append({"title": topic["title"], "pages": pages})
        data = {"topics": topics}
    else:
        data = {"tabs": response["tabs"] or [], "fetched_at": response.get("fetched_at", "")}
    if args.json:
        json_output(data)
    elif args.action == "search":
        if not data["results"]:
            print("未找到，建议转客服。")
        for row in data["results"]:
            print(f"{row['path']}  {row['title']}")
            if row.get("snippet"):
                print("  " + row["snippet"].strip())
    elif args.action == "tree":
        for topic in data["topics"]:
            print(topic["title"])
            for page in topic["pages"]:
                print(f"  {page['path']:<48} {page['title']}")
    else:
        print("实时价格")
        for tab in data["tabs"]:
            print("\n" + tab["name"])
            for item in tab["items"]:
                price = item["price"]
                original = item.get("original_price")
                suffix = f"（原价 ¥{original}）" if original and original != price else ""
                print(f"  {item['label']:<12} ¥{price}{suffix}")
