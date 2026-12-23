#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ima_api.py — IMA OpenAPI 的 Python 薄包装器（2026-11-25 重建）
原 ima_api.py 无备份，本文件按 ima_upload.py 的调用契约重建：
内部通过 node 调用同目录 ima_api.cjs（通用 CLI，凭证与更新检查逻辑一致）。
凭证：~/.config/ima/{client_id, api_key}
"""

import json
import os
import subprocess
from pathlib import Path

HOME = Path.home()
CRED_DIR = HOME / ".config" / "ima"
HERE = Path(__file__).resolve().parent
CJS = str(HERE / "ima_api.cjs")
NODE = "node"

BASE = "openapi/wiki/v1"


class IMAAPIError(Exception):
    def __init__(self, code=-100, msg="未知错误"):
        super().__init__(msg)
        self.code = code
        self.msg = msg


def _call(api_path: str, body: dict) -> dict:
    """调用 ima_api.cjs CLI，成功返回业务 JSON，失败抛 IMAAPIError。"""
    cmd = [NODE, CJS, api_path, json.dumps(body, ensure_ascii=False)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        try:
            err = json.loads((p.stderr or p.stdout or "").strip())
            raise IMAAPIError(err.get("code", -100), err.get("msg", "未知错误"))
        except json.JSONDecodeError:
            raise IMAAPIError(-100, (p.stderr or p.stdout or "").strip()[:300])
    try:
        resp = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise IMAAPIError(-100, f"ima_api.cjs 输出不可解析: {p.stdout[:200]}")
    # 业务层错误：code != 0
    code = resp.get("code", 0)
    if code != 0:
        raise IMAAPIError(code, resp.get("msg", "业务错误"))
    return resp.get("data", resp)


class IMAAPI:
    def __init__(self):
        client_id = (CRED_DIR / "client_id").read_text().strip() if (CRED_DIR / "client_id").exists() else ""
        api_key = (CRED_DIR / "api_key").read_text().strip() if (CRED_DIR / "api_key").exists() else ""
        if not client_id or not api_key:
            raise IMAAPIError(-100, "未找到 IMA 凭证（~/.config/ima/client_id 或 api_key 缺失）")
        self.client_id = client_id
        self.api_key = api_key

    def check_repeated_names(self, params: list, kb: str, folder_id: str = None) -> dict:
        body = {"params": params, "knowledge_base_id": kb}
        if folder_id:
            body["folder_id"] = folder_id
        return _call(f"{BASE}/check_repeated_names", body)

    def create_media(self, file_name: str, file_size: int, content_type: str, kb: str, file_ext: str) -> dict:
        body = {
            "file_name": file_name,
            "file_size": file_size,
            "content_type": content_type,
            "knowledge_base_id": kb,
            "file_ext": file_ext,
        }
        return _call(f"{BASE}/create_media", body)

    def add_knowledge(self, media_type: int, media_id: str, title: str, kb: str, file_info: dict = None) -> dict:
        body = {
            "media_type": media_type,
            "media_id": media_id,
            "title": title,
            "knowledge_base_id": kb,
        }
        if file_info:
            body["file_info"] = file_info
        return _call(f"{BASE}/add_knowledge", body)


if __name__ == "__main__":
    # 简单连通性自检
    try:
        api = IMAAPI()
        print(json.dumps({"ok": True, "msg": "凭证加载成功"}))
    except IMAAPIError as e:
        print(json.dumps({"ok": False, "code": e.code, "msg": e.msg}))
