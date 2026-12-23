#!/usr/bin/env python3
"""Persist an already-adopted reference as the pet's durable reference.png."""

from __future__ import annotations

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys

from pet_transaction import atomic_bytes, transaction_info, transactional_pet
from paths import ensure_user_dir


@transactional_pet
def persist_reference(pet_id: str, reference: Path) -> dict:
    reference = reference.expanduser().resolve(strict=True)
    if not reference.is_file():
        raise ValueError("基准图不是普通文件：" + str(reference))
    from PIL import Image

    with Image.open(reference) as image:
        image.load()
        if image.mode not in {"RGB", "RGBA"}:
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        payload = BytesIO()
        image.save(payload, format="PNG")

    info = transaction_info(ensure_user_dir(pet_id))
    target = Path(info["userDir"]) / "reference.png"
    data = payload.getvalue()
    if target.is_file() and target.read_bytes() != data:
        raise ValueError("已有 user/reference.png 与本次 adopt 基准图不同；拒绝静默覆盖")
    atomic_bytes(target, data)
    return {"ok": True, "petId": pet_id, "source": str(reference), "referencePath": str(target)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pet-id", required=True)
    parser.add_argument("--reference", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        print(json.dumps(persist_reference(args.pet_id, args.reference), ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
