"""Conservative local CJK font checks. Standard library + the existing Chromium page.

CSS check()/canvas metrics cannot prove an installed face or a physical weight.
Use local() load, CDP's actual rendered face, and OpenType weight metadata together.
No font downloads, system configuration changes, or persistent cache.
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path


SAMPLE = "中文字体汉字测试"


def candidate_specs():
    families = {
        "win32": ["Microsoft YaHei", "Noto Sans CJK SC", "SimHei"],
        "darwin": ["PingFang SC", "Heiti SC", "Noto Sans CJK SC"],
    }.get(sys.platform, ["Noto Sans CJK SC", "Noto Sans CJK", "WenQuanYi Zen Hei"])
    return [{"family": f, "weight": w} for f in families for w in ("400", "700")]


def _read_faces(path):
    """Read only SFNT/TTC metadata tables, never glyph data. Invalid data fails closed."""
    with path.open("rb") as stream:
        size = path.stat().st_size

        def read(offset, length):
            if offset < 0 or length < 0 or offset + length > size or length > 2_000_000:
                raise ValueError("invalid or oversized font metadata")
            stream.seek(offset)
            data = stream.read(length)
            if len(data) != length:
                raise ValueError("truncated font metadata")
            return data

        header = read(0, 12)
        offsets = [0]
        if header[:4] == b"ttcf":
            count = struct.unpack_from(">I", header, 8)[0]
            if not 0 < count <= 64:
                raise ValueError("invalid TTC face count")
            offsets = struct.unpack(f">{count}I", read(12, count * 4))
        result = []
        for offset in offsets:
            header = read(offset, 12)
            if header[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
                raise ValueError("unsupported font container")
            count = struct.unpack_from(">H", header, 4)[0]
            if count > 256:
                raise ValueError("invalid table count")
            records = read(offset + 12, count * 16)
            tables = {}
            for i in range(count):
                tag, _, start, length = struct.unpack_from(">4sIII", records, i * 16)
                tables[tag] = (start, length)
            names = read(*tables[b"name"])
            _, count, strings = struct.unpack_from(">HHH", names)
            aliases, ps_names = set(), set()
            for i in range(count):
                platform, _, _, name_id, length, start = struct.unpack_from(">6H", names, 6 + i * 12)
                if name_id not in (1, 6, 16):
                    continue
                raw = names[strings + start:strings + start + length]
                if len(raw) != length:
                    raise ValueError("truncated font name")
                value = raw.decode("utf-16-be" if platform in (0, 3) else "mac_roman").strip()
                (ps_names if name_id == 6 else aliases).add(value.casefold())
            os2 = read(*tables[b"OS/2"])
            weight = struct.unpack_from(">H", os2, 4)[0]
            italic = bool(struct.unpack_from(">H", os2, 62)[0] & 1)
            result.append({"families": aliases, "postscript": ps_names,
                           "weight": weight, "italic": italic,
                           "variable": b"fvar" in tables, "path": str(path)})
        return result


def _font_inventory():
    """Bounded installed-font locations only. Called once per opt-in probe."""
    paths, errors = set(), []
    try:
        if sys.platform == "win32":
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts") as key:
                        for i in range(winreg.QueryInfoKey(key)[1]):
                            _, value, _ = winreg.EnumValue(key, i)
                            path = Path(os.path.expandvars(value))
                            if not path.is_absolute():
                                path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / path
                            paths.add(path)
                except FileNotFoundError:
                    pass
        elif sys.platform.startswith("linux") and shutil.which("fc-list"):
            proc = subprocess.run(["fc-list", "--format=%{file}\n"], capture_output=True,
                                  text=True, timeout=5, check=True)
            paths.update(Path(p) for p in proc.stdout.splitlines() if p)
        elif sys.platform == "darwin":
            for root in (Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"):
                for path in root.rglob("*"):
                    if path.suffix.lower() in (".ttf", ".otf", ".ttc", ".otc"):
                        paths.add(path)
                    if len(paths) > 2000:
                        raise ValueError("font inventory limit exceeded")
        else:
            errors.append("installed font inventory unavailable on this platform")
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    faces = []
    for path in sorted(paths)[:2000]:
        if path.suffix.lower() not in (".ttf", ".otf", ".ttc", ".otc"):
            continue
        try:
            faces.extend(_read_faces(path))
        except Exception as exc:
            errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
    if len(paths) > 2000:
        errors.append("font inventory limit exceeded")
    return faces, errors


def _classify(spec, local, rendered, faces, inventory_errors):
    item = {**spec, "status": "unknown", "available": False, "familyStatus": "unknown",
            "weightStatus": "unknown", "renderedFonts": rendered}
    family = spec["family"].casefold()
    weight = int({"normal": "400", "bold": "700"}.get(spec["weight"].lower(), spec["weight"]))
    known = [f for f in faces if family in f["families"]]
    if local.get("error"):
        item.update(reason="FONT_DETECTION_FAILED", error=local["error"])
    elif not local.get("loaded"):
        if not known and not inventory_errors:
            item.update(status="unavailable", familyStatus="unavailable", reason="FONT_NOT_INSTALLED")
        else:
            item.update(reason="FONT_LOCAL_LOAD_UNCONFIRMED", error=local.get("reason", ""))
    else:
        item["familyStatus"] = "available"
        actual = [f for f in rendered if f.get("glyphCount", 0) > 0]
        matching = []
        for font in actual:
            matches = [f for f in known if font.get("postScriptName", "").casefold() in f["postscript"]
                       and not f["italic"] and not font.get("isCustomFont")]
            if len(matches) != 1 or matches[0]["variable"]:
                item["reason"] = "FONT_FACE_OR_WEIGHT_UNCONFIRMED"
                return item
            matching.append(matches[0])
        if not matching:
            item["reason"] = "FONT_RENDER_UNCONFIRMED"
        elif any(f["weight"] != weight for f in matching):
            item.update(status="unavailable", weightStatus="unavailable", reason="FONT_WEIGHT_UNAVAILABLE")
        else:
            item.update(status="available", available=True, weightStatus="available", reason="FONT_CONFIRMED")
    return item


def check_fonts(page, specs):
    started = time.perf_counter()
    report = {"status": "unknown", "checks": [], "recommendation": None,
              "sample": SAMPLE, "method": "local-load+CDP-rendered-face+OpenType-weight"}
    session = None
    token = "pdf-font-" + uuid.uuid4().hex
    try:
        faces, errors = _font_inventory()
        report["inventoryWarnings"] = errors
        session = page.context.new_cdp_session(page)
        session.send("DOM.enable")
        session.send("CSS.enable")
        document = session.send("DOM.getDocument")["root"]["nodeId"]
        for i, spec in enumerate(specs):
            node_id = f"{token}-{i}"
            local = page.evaluate(r"""async ({family, weight, id, sample}) => {
              const quote = s => '"' + s.replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"';
              let timer;
              try {
                const face = new FontFace(id, `local(${quote(family)})`);
                await Promise.race([face.load(), new Promise((_, reject) => {
                  timer = setTimeout(() => reject(new Error('font probe timeout')), 3000);
                })]);
                const node = document.createElement('span');
                node.id = id;
                node.textContent = sample;
                node.style.cssText = 'all:initial;position:fixed;left:0;top:0;font-size:32px;';
                node.style.fontFamily = quote(family) + ', monospace';
                node.style.fontWeight = weight;
                node.style.fontSynthesis = 'none';
                document.body.append(node);
                node.getBoundingClientRect();
                return {loaded:true};
              } catch (e) {
                return e.name === 'NetworkError' ? {loaded:false, reason:String(e)} : {error:String(e)};
              } finally { clearTimeout(timer); }
            }""", {**spec, "id": node_id, "sample": SAMPLE})
            rendered = []
            if local.get("loaded"):
                node = session.send("DOM.querySelector", {"nodeId": document, "selector": "#" + node_id})["nodeId"]
                rendered = session.send("CSS.getPlatformFontsForNode", {"nodeId": node})["fonts"]
            report["checks"].append(_classify(spec, local, rendered, faces, errors))
        for family in dict.fromkeys(s["family"] for s in specs):
            checks = [c for c in report["checks"] if c["family"] == family]
            if checks and all(c["status"] == "available" for c in checks):
                report["recommendation"] = {"family": family, "weights": [c["weight"] for c in checks]}
                break
        statuses = {c["status"] for c in report["checks"]}
        report["status"] = "available" if report["recommendation"] else (
            "unavailable" if statuses == {"unavailable"} else "unknown")
    except Exception as exc:
        report.update(status="unknown", error=f"{type(exc).__name__}: {exc}")
        completed = len(report["checks"])
        report["checks"].extend({**s, "status": "unknown", "available": False,
                                 "reason": "FONT_DETECTION_FAILED", "error": report["error"]}
                                for s in specs[completed:])
    finally:
        try:
            page.evaluate("prefix => document.querySelectorAll('[id]').forEach(n => {if(n.id.startsWith(prefix)) n.remove()})", token)
        except Exception as exc:
            report["cleanupWarning"] = str(exc)
        if session is not None:
            try:
                session.detach()
            except Exception as exc:
                report["cleanupWarning"] = str(exc)
        report["elapsedMs"] = round((time.perf_counter() - started) * 1000, 3)
    return report
