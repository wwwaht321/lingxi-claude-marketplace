"""Self-contained, read-only preview. Never render submitted HTML or load remote images."""
from base64 import b64encode
import hashlib
from html import escape, unescape
import re

from .flowchart import flowchart

_CSS = """
*{box-sizing:border-box}
body{margin:0;color:#19253b;background:#f4f7fc;font:15px/1.6 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{max-width:980px;margin:auto;padding:clamp(10px,3vw,28px)}
header,nav{border-radius:12px;background:white;border:1px solid #d5deed}
header{padding:16px 20px;margin-bottom:14px}
.top,.meter,.filters,summary{display:flex;align-items:center;gap:10px}
.top,.meter,.filters{flex-wrap:wrap}
h1,h2{font-size:18px;line-height:1.4;margin:0}
h1:before{display:inline-block;content:"";width:4px;height:17px;vertical-align:-2px;margin-right:9px;background:#2456c6;border-radius:2px}
h2{font-size:16px;margin-right:auto}
.top small,.meter{color:#56667d;font-size:13px}
.top a{margin-left:auto;color:#2456c6;font-size:14px;text-underline-offset:4px}
.meter{margin:14px 0 5px}
.meter b{font-variant-numeric:tabular-nums;color:#2456c6}
progress{appearance:none;width:clamp(60px,22vw,250px);height:6px;accent-color:#2456c6;border:none;border-radius:10px;overflow:hidden}
progress::-webkit-progress-bar{background:#e2eafa}
progress::-webkit-progress-value{background:#2456c6;border-radius:9px}
header p{margin:10px 0 0;font-size:14px}
button,select{background:white;color:#2456c6;border:1px solid #d5deed;font:inherit;font-size:13px;padding:5px 9px;border-radius:6px;cursor:pointer}
button:hover,select:hover{background:#edf3ff}
#pause{margin-left:auto}
.filters{position:sticky;top:0;z-index:1;background:#fff;padding:12px 16px;border-radius:12px 12px 0 0;border-bottom:1px solid #e1e6ef}
output:not(:empty){display:block;padding:20px;color:#56667d;text-align:center}
.tree{padding:8px 12px 14px;--indent:21px}
details{min-width:0}
summary{position:relative;list-style:none;cursor:pointer;min-height:42px;padding:8px;border-radius:6px;scroll-margin-top:70px;font-size:14px;line-height:1.5}
summary::-webkit-details-marker{display:none}
summary:hover{background:#f4f7fc}
:focus-visible{outline:2px solid #2456c6;outline-offset:-2px}
.tree>details+details{border-top:1px solid #edf1f7}
.branch>summary{font-weight:650}
.branch-title{display:flex;align-items:center;gap:8px;text-align:left;border:0;padding:0;font:inherit;color:inherit}
.branch-title:after{content:"查看正文";white-space:nowrap;font-size:12px;font-weight:400;color:#2456c6}
.branch-title[aria-expanded=true]:after{content:"收起正文"}
.branch-title[aria-expanded=true]{color:#2456c6}
.tree>.branch>summary{font-size:15px;min-height:46px}
.children{margin-left:14px;padding-left:calc(var(--indent) - 14px);border-left:1px solid #d5deed}
.children>details>summary:before{position:absolute;content:"";right:calc(100% - 5px);width:calc(var(--indent) - 9px);border-top:1px solid #d5deed}
.branch>summary i,.chapter>summary:after{width:8px;height:8px;flex:none;border:solid #56667d;border-width:0 1.6px 1.6px 0;transform:rotate(-45deg);margin:0 3px}
.branch[open]>summary i,.chapter[open]>summary:after{transform:rotate(45deg) translate(-1px,-1px)}
.chapter>summary:after{content:""}
.chapter>summary i{width:12px;height:15px;flex:none;border:1px solid #8295b3;border-radius:2px;margin:0 1px;position:relative}
.chapter>summary i:after{content:"";position:absolute;inset:4px 2px;border-block:1px solid #8295b3}
.badge{margin-left:auto;white-space:nowrap;font-weight:400;font-size:12px;color:#56667d}
[data-state=done] .badge{color:#127051}
[data-state=attachment] .badge{color:#97500b}
[data-state=failed] .badge{color:#b93838}
[data-state=running] .badge{color:#2456c6;font-weight:600}
.chapter[open]>summary{background:#edf3ff;color:#2456c6;box-shadow:inset 3px 0 #2456c6;font-weight:600}
article{padding:10px clamp(10px,2vw,26px) 16px;line-height:1.85;border-bottom:1px solid #d5deed;color:#24324b}
article h4,article h5,article h6{font-size:16px;margin:16px 0 5px}
article p{white-space:pre-wrap;margin:.65em 0}
article img{display:block;max-width:100%;height:auto;margin:12px auto}
article td{white-space:pre-wrap}
article small{color:#56667d}
table{border-collapse:collapse;width:100%}th,td{border:1px solid #d5deed;padding:6px}th{background:#edf3ff}
.wide{overflow:auto}pre{white-space:pre-wrap;background:#f4f7fc;padding:12px}
.diagram{margin:14px 0;border:1px solid #e1e6ef;border-radius:8px;background:#fafcff}
.diagram svg{display:block;margin:auto;height:auto}
@media(max-width:540px){
 header{padding:12px}.filters{padding:10px;gap:6px}.tree{padding:5px;--indent:16px}
 summary{gap:6px;padding:8px 5px}.children{margin-left:11px;padding-left:4px}
 .children>details>summary:before{width:9px}.top{gap:6px}h1{font-size:16px}
 article{padding-inline:6px}button,select{padding:5px 6px}
}
@media print{button,select{display:none}body{background:white}main{padding:0}.filters{position:static}}
"""

_JS = """
const nav=document.querySelector('nav'),mode=document.querySelector('select'),pause=document.querySelector('#pause');
const groups=[...nav.querySelectorAll('.branch')], chapters=[...nav.querySelectorAll('.chapter')];
const titles=[...nav.querySelectorAll('.branch-title')];
function showBody(title,open){
 title.setAttribute('aria-expanded',String(open));
 document.getElementById(title.getAttribute('aria-controls')).hidden=!open;
}
function closeBodies(except){
 for(const c of chapters)if(c!==except)c.open=false;
 for(const t of titles)if(t!==except)showBody(t,false);
}
const fold=document.querySelector('#fold'), key='reader:'+nav.dataset.source+':'+location.pathname;
let last={};
try{last=JSON.parse(sessionStorage.getItem(key)||'{}');sessionStorage.removeItem(key)}catch{}
function syncFold(){
 fold.textContent=groups.some(g=>!g.hidden&&g.open)?'全部收起':'全部展开';
}
function filter(){
 for(const c of chapters)c.hidden=!!mode.value&&c.dataset.state!==mode.value;
 const matchBody=mode.value==='done';
 if(mode.value&&!matchBody)for(const t of titles)showBody(t,false);
 for(const g of groups){
  g.hidden=!!mode.value&&!g.querySelector('.chapter:not([hidden])')&&!(matchBody&&g.querySelector('.branch-title'));
  if(mode.value&&!g.hidden)g.open=true;
 }
 document.querySelector('output').textContent=nav.querySelector('.tree>details:not([hidden])')?'':'该分类暂无章节';
 syncFold();
}
mode.value=last.mode||'';
mode.onchange=filter;
filter();
for(const g of groups){
 g.open=!(last.closed||[]).includes(g.id);
 g.ontoggle=syncFold;
}
for(const t of titles){
 const group=t.closest('.branch');
 if(last.chapter===t.getAttribute('aria-controls')&&!group.hidden)showBody(t,true);
 t.onclick=event=>{
  event.preventDefault();
  const open=t.getAttribute('aria-expanded')!=='true';
  if(open){closeBodies(t);group.open=true}
  showBody(t,open);
 };
}
fold.onclick=()=>{
 const expand=!groups.some(g=>!g.hidden&&g.open);
 for(const g of groups)if(!g.hidden)g.open=expand;
 syncFold();
};
syncFold();
for(const c of chapters){
 c.open=c.id===last.chapter;
 c.querySelector('summary').onclick=()=>{
  if(c.open)return;
  closeBodies(c);
  requestAnimationFrame(()=>{
   if(c.getBoundingClientRect().top<64)c.scrollIntoView({block:'start'});
  });
 };
}
nav.addEventListener('keydown',event=>{
 const s=event.target;
 if(s.tagName!=='SUMMARY')return;
 const visible=[...nav.querySelectorAll('summary')].filter(a=>a.getClientRects().length);
 const i=visible.indexOf(s), d=s.parentElement;
 let next;
 switch(event.key){
 case 'ArrowDown':next=visible[i+1];break;
 case 'ArrowUp':next=visible[i-1];break;
 case 'Home':next=visible[0];break;
 case 'End':next=visible[visible.length-1];break;
 case 'ArrowLeft':if(d.open)d.open=false;else next=d.parentElement.closest('.branch')?.firstElementChild;break;
 case 'ArrowRight':if(!d.open)s.click();else if(d.classList.contains('branch'))next=visible[i+1];break;
 default:return;
 }
 event.preventDefault();next?.focus();
});
function remember(){
 const anchor=[...nav.querySelectorAll('summary')].find(s=>s.getBoundingClientRect().bottom>62);
 const state={mode:mode.value,y:scrollY,id:anchor?.parentElement.id,top:anchor?.getBoundingClientRect().top,
              chapter:chapters.find(c=>c.open)?.id||titles.find(t=>t.getAttribute('aria-expanded')==='true')?.getAttribute('aria-controls'),
              closed:groups.filter(g=>!g.open).map(g=>g.id)};
 try{sessionStorage.setItem(key,JSON.stringify(state))}catch{}
}
if(last.y!=null){
 const el=document.getElementById(last.id);
 scrollTo(0,el&&last.y>0?scrollY+el.getBoundingClientRect().top-last.top:last.y);
}
if(pause){
 let timer;
 function schedule(){timer=setTimeout(()=>{remember();location.reload()},15000)}
 pause.onclick=()=>{
  if(timer){clearTimeout(timer);timer=null;pause.textContent='恢复刷新'}
  else{schedule();pause.textContent='暂停刷新'}
 };
 schedule();
}
"""


def _inline(text):
    return re.sub(r"\*\*([^*\n]+)\*\*",r"<strong>\1</strong>",escape(text))


# Keep only the text of formatted Word fields. No user-supplied attributes reach the DOM.
_FIELD = re.compile(r"</?(?:span|u|strong|em|b|i|p|br|h[1-6]|colgroup|col|tbody|thead|table|tr|td|th)\b[^>]*>", re.I)
_TABLE = re.compile(r"<table\b[^>]*>(.*?)</table\s*>", re.I | re.S)


def _plain(match):
    tag = match[0].lower()
    if tag.startswith(("<br", "</p", "</h", "</tr")):
        return "\n"
    return " " if tag.startswith(("</td", "</th")) else ""


def _table_text(match):
    lines = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", match[1], re.I | re.S):
        cells = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]\s*>", row, re.I | re.S)
        if cells:
            values = [" ".join(_FIELD.sub(_plain, c).split()).replace("|", "｜") for c in cells]
            lines.append("| " + " | ".join(values) + " |")
            if len(lines) == 1:
                lines.append("|" + "---|" * len(cells))
    return "\n" + "\n".join(lines) + "\n\n" if lines else match[0]


def markdown(text):
    """Small, bounded Markdown subset. All user content passes through escape()."""
    text = str(text)
    if _FIELD.search(text):
        text = unescape(_FIELD.sub(_plain, _TABLE.sub(_table_text, text)))
    lines = text.splitlines()
    out=[]
    i=0
    while i<len(lines):
        line=lines[i].strip()
        i+=1
        if not line:
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
            start=i
            while i<len(lines) and not lines[i].strip().startswith(fence):
                i+=1
            code = "\n".join(lines[start:i])
            lang = line[3:].strip().lower()
            if lang == 'mermaid' or (not lang and re.match(r'\s*(flowchart|graph)\s+(TB|TD|BT|RL|LR)\b', code, re.I)):
                out.append(flowchart(code))
            else:
                out.append("<pre>"+escape(code)+"</pre>")
            i+=1
            continue
        if "|" in line and i<len(lines) and "|" in lines[i] and all(
                re.fullmatch(r":?-{3,}:?",v.strip()) for v in lines[i].strip().strip("|").split("|")):
            i+=1
            out.append('<div class="wide"><table><thead><tr>')
            out.extend("<th>"+_inline(x.strip())+"</th>" for x in line.strip("|").split("|"))
            out.append('</tr></thead><tbody>')
            while i<len(lines) and "|" in lines[i]:
                cells=lines[i].strip().strip("|").split("|")
                out.append('<tr>'+''.join('<td>'+_inline(x.strip())+'</td>' for x in cells)+'</tr>')
                i+=1
            out.append('</tbody></table></div>')
            continue
        heading=re.match(r"^(#{1,6})\s+(.+)",line)
        if heading:
            n=min(6,3+len(heading[1]))
            out.append(f'<h{n}>{_inline(heading[2])}</h{n}>')
            continue
        match=re.match(r"([-*+]|\d+\.)\s+(.+)",line)
        if match:
            tag="ol" if match[1][0].isdigit() else "ul"
            start=f' start="{int(match[1][:-1])}"' if tag=="ol" and len(match[1])<9 else ""
            out.append(f"<{tag}{start}><li>{_inline(match[2])}</li></{tag}>")
        else:
            out.append("<p>"+_inline(line)+"</p>")
    return ''.join(out)


def _outline(items):
    """Use explicit parent links even for out-of-order rows; older streams only supply depth."""
    rows = {int(i['id']): i for i in items}
    children = {key: [] for key in rows}
    stack, parents = [], {}
    for key, row in rows.items():
        depth = int(row.get('depth') or 1)
        while stack and stack[-1][0] >= depth:
            stack.pop()
        parent = row.get('parent_id')
        if parent is None and depth > 1 and stack:
            parent = stack[-1][1]
        parent = int(parent) if str(parent).isdecimal() else None
        parents[key] = parent if parent in rows else None
        stack.append((depth, key))
    roots = []
    for key, parent in parents.items():
        ancestor = parent
        visited = {key}
        while ancestor is not None:
            if ancestor in visited or len(visited) >= 64:
                parents[key] = parent = None
                break
            visited.add(ancestor)
            ancestor = parents[ancestor]
        (roots if parent is None else children[parent]).append(key)
    return rows, children, roots


_ATTACHMENT_NOTE = "（附件待提供，请按招标文件要求核对并附上证明材料）"


def _word_html(blocks):
    """Render exported text literally, including Markdown-like and HTML-like strings."""
    parts = []
    for kind, value in blocks:
        if kind == "paragraph":
            parts.append("<p>" + escape(value) + "</p>")
        elif kind == "table":
            parts.append('<div class="wide"><table>')
            for cells in value:
                parts.append("<tr>" + "".join("<td>" + escape(c) + "</td>" for c in cells) + "</tr>")
            parts.append("</table></div>")
        elif kind == "image":
            if value.startswith(b"\x89PNG\r\n\x1a\n"):
                mime = "png"
            elif value.startswith(b"\xff\xd8\xff"):
                mime = "jpeg"
            else:
                parts.append("<small>此图片请在 Word 中查看。</small>")
                continue
            src = b64encode(value).decode("ascii")
            parts.append(f'<img loading="lazy" alt="标书插图" src="data:image/{mime};base64,{src}">')
    return "".join(parts) or "<small>该标题下没有可显示的内容，请查看 Word。</small>"


def render(items, summary, active, payload=None, report_href=None, *, from_word=False):
    p=(payload or {}).get('progress') or {}
    running=set(p.get("running_ids") or []) if active else set()
    failed=set(p.get("failed_ids") or [])
    label=p.get("current_step_label") if active and p.get("stage")=="content" else None
    if label and not running:
        matches=[i["id"] for i in items if i["title"]==label and not i.get("written")]
        if len(matches)==1:
            running.add(matches[0])
    labels={"done":"✓ 已保存","pending":"待生成","failed":"生成失败","attachment":"附件待核对","running":"正在生成","other":"待核对"}
    if from_word:
        labels = {"done":"已写入 Word", "attachment":"附件待提供", "other":"待核对"}
    rows, children, roots = _outline(items)

    def node(key):
        row = rows[key]
        title = escape(str(row['title']))
        content = row.get('content') or ''
        kids = children[key]
        has_content = bool(row["blocks"]) if from_word else bool(content.strip())
        if from_word:
            state = "done" if has_content else "other"
            if content.strip() == _ATTACHMENT_NOTE:
                state = "attachment"
            elif "本章内容待补充" in content:
                state = "other"
        elif row.get('written', bool(content)):
            state = 'done'
        elif key in failed:
            state = 'failed'
        elif key in running:
            state = 'running'
        elif row.get('kind') == 'attachment':
            state = 'attachment'
        elif row.get('kind') == 'body':
            state = 'pending'
        else:
            state = 'other'
        if not kids or has_content:
            if from_word:
                text = _word_html(row["blocks"])
            elif row.get("kind") == "heading":
                text = '<p>' + escape(content) + '</p>'
            elif state == "attachment" and not has_content:
                text = f'<p>{_ATTACHMENT_NOTE}</p>'
            else:
                text = markdown(content) if content else f'<small>{labels[state]}，暂无可预览的正文。</small>'
        if not kids:
            return (f'<details class="chapter" id="c{key}" data-state="{state}">'
                    f'<summary><i aria-hidden="true"></i><span>{title}</span>'
                    f'<span class="badge">{labels[state]}</span></summary><article>{text}</article></details>')
        label = f'<span>{title}</span>'
        body = ''
        if has_content:
            label = (f'<button class="branch-title" type="button" aria-expanded="false" '
                     f'aria-controls="body{key}">{title}</button>')
            body = f'<article id="body{key}" hidden>{text}</article>'
        return (f'<details class="branch" id="g{key}" open><summary><i aria-hidden="true"></i>'
                f'{label}<span class="badge">{len(kids)} 项</span></summary>{body}'
                f'<div class="children">' + ''.join(node(c) for c in kids) + '</div></details>')

    toc = ''.join(node(k) for k in roots)
    pct=p.get("percent")
    bar=''
    if isinstance(pct,(int,float)) and 0<=pct<=100:
        bar=f'<progress aria-label="任务进度" value="{pct}" max="100"></progress><b>{pct:g}%</b>'
    stage=escape(str(p.get("stage_label") or "")) if active else "本次任务已结束"
    elapsed=p.get('elapsed_seconds')
    if isinstance(elapsed,int) and elapsed>=0:
        stage+=f"　已用 {elapsed//60}分{elapsed%60}秒"
    button='<button id="pause">暂停刷新</button>' if active else ''
    report = ''
    if report_href and re.fullmatch(r'(?!/)[\w%./~-]+\.html', report_href, re.I):
        report = f'<a href="{escape(report_href)}" target="_blank" rel="noopener">查看解读报告 ↗</a>'
    hidden = '' if any(children.values()) else ' hidden'
    digest=b64encode(hashlib.sha256(_JS.encode()).digest()).decode()
    options=''.join(f'<option value="{k}">{v}</option>' for k,v in labels.items() if v)
    title = "标书目录与正文" if from_word else "制作预览"
    note = "已按 Word 校准" if from_word else "非最终文件"
    meter = '' if from_word else f'<div class="meter">{bar}<span>{stage}</span>{button}</div>'
    images = "img-src data:; " if from_word else ""
    return f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; {images}style-src 'unsafe-inline'; script-src 'sha256-{digest}'">
<title>百炼标书 · {title}</title><style>{_CSS}</style>
<noscript><style>.branch>article[hidden]{{display:block}}.branch-title:after{{display:none}}</style></noscript>
<main><header><div class="top"><h1>百炼标书 · {title}</h1><small>{note}</small>{report}</div>
{meter}<p>{escape(summary)}</p></header>
<nav aria-label="标书目录" data-source="{'word' if from_word else 'api'}"><div class="filters"><h2>标书目录</h2>
<select aria-label="筛选章节"><option value="">全部章节</option>{options}</select>
<button id="fold"{hidden}>全部收起</button></div>
<output></output><div class="tree">{toc}</div></nav></main>
<script type="text/javascript">{_JS}</script></html>"""
