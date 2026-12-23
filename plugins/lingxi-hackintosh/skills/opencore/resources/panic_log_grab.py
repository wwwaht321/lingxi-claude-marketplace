#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
panic_log_grab.py — 黑苹果 macOS 内核 panic 日志定位器
用途：从黑苹果 macOS 系统卷的 /Library/Logs/DiagnosticReports/ 自动抓最新 .panic，
     按"三段式"提取并直接给出定位结论（子系统 / 崩溃阶段 / 肇事 kext）。

用法：
  python3 panic_log_grab.py <.panic文件 或 文本文件>          # 解析指定文件
  python3 panic_log_grab.py <DiagnosticReports目录> [N]       # 取该目录里最新 N 个（默认1）.panic
  cat x.panic | python3 panic_log_grab.py -                   # 从标准输入读

"三段式"= ① panic 字符串定子系统  ② Panicked task(pid/进程)定崩溃阶段
          ③ backtrace 里非 com.apple.* 的 kext = 黑苹果第三方肇事嫌疑（重点）
"""
import sys, os, re, glob, time

def latest_panic(dirpath, n=1):
    files = [f for f in os.listdir(dirpath)
             if f.endswith('.panic') and not f.startswith('.')]
    if not files:
        return []
    files.sort(key=lambda f: os.path.getmtime(os.path.join(dirpath, f)), reverse=True)
    return files[:n]

def classify_subsys(msg):
    m = msg.lower()
    if 'iogmd' in m or 'iodma' in m or 'iomemorydescriptor' in m or 'dma' in m:
        return 'IOKit DMA（USB / 显卡 / 存储的内存描述符）'
    if 'usb' in m:
        return 'USB 子系统'
    if 'gpu' in m or 'graphics' in m or 'agp' in m or 'display' in m:
        return '显卡 / 图形子系统'
    if 'nvme' in m or 'ata' in m or 'sd' in m:
        return '存储子系统'
    return '通用内核（需看字符串细节）'

def classify_stage(proc):
    p = proc.lower()
    return {
        'configd': '早期系统配置守护（开机后系统服务初始化）',
        'launchd': '早期系统初始化',
        'kernel': '内核早期 / 启动阶段',
        'windowserver': '图形渲染',
        'loginwindow': '登录阶段',
        'kernel_task': '内核后台任务（早期）',
    }.get(p, f'{proc}（自定义进程，看其职责）')

def parse(text):
    lines = text.splitlines()
    msg = None
    for ln in lines:
        m = re.match(r'\s*panic\(cpu \d+ caller [0-9a-fx]+\):\s*(.+)', ln)
        if m:
            msg = m.group(1).strip()
            break
    task = pid = proc = None
    m = re.search(r'Panicked task [0-9a-fx]+: \d+ threads: pid (\d+): (\S+)', text)
    if m:
        pid, proc = m.group(1), m.group(2)
    kexts = {}
    m = re.search(r'Kernel Extensions in backtrace:', text)
    if m:
        seg = text[m.end():]
        end = re.search(r'(Process name|Mac OS version|Kernel version)', seg)
        if end:
            seg = seg[:end.start()]
        for km in re.finditer(r'([a-zA-Z0-9._-]+\.[a-zA-Z0-9._-]+)\(([\d.]+)\)', seg):
            kexts.setdefault(km.group(1), km.group(2))
    thirdparty = {k: v for k, v in kexts.items() if not k.startswith('com.apple.')}
    apple = {k: v for k, v in kexts.items() if k.startswith('com.apple.')}
    return msg, pid, proc, thirdparty, apple

def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    arg = sys.argv[1]
    if arg == '-':
        text = sys.stdin.read()
        files = ['<stdin>']
    elif os.path.isdir(arg):
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 1
        names = latest_panic(arg, n)
        if not names:
            print(f"[无] {arg} 下没有 .panic 文件；请确认已挂载黑苹果 macOS 系统卷，"
                  f"且路径是 /Library/Logs/DiagnosticReports/")
            return
        text = "\n\n##########\n\n".join(
            open(os.path.join(arg, f)).read() for f in names)
        files = [f"{arg}/{f}" for f in names]
    else:
        text = open(arg).read()
        files = [arg]

    print(f"===== panic 日志定位  来源: {', '.join(files)} =====\n")
    msg, pid, proc, tp, ap = parse(text)
    print("① panic 字符串:")
    print(f"   {msg}")
    print(f"   → 子系统判定: {classify_subsys(msg or '')}")
    print("\n② Panicked task:")
    print(f"   pid {pid} 进程 {proc}")
    print(f"   → 崩溃阶段: {classify_stage(proc or '')}" if proc else "   → 未匹配到 Panicked task")
    print("\n③ backtrace 中的 kext:")
    if tp:
        print("   ★ 非 Apple（黑苹果第三方，肇事嫌疑，按序重点查）:")
        for k, v in tp.items():
            print(f"      - {k}  v{v}")
    else:
        print("   ★ 未检出非 Apple kext（panic 或在内核/Apple 驱动内部）")
    if ap:
        print(f"   （依赖的 Apple 内核/驱动 {len(ap)} 个，仅佐证）")
    print("\n===== 定位结论 =====")
    if tp:
        suspects = "、".join(f"{k}({v})" for k, v in tp.items())
        print(f"   崩溃发生在 {proc} 阶段的 {classify_subsys(msg or '')}，"
              f"肇事嫌疑 kext：{suspects}。")
        print("   下一步：用 kext_version_audit.py 核这些 kext 相对基线是否降版；"
              f"重点看 {next(iter(tp))} 的版本 / 是否与当前内核兼容。")
    else:
        print(f"   崩溃在 {proc} 阶段、子系统 {classify_subsys(msg or '')}，无第三方 kext，"
              f"查 OpenCore 二进制版本 / ACPI / 内核参数。")

if __name__ == '__main__':
    main()
