"""HTML and DOCX writer primitives for report generation."""

from .word import build_docx
from xml.sax.saxutils import escape as _esc



def esc(s):
    return _esc(str(s if s is not None else ""))


def esc_ml(s):
    return esc(s).replace("\n", "<br>")


def _toc_label(t):
    """目录文案：去掉章节标题里的「一、二、…」前缀（目录另有序号）。"""
    t = str(t)
    if len(t) > 1 and t[0] in "一二三四五六七八九十" and "、" in t[:4]:
        return t.split("、", 1)[1]
    return t

_HTML_CSS = """
/* Offline copy of the platform document workspace palette. */
:root{
--paper:#f4f7fc;--card:#ffffff;--ink:#19253b;--ink2:#667085;--line:#e1e6ef;
--accent:#2456c6;--hover:#224fba;--soft:#edf3ff;--border:#d5deed;
--high:#b93838;--review:#a35a09;--tip:var(--accent);--ok:#127051;
--sans:system-ui,"PingFang SC","Microsoft YaHei",sans-serif;--display:var(--sans);--hud:var(--sans)}
*{box-sizing:border-box}
body{margin:0;font:15px/1.7 var(--sans);color:var(--ink);background:var(--paper)}
.shell{display:flex;align-items:stretch}
.toc{position:sticky;top:0;height:100vh;overflow:auto;flex:none;width:246px;background:white;
padding:32px 18px;border-right:1px solid var(--line)}
.brand{color:var(--accent);font-size:21px;font-weight:700}
.bt{font-size:15px;font-weight:600;margin:4px 0 22px;color:#24324b}
.toc nav a{display:flex;align-items:baseline;gap:10px;color:#46556d;text-decoration:none;
font-size:14px;padding:10px;margin:4px 0;border-radius:6px}
.toc nav a:hover,.toc nav a.on{background:var(--soft);color:var(--accent)}
.toc nav a.on{font-weight:600}
.toc .i{flex:none;white-space:nowrap;font-size:12px;font-variant-numeric:tabular-nums}
.sfoot{margin:22px 0;border-top:1px solid var(--line);padding-top:16px;font-size:12px;color:var(--ink2)}
.content{flex:1;min-width:0}
.inner{background:white;border:1px solid var(--line);border-radius:10px}
.cover{padding-bottom:22px;border-bottom:1px solid var(--line)}
.kicker{font-size:14px;color:var(--accent);font-weight:600}
.cover h1{margin:6px 0 14px}
.meta{display:flex;gap:6px 24px;flex-wrap:wrap;color:#46556d;font-size:13px}
.meta b{font-weight:400;color:var(--ink2);margin-right:5px}
h2{font-size:20px;scroll-margin-top:18px;margin:32px 0 16px;padding-left:12px;
border-left:4px solid var(--accent);line-height:1.35;color:#24324b}
h3{font-size:16px;margin:18px 0 8px;padding:8px 12px;color:#24324b;background:var(--paper)}
p{margin:6px 0;color:#24324b}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;color:var(--ink2);margin-bottom:4px}
.legend i{display:inline-block;width:8px;height:8px;border-radius:0;margin-right:5px;vertical-align:-1px}
/* ---- 指标 ---- */
.metrics{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin:16px 0 10px;background:transparent;border:0}
.metric{position:relative;background:var(--card);border:1px solid var(--line);border-radius:0;
padding:18px 10px 14px;text-align:center;overflow:hidden;box-shadow:0 8px 20px rgba(36,48,64,.05)}
.metric:before{content:"";position:absolute;top:0;left:0;right:0;height:2px;background:var(--accent)}
.metric.high:before{background:var(--high)}.metric.review:before{background:var(--review)}
.metric.tip:before{background:var(--tip)}.metric.ok:before{background:var(--accent)}
.metric .n{font-family:var(--hud);font-size:32px;font-weight:700;line-height:1;color:var(--ink);letter-spacing:.5px}
.metric.high .n{color:var(--high);text-shadow:none}
.metric.review .n{color:var(--review)}.metric.tip .n{color:var(--accent);text-shadow:none}
.metric .l{font-size:13px;color:var(--ink2);margin-top:8px;letter-spacing:.6px}
/* ---- 摘要 ---- */
.callout{position:relative;background:var(--soft);border:1px solid var(--line);border-left:3px solid var(--accent);border-radius:0;
padding:18px 20px;margin:20px 0;font-size:16px;color:var(--ink);font-weight:500;font-family:var(--display);line-height:1.7}
.callout:before{content:"摘要";position:absolute;top:-9px;left:14px;background:white;font-family:var(--hud);
font-size:12px;letter-spacing:2.2px;color:var(--accent);padding:0 6px;font-weight:700}
/* ---- 问题卡 ---- */
.issue{background:var(--card);border:1px solid var(--line);border-left:3px solid var(--accent);
border-radius:0;padding:16px 18px;margin:12px 0;break-inside:avoid;box-shadow:0 10px 24px rgba(36,48,64,.05)}
.issue.high{border-left-color:var(--high);box-shadow:none}
.issue.review{border-left-color:var(--review)}.issue.tip{border-left-color:var(--tip)}
.ihead{display:flex;align-items:center;gap:10px;margin-bottom:2px}
.tag{font-family:var(--hud);font-size:10.5px;letter-spacing:1.4px;font-weight:700;padding:2px 7px;
border-radius:0;border:1px solid currentColor;white-space:nowrap}
.tag.high{color:var(--high)}.tag.review{color:var(--review)}.tag.tip{color:var(--tip)}.tag.other{color:var(--ink2)}
.issue h3{margin:0;font-size:15.5px;font-weight:700;color:var(--ink);
background:transparent;padding:0;border:0}
.fname{font-size:12px;color:var(--ink2);margin:1px 0 8px}
.issue p{margin:5px 0;color:#24324b;font-size:14.5px}
.evi{display:grid;gap:6px;margin:9px 0 3px}
.evi .row{padding:8px 12px;border-radius:0;font-size:13.5px;line-height:1.6}
.evi .tender{background:var(--soft);border-left:3px solid var(--accent)}
.evi .bid{background:var(--paper);border-left:3px solid var(--border)}
.evi .lbl{display:block;font-family:var(--hud);font-size:12px;letter-spacing:1.4px;color:var(--ink2);font-weight:700;margin-bottom:2px}
.sug{margin-top:8px;padding:8px 12px;background:var(--soft);border-left:2px solid var(--accent);
border-radius:0;font-size:13.5px;color:#24324b}
.sug b{color:var(--accent)}
/* ---- 项目信息表 ---- */
.facts{display:grid;grid-template-columns:minmax(112px,26%) 1fr;border:1px solid var(--line);
background:var(--card);margin:12px 0 8px;border-radius:0;overflow:hidden}
.facts dt{padding:10px 14px;font-family:var(--hud);font-size:12px;color:var(--accent);border-bottom:1px solid var(--line);
background:var(--paper);letter-spacing:.8px;display:flex;align-items:center}
.facts dd{padding:10px 16px;margin:0;border-bottom:1px solid var(--line);color:var(--ink);line-height:1.55}
.facts dt:nth-last-child(2),.facts dd:last-child{border-bottom:0}
/* ---- 分类条目 ---- */
.group{margin:18px 0 22px;counter-reset:ent}
.gt{display:flex;align-items:baseline;justify-content:space-between;gap:12px;font-family:var(--display);
font-size:17px;font-weight:600;padding:10px 14px;border-left:4px solid var(--accent);margin:0 0 10px;color:var(--ink);
background:var(--soft)}
.gt:before{content:"＋";color:var(--accent)}.group[open]>.gt:before{content:"−"}
.gt .n{margin-left:auto;font-family:var(--hud);font-size:12px;color:var(--ink2);font-weight:500;letter-spacing:.8px;white-space:nowrap}
.entry{position:relative;background:var(--card);border:1px solid var(--line);border-radius:0;
padding:12px 16px 12px 44px;margin:0 0 8px;break-inside:avoid}
.entry:before{content:counter(ent,decimal-leading-zero);counter-increment:ent;position:absolute;left:12px;top:13px;
font-family:var(--hud);font-size:12px;color:var(--accent);font-weight:700;letter-spacing:.4px}
.entry .body{margin:0;color:#24324b;line-height:1.72}
.quote{margin:8px 0 0;padding:8px 12px 8px 14px;background:var(--paper);border-left:3px solid var(--accent);
font-size:13.5px;color:#5a6470;line-height:1.7;font-family:var(--display);font-style:normal}
.quote .pg{display:inline-block;font-family:var(--hud);font-size:12px;letter-spacing:1px;
color:var(--accent);font-weight:700;margin-right:8px;font-style:normal}
/* ---- 具名卡片 ---- */
.named{display:grid;gap:8px;margin:8px 0 12px}
.named .card{background:var(--card);border:1px solid var(--line);border-radius:0;padding:12px 16px;
break-inside:avoid}
.named .card .nm{font-weight:700;font-size:15px;margin:0 0 4px;color:var(--ink)}
.named .card .dt{margin:0;color:#24324b;font-size:14.5px;line-height:1.65}
/* ---- 评分表 ---- */
.board{width:100%;border-collapse:collapse;margin:8px 0 16px;font-size:14px;
background:var(--card);border-radius:0;overflow:hidden;border:1px solid var(--line)}
.board th{text-align:left;font-family:var(--hud);font-size:13px;letter-spacing:1px;color:var(--accent);font-weight:700;
padding:10px 12px;border-bottom:1px solid var(--border);background:var(--soft)}
.board td{padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
.board td.comp{font-family:var(--display);font-weight:600;background:var(--paper);letter-spacing:.2px;width:92px}
.board td.item{width:132px;font-weight:600;color:var(--ink)}
.board td.detail{line-height:1.65;color:#24324b}
.board .pg{display:block;margin-top:4px;font-size:12px;color:var(--ink2);letter-spacing:.3px}
.board .sc{font-family:var(--hud);font-weight:700;white-space:nowrap;color:var(--accent);text-align:right;width:72px}
.board .quote{margin-top:6px}
/* ---- 优先级 ---- */
.prio{display:inline-block;font-family:var(--hud);font-size:12px;letter-spacing:1px;font-weight:700;padding:0 6px;
border-radius:0;margin-right:8px;vertical-align:2px;border:1px solid currentColor}
.prio.high{color:var(--high)}.prio.medium{color:var(--review)}.prio.low{color:var(--tip)}
/* ---- 文件清单 ---- */
.files{list-style:none;margin:10px 0 14px;padding:0;border:1px solid var(--line);background:var(--card);
border-radius:0;overflow:hidden}
.files li{display:grid;grid-template-columns:88px 1fr auto;gap:12px;padding:10px 14px;
border-bottom:1px solid var(--line);align-items:baseline}
.files li:last-child{border-bottom:0}
.files .role{font-family:var(--hud);font-size:13px;letter-spacing:.6px;color:var(--accent);font-weight:700}
.files .fn{color:var(--ink);font-weight:600}
.files .ex{font-size:12.5px;color:var(--ink2)}
/* ---- 查重仪表 ---- */
.meters{display:grid;gap:12px;margin:10px 0 6px}
.meter{display:grid;grid-template-columns:108px 1fr 52px;gap:10px;align-items:center}
.meter .ml{font-size:12.5px;color:var(--ink2)}
.meter .track{height:7px;background:var(--soft);border-radius:0;overflow:hidden;border:0}
.meter .track i{display:block;height:100%;background:var(--accent);border-radius:0}
.meter .mv{font-family:var(--hud);font-weight:700;font-size:13px;color:var(--ink);text-align:right}
/* ---- 对照栏 ---- */
.compare{background:var(--card);border:1px solid var(--line);border-radius:0;padding:12px 14px;margin:8px 0;
break-inside:avoid}
.compare .cmeta{font-family:var(--hud);font-size:12.5px;color:var(--ink2);margin-bottom:8px;letter-spacing:.3px}
.compare .cols{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.compare .col{padding:10px 12px;border-radius:0;font-size:13.5px;line-height:1.62}
.compare .col.a{background:var(--soft);border-left:3px solid var(--accent)}
.compare .col.b{background:var(--paper);border-left:3px solid var(--border)}
.compare .col .lbl{display:block;font-family:var(--hud);font-size:12px;letter-spacing:1.3px;color:var(--ink2);
font-weight:700;margin-bottom:4px}
.compare .col p{margin:0;color:#24324b}
/* ---- 提示行 / 清单 ---- */
.tiprow{display:grid;grid-template-columns:minmax(120px,28%) 1fr;gap:10px;padding:9px 0;
border-bottom:1px solid var(--line)}
.tiprow:last-child{border-bottom:0}
.tiprow b{font-size:14px;color:var(--ink)}
.tiprow span{color:#24324b;font-size:14px;line-height:1.6}
.chk{display:grid;grid-template-columns:22px 1fr;gap:8px;padding:8px 0;border-bottom:1px solid var(--line)}
.chk:last-child{border-bottom:0}
.chk .box{font-size:15px;color:var(--accent);line-height:1.4}
.chk .ttl{font-weight:700;font-size:14.5px;color:var(--ink)}
.chk .note{font-size:12.5px;color:var(--ink2);margin-top:2px}
.okline{margin:10px 0;padding:10px 14px;background:#f1f7f4;border-left:3px solid var(--ok);
color:#0f6b4c;border-radius:0}
/* ---- 通用 ---- */
.bullet{position:relative;margin:5px 0;padding-left:16px;color:#24324b}
.bullet:before{content:"";position:absolute;left:0;top:10px;width:5px;height:1px;background:var(--accent);transform:none}
.muted{color:var(--ink2);font-size:12.5px;margin:2px 0}
.foot{position:relative;margin-top:52px;padding-top:18px;border-top:1px solid var(--line);
display:flex;justify-content:space-between;font-size:13px;color:var(--ink2);letter-spacing:.3px}
.foot .mark{font-family:var(--display);color:var(--ink);font-weight:600}
@media print{
body{background:white}
.inner{border:0}
.ring,.meter,.legend,.metric,.board th{print-color-adjust:exact;-webkit-print-color-adjust:exact}
.issue,.metric,.callout,.entry,.named .card,.compare{break-inside:avoid}}
@media(max-width:820px){.shell{display:block}.toc{width:auto;height:auto;position:static}
.toc nav{display:flex;flex-wrap:wrap;gap:0}.toc nav a{margin:0;font-size:14.5px;padding:8px 10px}.metrics{grid-template-columns:repeat(3,1fr)}
.inner{padding:28px 20px 48px;margin:16px 12px 32px;max-width:none;outline-offset:5px}
.facts{grid-template-columns:1fr}.facts dt{border-bottom:0;padding-bottom:0}.entry{padding-left:16px}.entry:before{content:none}
.compare .cols{grid-template-columns:1fr}.files li,.meter,.tiprow{grid-template-columns:1fr}.files .ex{display:none}}

"""


class Report:
    """同时累积 HTML 片段与 docx blocks。"""

    def __init__(self, title):
        self.title = title
        self.html = []
        self.blocks = []
        self.sections = []
        self._sec = 0

    def _d(self, kind, text, **opts):
        self.blocks.append((kind, text, opts))

    def table(self, heads, rows, widths, *, checklist=False):
        if not rows:
            return
        th = "".join(f"<th>{esc(h)}</th>" for h in heads)
        tr = []
        for row in rows:
            cells = "".join(f"<td>{esc_ml(x)}</td>" for x in row)
            if checklist:
                cells += '<td><input type="checkbox" aria-label="已核对"></td>'
            tr.append(f"<tr>{cells}</tr>")
        if checklist:
            th += "<th>核对</th>"
            heads, rows, widths = heads + ["核对"], [list(row)+["☐"] for row in rows], widths + [10]
        self.html.append(f'<div class="scroll"><table class="board"><thead><tr>{th}</tr></thead><tbody>{"".join(tr)}</tbody></table></div>')
        self._d("table", heads, rows=rows, widths=widths)

    def checks(self, title, rows):
        if not rows:
            return
        self.h3(title)
        self.html.append('<p class="muted">勾选仅用于本次阅读，可打印留存。</p>')
        self.table(["核查事项","原文位置"],rows,[76,14],checklist=True)

    def cover(self, kicker, title, meta):
        """meta: [(label, value)]"""
        pills = "".join(f"<span class='pill'><b>{esc(l)}</b> {esc(v)}</span>" for l, v in meta if v)
        self.html.append(
            f"<header class='cover'><div class='kicker'>{esc(kicker.split(' · ')[-1])}</div>"
            f"<h1>{esc(title)}</h1><div class='meta'>{pills}</div>"
            "</header>")
        self._d("title", title, report=self.title)
        self._d("subtitle", "　·　".join(f"{l}：{v}" for l, v in meta if v))

    def h2(self, t):
        self._sec += 1
        number = "一二三四五六七八九十"[self._sec-1] if self._sec <= 10 else str(self._sec)
        t = number + "、" + _toc_label(t)
        sid = f"s{self._sec}"
        self.sections.append((sid, t))
        self.html.append(f"<h2 id='{sid}'>{esc(t)}</h2>")
        self._d("h2", t)

    def h3(self, t):
        self.html.append(f"<h3>{esc(t)}</h3>")
        self._d("h3", t)

    def p(self, t):
        self.html.append(f"<p>{esc_ml(t)}</p>")
        self._d("p", t)

    def bullet(self, t):
        self.html.append(f"<div class='bullet'>{esc_ml(t)}</div>")
        self._d("bullet", t)

    def callout(self, t):
        self.html.append(f"<div class='callout'>{esc_ml(t)}</div>")
        self._d("callout", t)

    def metrics(self, items):
        """items: [(label, value, cls)]"""
        cells = "".join(
            f"<div class='metric {c}'><div class='n'>{esc(v)}</div><div class='l'>{esc(l)}</div></div>"
            for l, v, c in items)
        self.html.append(f"<div class='metrics'>{cells}</div>")
        self._d("table", ["项目","数量"], rows=[(l,v) for l,v,_ in items], widths=[70,30])

    def risk_bar(self, high, review, tip, labels=("高风险","待复核","提示")):
        total = max(high + review + tip, 1)
        legend = (f"<span><i style='background:var(--high)'></i>{labels[0]} {high}</span>"
                  f"<span><i style='background:var(--review)'></i>{labels[1]} {review}</span>"
                  f"<span><i style='background:var(--tip)'></i>{labels[2]} {tip}</span>")
        if high+review+tip:
            self.html.append(f'<div class="distribution"><div class="ring" style="--a:{high*100/total:.3f}%;--b:{(high+review)*100/total:.3f}%"><b>{total}</b></div><div class="legend">{legend}</div></div>')

    def signal_card(self, risk_cls, badge, title, body, note=""):
        h = [f"<div class='issue {risk_cls}'>",
             f"<div class='ihead'><span class='tag {risk_cls}'>{esc(badge)}</span>"
             f"<h3>{esc(title)}</h3></div>"]
        if body:
            h.append(f"<p>{esc_ml(body)}</p>")
        if note:
            h.append(f"<div class='muted'>{esc_ml(note)}</div>")
        h.append("</div>")
        self.html.append("".join(h))
        self._d("issue", f"[{badge}] {title}", risk=risk_cls)
        if body:
            self._d("p", body)
        if note:
            self._d("muted", note)

    def issue_card(self, risk_cls, badge, title, meta, desc, tender, bid, suggestion):
        h = [f"<div class='issue {risk_cls}'>",
             f"<div class='ihead'><span class='tag {risk_cls}'>{esc(badge)}</span>"
             f"<h3>{esc(title)}</h3></div>"]
        if meta:
            h.append(f"<div class='fname'>{esc(meta)}</div>")
        if desc:
            h.append(f"<p>{esc_ml(desc)}</p>")
        if tender or bid:
            h.append("<div class='evi'>")
            if tender:
                h.append(f"<div class='row tender'><span class='lbl'>招标要求</span>{esc_ml(tender)}</div>")
            if bid:
                h.append(f"<div class='row bid'><span class='lbl'>标书现状</span>{esc_ml(bid)}</div>")
            h.append("</div>")
        if suggestion:
            h.append(f"<div class='sug'><b>建议 ▸</b> {esc_ml(suggestion)}</div>")
        h.append("</div>")
        self.html.append("".join(h))
        self._d("issue", f"[{badge}] {title}", risk=risk_cls)
        if meta:
            self._d("muted", meta)
        if desc:
            self._d("p", desc)
        if tender or bid:
            self._d("table", ["招标要求","标书现状"], rows=[[tender or "待核实",bid or "待核实"]], widths=[50,50])
        if suggestion:
            self._d("sug", "建议：" + suggestion)

    def facts(self, pairs):
        rows = [(l, v) for l, v in pairs if v not in (None, "")]
        if not rows:
            return
        cells = "".join(f"<dt>{esc(l)}</dt><dd>{esc_ml(v)}</dd>" for l, v in rows)
        self.html.append(f"<dl class='facts'>{cells}</dl>")
        self._d("table", ["项目","内容"], rows=rows, widths=[25,75])

    def _quote_html(self, page, source):
        if not source and page in (None, "", "?"):
            return "", ""
        pg = f"第{page}页" if page not in (None, "", "?") else "原文"
        html = f"<blockquote class='quote'><span class='pg'>{esc(pg)}</span>{esc_ml(source)}</blockquote>"
        return html, f"原文（{pg}）：{source}" if source else pg

    def req_group(self, title, items, check=False):
        n = len(items)
        self.html.append(
            f"<details open class='group'><summary class='gt'>{esc(title)}<span class='n'>{n} 项</span></summary>")
        self._d("h3", f"{title}（{n} 项）")
        for it in items:
            body = it.get("body", "") if isinstance(it, dict) else str(it)
            page = it.get("page", "") if isinstance(it, dict) else ""
            source = it.get("source", "") if isinstance(it, dict) else ""
            qh, qt = self._quote_html(page, source)
            text = esc_ml(body)
            if check:
                text = f'<label><input type="checkbox"> {text}</label>'
            self.html.append(f"<article class='entry'><p class='body'>{text}</p>{qh}</article>")
            self._d("p", ("☐ " if check else "")+body)
            if qt:
                self._d("tender", qt)
        self.html.append("</details>")

    def named_cards(self, items):
        self.html.append("<div class='named'>")
        for it in items:
            name, detail = it[0], it[1]
            page = it[2] if len(it) > 2 else ""
            source = it[3] if len(it) > 3 else ""
            self.html.append("<article class='card'>")
            if name:
                self.html.append(f"<div class='nm'>{esc(name)}</div>")
                self._d("h3", name)
            if detail:
                self.html.append(f"<p class='dt'>{esc_ml(detail)}</p>")
                self._d("p", detail)
            qh, qt = self._quote_html(page, source)
            if qh:
                self.html.append(qh)
                self._d("tender", qt)
            self.html.append("</article>")
        self.html.append("</div>")

    def eval_table(self, rows):
        show_weight = any(rec.get("weight") not in (None, "") for rec in rows)
        heads = ["组成部分", "评审项", "评分细则", "分值"]
        if show_weight:
            heads.append("权重")
        th = "".join(f"<th>{esc(h)}</th>" for h in heads)
        self.html.append(f"<div class='scroll'><table class='board'><thead><tr>{th}</tr></thead><tbody>")
        table = []
        i = 0
        while i < len(rows):
            comp = rows[i].get("component", "")
            j = i + 1
            while j < len(rows) and rows[j].get("component") == comp:
                j += 1
            span = j - i
            for k in range(i, j):
                rec = rows[k]
                item = rec.get("item") or "—"
                detail = rec.get("detail") or "—"
                score = rec.get("score")
                score = str(score).strip().removesuffix("分").rstrip() if score is not None else ""
                sc = f"{score} 分" if score else "—"
                page = rec.get("page", "")
                pg = f"<span class='pg'>第{esc(page)}页</span>" if page not in (None, "", "?") else ""
                cells = []
                if k == i:
                    cells.append(f"<td class='comp' rowspan='{span}'>{esc(comp)}</td>")
                cells.append(f"<td class='item'>{esc(item)}</td>")
                cells.append(f"<td class='detail'>{esc_ml(detail)}{pg}</td>")
                cells.append(f"<td class='sc'>{esc(sc)}</td>")
                if show_weight:
                    w = rec.get("weight")
                    cells.append(f"<td class='sc'>{esc(w) if w not in (None, '') else '—'}</td>")
                self.html.append(f"<tr>{''.join(cells)}</tr>")
                ref = f"（第{page}页）" if pg else ""
                table.append([comp, item, detail + ref, sc] + ([w if w not in ("",None) else "—"] if show_weight else []))
            i = j
        self._d("table", heads, rows=table, widths=[16,17,51,12]+([12] if show_weight else []))
        self.html.append("</tbody></table></div>")

    def prio_bullet(self, level, text):
        cls = {"高": "high", "中": "medium", "低": "low"}.get(str(level), "low")
        self.html.append(
            f"<div class='bullet'><span class='prio {cls}'>{esc(level)}</span>{esc_ml(text)}</div>")
        self._d("bullet", f"[{level}] {text}")

    def file_rows(self, rows):
        if not rows:
            return
        items = "".join(
            f"<li><span class='role'>{esc(role)}</span><span class='fn'>{esc(name)}</span>"
            f"<span class='ex'>{esc(extra)}</span></li>"
            for role, name, extra in rows)
        self.html.append(f"<ul class='files'>{items}</ul>")
        for role, name, extra in rows:
            self._d("bullet", f"{role}：{name}" + (f"（{extra}）" if extra else ""))

    def meters(self, items, *, include_word=True):
        cells = []
        for label, rate in items:
            try:
                width = max(0.0, min(100.0, float(rate) * 100.0))
                shown = f"{width:.1f}%"
            except (TypeError, ValueError):
                width, shown = 0.0, "-"
            cells.append(
                f"<div class='meter'><div class='ml'>{esc(label)}</div>"
                f"<div class='track'><i style='width:{width:.1f}%'></i></div>"
                f"<div class='mv'>{esc(shown)}</div></div>")
        self.html.append(f"<div class='meters'>{''.join(cells)}</div>")
        if not include_word:
            return
        lines = []
        for label, rate in items:
            try:
                lines.append(f"{label} {float(rate) * 100:.1f}%")
            except (TypeError, ValueError):
                lines.append(f"{label} -")
        self._d("p", "　".join(lines))

    def compare(self, meta, text_a, text_b, label_a="文件A", label_b="文件B"):
        from difflib import SequenceMatcher
        a,b=str(text_a),str(text_b)
        # Bound the cost of matching very long or repetitive extracts.
        hits = SequenceMatcher(None,a[:1600],b[:1600]).get_matching_blocks()
        def marked(text,side):
            parts=[]
            start=0
            for hit in hits:
                if hit.size>=5:
                    i=hit[side]
                    parts.extend((esc_ml(text[start:i]),"<mark>"+esc_ml(text[i:i+hit.size])+"</mark>"))
                    start=i+hit.size
            return "".join(parts)+esc_ml(text[start:])
        self.html.append(
            f"<article class='compare'><div class='cmeta'>{esc(meta)}</div><div class='cols'>"
            f"<div class='col a'><span class='lbl'>{esc(label_a)}</span><p>{marked(a,0)}</p></div>"
            f"<div class='col b'><span class='lbl'>{esc(label_b)}</span><p>{marked(b,1)}</p></div>"
            f"</div></article>")
        self._d("h3", meta)
        self._d("table", [label_a,label_b], rows=[[text_a,text_b]], widths=[50,50])

    def tip_row(self, title, desc):
        self.html.append(f"<div class='tiprow'><b>{esc(title)}</b><span>{esc_ml(desc)}</span></div>")
        self._d("bullet", f"{title}：{desc}" if desc else title)

    def check_item(self, checked, title, note="", desc=""):
        tick = "checked" if checked else ""
        mark = "☑" if checked else "☐"
        extra = "".join(
            f"<div class='note'>{esc_ml(x)}</div>" for x in (note, desc) if x)
        self.html.append(
            f"<div class='chk'><div class='box'><input aria-label='已确认' type='checkbox' {tick}></div>"
            f"<div><div class='ttl'>{esc(title)}</div>{extra}</div></div>")
        line = f"{mark} {title}"
        if note:
            line += f"（备注：{note}）"
        self._d("bullet", line)
        if desc:
            self._d("p", desc)

    def ok_line(self, text):
        self.html.append(f"<p class='okline'>{esc(text)}</p>")
        self._d("p", text)

    def render_html(self):
        nav = "".join(
            f"<a href='#{sid}'><span class='i'>{i:02d}</span><span>{esc(_toc_label(t))}</span></a>"
            for i, (sid, t) in enumerate(self.sections, 1))
        foot = (f"<div class='foot'><span>本报告由百炼标书自动生成</span>"
                f"<span class='mark'>百炼标书 · {esc(self.title)}</span></div>")
        js = ("<script>(function(){var L=[].slice.call(document.querySelectorAll('.toc nav a'));"
              "var S=L.map(function(a){return document.querySelector(a.getAttribute('href'));});"
              "function spy(){var idx=0;for(var j=0;j<S.length;j++){"
              "if(S[j]&&S[j].getBoundingClientRect().top<=130)idx=j;}"
              "L.forEach(function(a,j){a.classList.toggle('on',j===idx);});}"
              "document.addEventListener('scroll',spy,{passive:true});"
              "window.addEventListener('resize',spy);spy();})();</script>")
        return (f"<!DOCTYPE html><html lang='zh'><head><meta charset='utf-8'>"
                f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
                f"<title>{esc(self.title)}</title><style>{_HTML_CSS}</style></head>"
                f"<body><div class='shell'>"
                f"<aside class='toc'><div class='brand'>百炼标书</div>"
                f"<div class='bt'>{esc(self.title)}</div><nav>{nav}</nav>"
                f"<div class='sfoot'>离线报告　可打印</div></aside>"
                f"<main class='content'>"
                f"<div class='inner'>{''.join(self.html)}{foot}</div></main>"
                f"</div>{js}{_CONTROLS}</body></html>")

_HTML_CSS += """
body{overflow-wrap:anywhere}.inner{max-width:1060px;margin:24px auto;padding:40px 5%}
.content{padding:0 3%}.cover h1{font-size:clamp(23px,3vw,34px);line-height:1.45}
.distribution{display:flex;align-items:center;gap:24px;margin:16px 0}
.ring{flex:none;width:100px;height:100px;display:grid;place-items:center;border-radius:100%;
background:conic-gradient(var(--high) 0 var(--a),var(--review) var(--a) var(--b),var(--tip) var(--b) 100%)}
.ring b{background:white;width:78px;line-height:78px;border-radius:50%;font-size:25px;text-align:center}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(108px,1fr));gap:8px}
.scroll{overflow:auto}.scroll .board{min-width:450px;table-layout:auto}.scroll th{white-space:nowrap}
input[type=checkbox]{width:17px;height:17px;accent-color:var(--accent)}
tr:has(input:checked){background:var(--soft)}details>summary:not(.gt){cursor:pointer;color:var(--accent);padding:8px 0}
.evi{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:6px}
button,select{background:white;border:1px solid var(--border);border-radius:5px;color:var(--accent);padding:7px 12px;font:inherit;cursor:pointer}
button{background:var(--accent);border-color:var(--accent);color:white}button:hover{background:var(--hover)}
.toolbar{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:16px 0}
mark{background:#ffebaf;color:#392f10}.board .sc{white-space:normal}
@media(max-width:650px){.content{padding:0}.inner{margin:0;padding:18px}.toc{padding:15px}.toc .bt{margin:5px 0}.toc .sfoot{display:none}
.toc nav a{padding:4px;font-size:13px}.toc nav{max-height:110px;overflow:auto}.distribution{gap:12px}}
@media print{.toolbar,.toc{display:none!important}.shell,.content,.scroll{display:block;overflow:visible;padding:0}
.inner{padding:0;margin:0;max-width:100%}.board{min-width:0!important;table-layout:fixed!important}
.scroll th{white-space:normal}tr{break-inside:avoid}thead{display:table-header-group}h2,h3,summary{break-after:avoid}
@page{size:A4;margin:16mm}}
"""

_CONTROLS = """<script>
const filter=document.querySelector('#riskFilter'),list=document.querySelector('#actions');
function selectRisk(){
 if(!filter)return;
 for(let row of document.querySelectorAll('#actions tbody tr')){
  row.hidden=!!filter.value && row.cells[0].textContent!==filter.value;
 }
}
if(filter)filter.onchange=selectRisk;
const save=document.querySelector('#saveActions');
if(save)save.onclick=()=>{
 const rows=[...list.querySelectorAll('tr')].filter(r=>!r.hidden);
 const csv=rows.map(r=>[...r.cells].map(c=>{
  const b=c.querySelector('input');
  let t=b?(b.checked?'已核对':'待核对'):c.innerText;
  if(/^[=+@-]/.test(t.trimStart()))t="'"+t;
  return '"'+t.replaceAll('"','""')+'"';
 }).join(',')).join('\\r\\n');
 const a=document.createElement('a');a.download='整改清单.csv';
 a.href=URL.createObjectURL(new Blob(['\\ufeff',csv],{type:'text/csv;charset=utf-8'}));
 a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
};
let closed=[];
window.addEventListener('beforeprint',()=>{closed=[...document.querySelectorAll('details:not([open])')];closed.forEach(d=>d.open=true)});
window.addEventListener('afterprint',()=>closed.forEach(d=>d.open=false));
</script>"""
