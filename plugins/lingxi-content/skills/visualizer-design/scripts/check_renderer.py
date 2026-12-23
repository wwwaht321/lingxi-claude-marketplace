#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""visualizer-design renderer 机械校验（出手前硬门）。

用法：
  python check_renderer.py <file.html>          校验 embedded_visualization HTML 片段
  python check_renderer.py --mermaid <file.mmd> 校验 Mermaid 源文件

分级：
  [E] 硬失败，必须修复后才能提交 embedded_visualization / 贴代码块
  [W] 建议查看，可放行
退出码：0 = 无 [E]；1 = 存在 [E]；2 = 用法/IO 错误。
"""
import json
import os
import re
import subprocess
import sys
import tempfile

MERMAID_HEADS = ("flowchart", "graph", "sequenceDiagram", "gantt",
                 "classDiagram", "erDiagram", "stateDiagram")


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def check_html(text):
    """校验 embedded_visualization HTML 片段，返回 (errors, warns)。"""
    errors, warns = [], []  # (line_no, rule, message)
    lines = text.split("\n")
    compact = re.sub(r"\s*:\s*", ":", text)

    # R1 结构禁项
    for i, ln in enumerate(lines, 1):
        for pat, name in ((r"<!DOCTYPE", "DOCTYPE"), (r"<html[\s>]", "<html>"),
                          (r"<head[\s>]", "<head>"), (r"<body[\s>]", "<body>")):
            if re.search(pat, ln, re.I):
                errors.append((i, "R1", "%s 不应出现（HTML 片段，非完整文档）" % name))
        if re.search(r"<h[1-3][\s>]", ln, re.I):
            warns.append((i, "R14", "标题标签 <h1-3>：图名应走 embedded_visualization 的 name"))

    # R2 根容器宽高
    if "width:100%" not in compact:
        errors.append((1, "R2", "缺少 width:100% 容器（画布 0 宽静默失败）"))
    if "max-width" not in compact:
        warns.append((1, "R2", "未见 max-width 限宽（超宽宿主应封顶）"))
    if "height" not in compact and "<svg" not in text:
        errors.append((1, "R2", "容器无 height/自然撑高声明"))

    # R3 SVG 尺寸写法
    for i, ln in enumerate(lines, 1):
        if re.search(r"<svg[^>]*viewBox", ln, re.I) or re.search(r"<svg[^>]*viewbox", ln):
            pass
        elif re.search(r"<svg", ln, re.I):
            errors.append((i, "R3", "<svg> 缺 viewBox"))
        if re.search(r"height=[\"']auto", ln):
            errors.append((i, "R3", 'height="auto" 属性位非法（用 style="height:auto"）'))

    # R4 视口与根高
    for i, ln in enumerate(lines, 1):
        if "100vh" in ln or "100dvh" in ln:
            errors.append((i, "R4", "视口单位 100vh 禁用"))
        if re.search(r"height:\s*100%", ln):
            errors.append((i, "R4", "height:100% 根高度禁用"))
        if re.search(r"calc\(100%", ln):
            errors.append((i, "R4", "calc(100%…) 布局易与自适应 iframe 冲突"))

    # R5 DOMContentLoaded
    for i, ln in enumerate(lines, 1):
        if "DOMContentLoaded" in ln:
            errors.append((i, "R5", "禁用 DOMContentLoaded（Shadow DOM 不触发）"))

    # R6 地图
    map_words = ("registermap", "leaflet", "mapbox", "amap",
                 "baidumap", "高德地图", "type:'map'", 'type:"map"')
    for i, ln in enumerate(lines, 1):
        low = ln.lower()
        for w in map_words:
            if w in low:
                errors.append((i, "R6", "地图组件/库禁用（%s）" % w))
                break
        if re.search(r"\bgeo\s*:", ln):
            errors.append((i, "R6", "ECharts geo 组件禁用"))

    # R7 CDN 域名
    for m in re.finditer(r"<script[^>]*src=[\"']([^\"']+)[\"']", text):
        url = m.group(1)
        i = line_of(text, m.start())
        if url.startswith("http"):
            if "bootcdn" in url.lower():
                errors.append((i, "R7", "BootCDN 严禁"))
            elif "jsdelivr" not in url.lower():
                warns.append((i, "R7", "CDN 非 jsDelivr（%s）" % url))

    # 提取 JS script 块（跳过 application/json）
    scripts = []
    for m in re.finditer(r"<script(?![^>]*application/json)([^>]*)>(.*?)</script>",
                         text, re.S | re.I):
        body = m.group(2)
        if body.strip():
            scripts.append((line_of(text, m.start()), body))
    has_js = bool(scripts)

    # R8 IIFE
    for start, body in scripts:
        if not body.strip().startswith("(function"):
            warns.append((start, "R8", "script 未以 IIFE (function(){…}) 包裹"))

    # R9/R10 try-catch 与 DOM 判空
    if has_js:
        all_js = "\n".join(b for _, b in scripts)
        if "try" not in all_js or "catch" not in all_js:
            warns.append((scripts[0][0], "R9", "script 缺 try/catch 主逻辑包裹"))
        if "getElementById" in all_js and not re.search(r"if\s*\(\s*!", all_js):
            warns.append((scripts[0][0], "R10", "getElementById 后未见判空 if (!el) return"))

    # R11 硬编码色（剔除 var()/token() 合法模式后查 hex）
    for i, ln in enumerate(lines, 1):
        rest = re.sub(r"var\(--[^)]*\)", "", ln)
        rest = re.sub(r"token\(\s*['\"][^'\"]+['\"]\s*,\s*['\"][^'\"]*['\"]\s*\)", "", rest)
        for m in re.finditer(r"#[0-9a-fA-F]{6}(?![0-9a-fA-F])|#[0-9a-fA-F]{3}(?![0-9a-fA-F])", rest):
            warns.append((i, "R11", "疑似硬编码色 %s（不在 var()/token() 内）" % m.group(0)))

    # R12 ES5（仅 script 内）
    if has_js:
        for start, body in scripts:
            for i, ln in enumerate(body.split("\n"), start):
                if "=>" in ln:
                    errors.append((i, "R12", "箭头函数禁用（ES5）"))
                if re.search(r"\blet\s", ln):
                    errors.append((i, "R12", "let 禁用（ES5）"))
                if re.search(r"\bconst\s", ln):
                    errors.append((i, "R12", "const 禁用（ES5）"))
                if "`" in ln:
                    errors.append((i, "R12", "模板字符串禁用（ES5）"))
                if "?." in ln:
                    errors.append((i, "R12", "可选链 ?. 禁用（ES5）"))

    # R13 JS 语法（有 node 时机械核对）
    if has_js:
        node = None
        for cand in ("node", "node.exe"):
            try:
                subprocess.run([cand, "--version"], capture_output=True, timeout=10)
                node = cand
                break
            except Exception:
                continue
        if node:
            for start, body in scripts:
                with tempfile.NamedTemporaryFile("w", suffix=".js",
                                                 delete=False, encoding="utf-8") as f:
                    f.write(body)
                    tmp = f.name
                try:
                    r = subprocess.run([node, "--check", tmp], capture_output=True,
                                       timeout=15, text=True, encoding="utf-8")
                    if r.returncode != 0:
                        msg = (r.stderr or "").strip().split("\n")[0]
                        errors.append((start, "R13", "JS 语法错误：%s" % msg[:90]))
                finally:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

    # R15 单 renderer 行数
    if len(lines) > 300:
        warns.append((1, "R15", "renderer 超 300 行（%d），考虑拆分模块" % len(lines)))

    # R16 CSS 命名色
    named = {"white", "black", "red", "blue", "green", "gray", "grey",
             "yellow", "orange", "purple", "pink", "cyan", "brown"}
    for i, ln in enumerate(lines, 1):
        for m in re.finditer(r"(?:fill|stroke|color|background)\s*[:=]\s*[\"']?\s*([a-zA-Z]+)\b", ln):
            if m.group(1).lower() in named:
                warns.append((i, "R16", "命名色 %s 应改主题变量 var(--x,#fallback)" % m.group(1)))

    # R17 连线误用 --border（卡片描边合法，line/path 结构线不合法）
    for i, ln in enumerate(lines, 1):
        if re.search(r"<line[^>]*stroke\s*:\s*var\(--border", ln):
            warns.append((i, "R17", "line 结构线误用 --border（深色下 1.6:1 不可见）"))

    # R18 style 块
    if re.search(r"<style[\s>]", text, re.I):
        warns.append((1, "R18", "<style> 块出现：CSS 应内联（style 标签仅限伪元素场景）"))

    # R19 ECharts 特征
    if has_js:
        for start, body in scripts:
            if "echarts.init" in body:
                if "window.echarts" not in body:
                    warns.append((start, "R19", "echarts.init 前未见 window.echarts 判在"))
                if re.search(r"\btitle\s*:\s*\{", body):
                    warns.append((start, "R19", "option 设了 title（图名应走 embedded_visualization 的 name）"))
                if "triggerOn" not in body:
                    warns.append((start, "R19", "tooltip 未见 triggerOn:'click'"))
                hit_comment = False
                for i, ln in enumerate(body.split("\n"), start):
                    s = ln.strip()
                    if s.startswith("//") or " // " in ln:
                        warns.append((i, "R19", "script 内注释（解析风险，应去除）"))
                        hit_comment = True
                    if hit_comment:
                        break

    # R20 主 svg viewBox 宽高 4px 对齐
    for i, ln in enumerate(lines, 1):
        if re.search(r"<svg[^>]*viewBox", ln, re.I):
            m = re.search(r"viewBox=[\"'][\s]*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)", ln)
            if m:
                try:
                    w, h = float(m.group(3)), float(m.group(4))
                    if w % 4 or h % 4:
                        warns.append((i, "R20", "viewBox 宽高未对齐 4px（%g×%g）" % (w, h)))
                except ValueError:
                    pass

    # R21 <TEXT> 大写标签
    for i, ln in enumerate(lines, 1):
        if re.search(r"<TEXT[\s>]", ln):
            errors.append((i, "R1", "<TEXT> 大写标签非法（应为 <text>）"))

    # R22 img src 非 https
    for m in re.finditer(r"<img[^>]+src=[\"']http:[^\"']*[\"']", text):
        warns.append((line_of(text, m.start()), "R22", "img src 非 https"))

    return errors, warns


def check_mermaid(text):
    """校验 Mermaid 源文件，返回 (errors, warns)。"""
    errors, warns = [], []
    lines = text.split("\n")

    # M1 白名单头（跳过整个 %%{init...}}%% directive 块）
    head = None
    in_directive = False
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if re.search(r"%%\{init", s):
            in_directive = True
            continue
        if in_directive:
            if "}}%%" in s:
                in_directive = False
            continue
        if not s.startswith("%%"):
            head = s
            break
    if head is None:
        errors.append((1, "M1", "未找到图声明行"))
    else:
        i = lines.index(head) + 1
        if not head.startswith(MERMAID_HEADS):
            errors.append((i, "M1", "图型不在白名单（时序/甘特/类图/流程图/ER/状态机）"))
        elif head.startswith("graph"):
            warns.append((i, "M1", "graph 是 flowchart 别名，建议写 flowchart"))

    # M2 directive 拦截（Agent 零样式，样式由前端模板注入）
    for i, ln in enumerate(lines, 1):
        if re.search(r"%%\{init", ln):
            errors.append((i, "M2", "Agent 通道禁止 %%{init}%% directive（样式由前端注入）"))
            break

    # M3 样式语句拦截（Agent 零样式，class 标记除外）
    for i, ln in enumerate(lines, 1):
        if re.search(r"^\s*classDef\s", ln):
            errors.append((i, "M3", "Agent 通道禁止 classDef（前端按语义类拼接）"))
        if re.search(r"^\s*linkStyle\s", ln):
            errors.append((i, "M3", "Agent 通道禁止 linkStyle（前端注入）"))
        if re.search(r"^\s*style\s+\w+\s", ln):
            errors.append((i, "M3", "Agent 通道禁止 style 语句（前端注入）"))

    # M4 autonumber
    for i, ln in enumerate(lines, 1):
        if re.search(r"\bautonumber\b", ln):
            errors.append((i, "M4", "autonumber 禁用（序号圆点丑）"))
        # M5 %% 注释必须独占行
        s = ln.lstrip()
        if "%%" in s and not s.startswith("%%"):
            warns.append((i, "M5", "%% 注释应独占行"))

    return errors, warns


def main():
    args = sys.argv[1:]
    mermaid_mode = False
    if args and args[0] == "--mermaid":
        mermaid_mode = True
        args = args[1:]
    if len(args) != 1:
        sys.stderr.write(__doc__)
        return 2
    path = args[0]
    if not os.path.isfile(path):
        sys.stderr.write("文件不存在: %s\n" % path)
        return 2
    with open(path, encoding="utf-8") as f:
        text = f.read()
    errors, warns = check_mermaid(text) if mermaid_mode else check_html(text)

    for i, rule, msg in errors:
        print("[E|%s] line %d: %s" % (rule, i, msg))
    for i, rule, msg in warns:
        print("[W|%s] line %d: %s" % (rule, i, msg))
    print("---- %d error, %d warning ----" % (len(errors), len(warns)))
    if errors:
        print("RESULT: FAIL（修复全部 [E] 后再提交）")
        return 1
    print("RESULT: PASS%s" % ("（含 [W]，建议复核）" if warns else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
