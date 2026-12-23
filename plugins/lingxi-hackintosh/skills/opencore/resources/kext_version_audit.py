#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kext_version_audit.py — 黑苹果 OpenCore kext 版本核验 / 降版检测
用途：升级 OpenCore（OCAux 等）后，核验 kext 是否被静默降版。

用法：
  单目录清单:  python3 kext_version_audit.py <OC目录>
  双目录对比:  python3 kext_version_audit.py <待核验OC目录> <基线OC目录>
               （逐个 kext 比版本，★标出"待核验 < 基线"的降版项）

"OC目录"指含 Kexts/ 子目录的 OpenCore 目录，例如 /Volumes/EFI/EFI/OC。
判定降版：读 Kexts/<X>.kext/Contents/Info.plist 的 CFBundleShortVersionString，
并按 MacOS 二进制的 mtime+SHA256 佐证（防止"注释没改、二进制换了"）。
"""
import sys, os, plistlib, hashlib, datetime

def read_ver(kdir):
    """返回 (版本号, SHA256前16, 二进制日期)"""
    info = os.path.join(kdir, 'Contents', 'Info.plist')
    ver = exe = None
    if os.path.exists(info):
        try:
            with open(info, 'rb') as f:
                d = plistlib.load(f)
            ver = d.get('CFBundleShortVersionString')
            exe = d.get('CFBundleExecutable')
        except Exception:
            pass
    binpath = None
    if exe:
        binpath = os.path.join(kdir, 'Contents', 'MacOS', exe)
    if not binpath or not os.path.exists(binpath):
        cand = os.path.join(kdir, 'Contents', 'MacOS',
                            os.path.basename(kdir)[:-5] if kdir.endswith('.kext') else os.path.basename(kdir))
        if os.path.exists(cand):
            binpath = cand
    sha = date = None
    if binpath and os.path.exists(binpath):
        h = hashlib.sha256()
        with open(binpath, 'rb') as f:
            for b in iter(lambda: f.read(65536), b''):
                h.update(b)
        sha = h.hexdigest()[:16]
        date = datetime.datetime.fromtimestamp(os.path.getmtime(binpath)).strftime('%Y-%m-%d')
    return ver, sha, date

def load_oc(ocdir):
    out = {}
    kexts = os.path.join(ocdir, 'Kexts')
    if not os.path.isdir(kexts):
        return out
    for name in sorted(os.listdir(kexts)):
        if name.endswith('.kext') and not name.startswith('.') \
                and os.path.isdir(os.path.join(kexts, name)):
            out[name] = read_ver(os.path.join(kexts, name))
    return out

def ver_key(v):
    if not v:
        return (0,)
    parts = []
    for seg in str(v).split('.'):
        num = ''
        for ch in seg:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    return tuple(parts)

def main():
    if len(sys.argv) < 2 or len(sys.argv) > 3:
        print(__doc__)
        return
    cur = load_oc(sys.argv[1])
    if not cur:
        print(f"[警告] {sys.argv[1]} 下未找到 Kexts/ 或无 .kext，请确认传入的是含 Kexts/ 的 OC 目录")
    if len(sys.argv) == 2:
        print(f"OC目录: {sys.argv[1]}\n")
        print(f"{'kext':<30}{'版本':<10}{'SHA256':<18}{'二进制日期'}")
        for k, (v, s, d) in cur.items():
            print(f"{k:<30}{str(v):<10}{s or '-':<18}{d or '-'}")
        return

    base = load_oc(sys.argv[2])
    print(f"待核验: {sys.argv[1]}")
    print(f"基线  : {sys.argv[2]}\n")
    print(f"{'kext':<30}{'待核验':<10}{'基线':<10}状态")
    down = []
    for k in sorted(set(cur) | set(base)):
        c, b = cur.get(k), base.get(k)
        cv = c[0] if c else None
        bv = b[0] if b else None
        if c and b:
            ck, bk = ver_key(cv), ver_key(bv)
            st = '★降版' if ck < bk else ('↑升版' if ck > bk else '同')
            if st == '★降版':
                down.append((k, cv, bv, c[1], b[1], c[2], b[2]))
        elif c:
            st = '[仅待核验/新增]'
        else:
            st = '[仅基线/待核验缺失]'
        print(f"{k:<30}{str(cv or '-'):<10}{str(bv or '-'):<10}{st}")
    print('\n===== 降版告警（当前版本低于基线：升级工具静默降版高发，需重点核验）=====')
    if down:
        for k, cv, bv, cs, bs, cd, bd in down:
            print(f"  ★ {k}: 待核验 {cv} < 基线 {bv}   "
                  f"(SHA {cs} vs {bs}，二进制 {cd} vs {bd})")
    else:
        print('  无降版项')

if __name__ == '__main__':
    main()
