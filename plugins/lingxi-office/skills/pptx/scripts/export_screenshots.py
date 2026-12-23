# -*- coding: utf-8 -*-
"""把 PPT 逐页导出为 PNG 截图（云端导出）。

用法:
    export_screenshots(<input.pptx>, <output_dir>, dpi=150)
    命令行入口：pptx_cli.py export-screenshots <input.pptx> -o <output_dir> [--dpi 150]

流程：wps-docs 上传到云文档 → kdocs-cli wpp export.export.image 逐页导出（zip）→ 下载解压 →
按页码存成 <output_dir>/slide_001.png …
凭证：环境变量 TMP_LX_UUID（或 WPS_SID），由 wps-docs 读取。
kdocs-cli 路径：由 wps-docs 解析，优先环境变量 KDOCS_CLI_PATH，未注入时用 serverdir 里已有的 CLI。
返回 0 成功、2 导出的页数和 PPT 页数对不上；上传、导出或下载失败时 SystemExit（退出码 1）。
"""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

sys.path.insert(0, os.path.join(os.getenv("SKILL_PATH"), "wps-docs", "scripts"))

# 导出子进程不经 kdocs_bridge；单独上报 Skill 身份（上传仍走 bridge 的 wps-docs）。
CLIENT_COMPONENT = "pptx"


def _cli_env():
    env = os.environ.copy()
    env["KDOCS_CLIENT_COMPONENT"] = CLIENT_COMPONENT
    return env


def slide_count(pptx):
    with zipfile.ZipFile(pptx) as z:
        return len(re.findall(r"<p:sldId\b", z.read("ppt/presentation.xml").decode("utf-8")))


def upload(pptx):
    """上传到云文档，返回文件的短链 id。"""
    import kdocs_bridge  # wps-docs 技能

    res = kdocs_bridge.upload_file(file_path=pptx)
    if not res.get("success"):
        raise SystemExit("ERROR: 上传云文档失败：%s" % (res.get("error") or res.get("message")))
    data = res.get("data") or {}
    file_id = data.get("file_id") or ""
    if not file_id:
        raise SystemExit("ERROR: 上传云文档成功但未返回 file_id：%s" % (res,))
    return file_id


# 新版 kdocs-cli导出图片叫 export.export.image，参数 image_type；
# 旧版只认 export-image，参数 format。app-server 会脱离客户端静默更新，两种 CLI 都可能遇到
EXPORT_ACTIONS = (
    ("export.export.image", {"image_type": "PNG"}),
    ("export-image", {"format": "png"}),
)
ENVELOPE_KEYS = ("code", "errno", "success", "message", "msg")


def cli_error(res):
    """kdocs-cli 响应信封里的错误信息，没有错误时返回 None。"""
    if res.get("success") is False:
        return str(res.get("error") or res.get("message") or "kdocs-cli 调用失败")
    code = res.get("code", res.get("errno"))
    if code not in (None, 0, "0"):
        return str(res.get("msg") or res.get("message") or "错误码 %s" % code)
    return None


def unwrap(res):
    """逐层剥开 kdocs-cli 的 data 信封（不同版本嵌套层数不同），信封报错时 SystemExit。"""
    for _ in range(12):
        if not isinstance(res, dict):
            return res
        err = cli_error(res)
        if err:
            raise SystemExit("ERROR: 导出图片失败：%s" % err)
        if "data" not in res or not any(k in res for k in ENVELOPE_KEYS):
            return res
        res = res["data"]
    raise SystemExit("ERROR: 导出图片失败：kdocs-cli 响应嵌套层级过深")


def kdocs_cli():
    """kdocs-cli 路径；宿主未注入 KDOCS_CLI_PATH 时（内置 CLI 缺失、早期客户端）回退到 serverdir 里已有的 CLI。"""
    from kdocs_bridge import _ensure_kdocs_cli  # wps-docs 技能

    try:
        return str(_ensure_kdocs_cli())
    except (RuntimeError, OSError) as e:
        raise SystemExit("ERROR: 找不到 kdocs-cli：%s" % e)


def export_zip_url(cli, file_id, dpi):
    """云端逐页导出 PNG，返回 zip 的下载地址。"""
    for action, fmt in EXPORT_ACTIONS:
        payload = dict(fmt, file_id=file_id, dpi=dpi, water_mark=False, combine_long_pic=False)
        r = subprocess.run([cli, "wpp", action, json.dumps(payload)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, env=_cli_env())
        # 各版 CLI 不认识动作时都报 unknown action（退出码 2）；鉴权、网络等失败（退出码 1）不回退
        if "unknown action" not in (r.stderr + r.stdout):
            break
    try:
        res = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise SystemExit("ERROR: 导出图片失败：%s" % (r.stderr.strip() or r.stdout.strip()[:500]))
    data = unwrap(res)
    url = data.get("url") if isinstance(data, dict) else None
    if not url:
        raise SystemExit("ERROR: 导出图片失败：响应里没有下载地址：%s" % r.stdout.strip()[:500])
    return url


def page_no(name):
    m = re.search(r"(\d+)\.png$", name, re.I)
    return int(m.group(1)) if m else 0


def cloud_export(src, out_dir, dpi):
    """云端导出，返回导出的页数；失败时 SystemExit。"""
    if not (os.environ.get("TMP_LX_UUID") or os.environ.get("WPS_SID")):
        raise SystemExit("ERROR: 缺少云文档凭证：环境变量 TMP_LX_UUID（或 WPS_SID）未设置")
    cli = kdocs_cli()  # 先找 CLI，找不到就不必上传
    file_id = upload(src)
    print("已上传云文档: %s" % file_id)
    url = export_zip_url(cli, file_id, dpi)

    os.makedirs(out_dir, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shots_") as tmp:
        zpath = os.path.join(tmp, "pages.zip")
        try:
            urllib.request.urlretrieve(url, zpath)
        except OSError as e:
            raise SystemExit("ERROR: 下载导出结果失败：%s" % e)
        with zipfile.ZipFile(zpath) as z:
            pngs = sorted((n for n in z.namelist() if n.lower().endswith(".png")), key=page_no)
            for i, name in enumerate(pngs, 1):
                with open(os.path.join(out_dir, "slide_%03d.png" % i), "wb") as f:
                    f.write(z.read(name))
    return len(pngs)


def export_screenshots(pptx, output_dir, dpi=150):
    """导出 PPT 逐页截图到 output_dir（slide_001.png …），dpi 取 96 / 150 / 300。"""
    src = os.path.abspath(pptx)
    if not os.path.isfile(src):
        raise SystemExit("ERROR: 文件不存在：%s" % src)
    count = slide_count(src)
    print("幻灯片总数: %d" % count)

    exported = cloud_export(src, output_dir, dpi)

    # 同一目录重复导出时，上一次多出来的页会混进联系表
    for p in glob.glob(os.path.join(output_dir, "slide_*.png")):
        if page_no(p) > exported:
            try:
                os.remove(p)
            except OSError:
                print("提示: %s 是上一次导出留下的，已作废" % os.path.basename(p))

    print("完成: 导出 %d 页 -> %s" % (exported, output_dir))
    if exported != count:
        print("ERROR: 导出 %d 页，PPT 有 %d 页" % (exported, count))
        return 2
    return 0
