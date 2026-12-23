#!/usr/bin/env python3
"""
WebODM / NodeODM API 客户端
===========================
封装 NodeODM REST API 任务全生命周期：上传→处理→轮询→下载。

用法：
  python3 webodm_api.py upload ~/drone_photos/ -n "明光_2026_田块" --wait
  python3 webodm_api.py status <uuid>
  python3 webodm_api.py download <uuid> -o ~/output/
  python3 webodm_api.py list / options / cancel / restart / remove <uuid>
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

try:
    import requests
except ImportError:
    print("需要 requests 库: pip install requests")
    sys.exit(1)


class WebODMClient:
    """WebODM / NodeODM API 客户端"""

    def __init__(self, server_url="http://192.168.0.79:8300",
                 username=None, password=None, token=None):
        self.base = server_url.rstrip("/")
        self.token = token
        self.session = requests.Session()
        if username and password:
            self.login(username, password)

    def login(self, username, password):
        """POST /auth/login → 获取 token"""
        r = self.session.post(f"{self.base}/auth/login",
                              json={"username": username, "password": password},
                              timeout=10)
        if r.status_code == 200:
            self.token = r.json().get("token")
            print("  登录成功，token 获取")
            return True
        print(f"  登录失败: {r.status_code} {r.text[:200]}")
        return False

    def _auth_params(self):
        return {"token": self.token} if self.token else {}

    def info(self):
        """GET /info → 引擎版本、队列状态"""
        r = self.session.get(f"{self.base}/info", params=self._auth_params(), timeout=10)
        return r.json() if r.status_code == 200 else None

    def options(self):
        """GET /options → 可用处理参数"""
        r = self.session.get(f"{self.base}/options", params=self._auth_params(), timeout=10)
        return r.json() if r.status_code == 200 else []

    def create_task(self, image_dir, name=None, options=None, webhook=None):
        """POST /task/new → 创建任务（大文件走 init/upload/commit 分片）"""
        image_files = [f for f in sorted(Path(image_dir).glob("*"))
                       if f.suffix.lower() in (".jpg", ".jpeg", ".tif", ".tiff",
                                               ".png", ".dng", ".nef", ".raw")]
        if not image_files:
            print(f"  [错误] {image_dir} 中没有影像文件")
            return None

        total_mb = sum(f.stat().st_size for f in image_files) / 1024 / 1024
        print(f"  影像数: {len(image_files)}  总大小: {total_mb:.0f}MB")

        if total_mb > 200 or len(image_files) > 500:
            return self._create_task_large(image_files, name, options, webhook)
        return self._create_task_simple(image_files, name, options, webhook)

    def _create_task_simple(self, image_files, name, options, webhook):
        files = [("images", (f.name, open(f, "rb"))) for f in image_files]
        data = {}
        if name:
            data["name"] = name
        if options:
            data["options"] = json.dumps(options)
        try:
            r = self.session.post(f"{self.base}/task/new",
                                  params=self._auth_params(),
                                  files=files, data=data, timeout=300)
        finally:
            for _, (_, fh) in files:
                fh.close()
        if r.status_code == 200:
            uuid = r.json().get("uuid")
            print(f"  任务已创建: {uuid}")
            return uuid
        print(f"  创建失败: {r.status_code} {r.text[:300]}")
        return None

    def _create_task_large(self, image_files, name, options, webhook):
        r = self.session.post(f"{self.base}/task/new/init",
                              params=self._auth_params(),
                              data={"name": name or "drone_survey",
                                    "options": json.dumps(options or []),
                                    "webhook": webhook or "",
                                    "dateCreated": int(time.time())},
                              timeout=30)
        if r.status_code != 200:
            print(f"  init 失败: {r.status_code}")
            return None
        uuid = r.json().get("uuid")
        print(f"  任务初始化: {uuid}")

        for i, f in enumerate(image_files, 1):
            print(f"  上传 {i}/{len(image_files)}: {f.name}")
            with open(f, "rb") as fh:
                self.session.post(f"{self.base}/task/new/upload/{uuid}",
                                  params=self._auth_params(),
                                  files={"images": (f.name, fh)},
                                  timeout=600)

        r = self.session.post(f"{self.base}/task/new/commit/{uuid}",
                              params=self._auth_params(), timeout=30)
        if r.status_code == 200:
            print("  任务已提交处理")
            return uuid
        print(f"  commit 失败: {r.status_code}")
        return None

    def task_info(self, uuid):
        r = self.session.get(f"{self.base}/task/{uuid}/info",
                             params=self._auth_params(), timeout=30)
        return r.json() if r.status_code == 200 else None

    def task_output(self, uuid, from_line=0):
        r = self.session.get(f"{self.base}/task/{uuid}/output",
                             params={"line": from_line, **self._auth_params()},
                             timeout=30)
        return r.text if r.status_code == 200 else ""

    def download_asset(self, uuid, asset="all.zip", output_dir="."):
        out_path = os.path.join(output_dir, f"{uuid}_{asset}")
        print(f"  下载 {asset} → {out_path}")
        r = self.session.get(f"{self.base}/task/{uuid}/download/{asset}",
                             params=self._auth_params(), stream=True, timeout=600)
        if r.status_code == 200:
            with open(out_path, "wb") as fh:
                for chunk in r.iter_content(8192):
                    fh.write(chunk)
            print(f"  下载完成: {os.path.getsize(out_path) / 1048576:.1f}MB")
            return out_path
        print(f"  下载失败: {r.status_code}")
        return None

    def cancel_task(self, uuid):
        r = self.session.post(f"{self.base}/task/cancel",
                              params=self._auth_params(), json={"uuid": uuid}, timeout=30)
        return r.status_code == 200

    def restart_task(self, uuid, options=None):
        body = {"uuid": uuid}
        if options:
            body["options"] = json.dumps(options)
        r = self.session.post(f"{self.base}/task/restart",
                              params=self._auth_params(), json=body, timeout=30)
        return r.status_code == 200

    def remove_task(self, uuid):
        r = self.session.post(f"{self.base}/task/remove",
                              params=self._auth_params(), json={"uuid": uuid}, timeout=30)
        return r.status_code == 200

    def list_tasks(self):
        r = self.session.get(f"{self.base}/task/list",
                             params=self._auth_params(), timeout=30)
        return r.json() if r.status_code == 200 else []

    def wait_for_task(self, uuid, poll_interval=10, timeout=3600):
        """轮询任务直到完成/失败。状态：10排队 20处理 30失败 40完成 50取消"""
        print(f"  等待任务 {uuid} 完成（每 {poll_interval}s 轮询）...")
        start, last_status, last_prog = time.time(), None, -1
        names = {10: "排队中", 20: "处理中", 30: "失败", 40: "完成", 50: "已取消"}
        while time.time() - start < timeout:
            info = self.task_info(uuid)
            if not info:
                time.sleep(poll_interval)
                continue
            status = info.get("status", {}).get("code", -1)
            progress = info.get("progress", 0)
            if status != last_status or progress // 10 > last_prog // 10:
                print(f"    [{names.get(status, status)}] {progress}%  "
                      f"影像数={info.get('imagesCount', '?')}")
                last_status, last_prog = status, progress
            if status == 40:
                print(f"  ✓ 任务完成！耗时 {info.get('processingTime', 0) / 1000:.0f}s")
                return True
            if status in (30, 50):
                print(f"  ✗ 任务{names.get(status)}")
                for line in self.task_output(uuid).strip().split("\n")[-5:]:
                    print(f"    {line}")
                return False
            time.sleep(poll_interval)
        print(f"  ⚠ 超时（{timeout}s）")
        return None


def main():
    parser = argparse.ArgumentParser(description="WebODM API 客户端")
    parser.add_argument("--server", default="http://192.168.0.79:8300")
    parser.add_argument("--user")
    parser.add_argument("--password")
    parser.add_argument("--token")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("upload")
    p.add_argument("dir")
    p.add_argument("-n", "--name")
    p.add_argument("--wait", action="store_true")
    p.add_argument("--option", action="append", default=[])

    p = sub.add_parser("status")
    p.add_argument("uuid")
    p.add_argument("--output", action="store_true")
    p.add_argument("--wait", action="store_true")

    p = sub.add_parser("download")
    p.add_argument("uuid")
    p.add_argument("-o", "--output-dir", default=".")

    for cmd in ("list", "options"):
        sub.add_parser(cmd)
    for cmd in ("cancel", "restart", "remove"):
        sub.add_parser(cmd).add_argument("uuid")

    args = parser.parse_args()
    client = WebODMClient(args.server, args.user, args.password, args.token)

    if args.cmd == "upload":
        options = None
        if args.option:
            options = []
            for opt in args.option:
                k, _, v = opt.partition("=")
                options.append({"name": k, "value": v or "true"})
        uuid = client.create_task(args.dir, args.name, options)
        if uuid and args.wait:
            client.wait_for_task(uuid)
    elif args.cmd == "status":
        info = client.task_info(args.uuid)
        if info:
            print(json.dumps(info, indent=2, ensure_ascii=False))
            if args.output:
                print("\n--- 日志 ---")
                print(client.task_output(args.uuid))
            if args.wait:
                client.wait_for_task(args.uuid)
    elif args.cmd == "download":
        client.download_asset(args.uuid, "all.zip", args.output_dir)
    elif args.cmd == "list":
        for t in client.list_tasks():
            uuid = t.get("uuid", "?")
            info = client.task_info(uuid)
            print(f"  {uuid}  [{info.get('status', {}).get('code', '?') if info else '?'}]  "
                  f"{info.get('name', '?') if info else '?'}")
    elif args.cmd == "options":
        for o in client.options():
            print(f"  {o.get('name', '?'):30s} = {o.get('value', '?')}")
    elif args.cmd in ("cancel", "restart", "remove"):
        print(getattr(client, f"{args.cmd}_task")(args.uuid))


if __name__ == "__main__":
    main()
