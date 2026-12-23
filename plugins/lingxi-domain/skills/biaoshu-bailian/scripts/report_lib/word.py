"""Dependency-free OOXML for the offline Skill (not the platform bid exporter)."""
import io
import sys
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .common import _DOCX_RISK_COLOR

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WIDTH = 9638
EAST_ASIA_FONT = "Songti SC" if sys.platform == "darwin" else "宋体"
FONTS = f'<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="{EAST_ASIA_FONT}"/>'


def _run(text, size=24, color="24324B", bold=False):
    text = re.sub(r"[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(text))
    parts = '<w:br/>'.join(f'<w:t xml:space="preserve">{escape(line)}</w:t>' for line in text.split("\n"))
    weight = '<w:b/>' if bold else ''
    return f'<w:r><w:rPr>{FONTS}{weight}<w:color w:val="{color}"/><w:sz w:val="{size}"/><w:lang w:eastAsia="zh-CN"/></w:rPr>{parts}</w:r>'


def _field(code, value):
    return (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>' + value + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _p(content, style="Normal", before=0, after=100, keep=False, align="left", page=False):
    flags = ('<w:keepNext/><w:keepLines/>' if keep else '') + ('<w:pageBreakBefore/>' if page else '')
    return (f'<w:p><w:pPr><w:pStyle w:val="{style}"/>{flags}<w:widowControl/>'
            f'<w:spacing w:before="{before}" w:after="{after}" w:line="288" w:lineRule="auto"/>'
            f'<w:jc w:val="{align}"/></w:pPr>{content}</w:p>')


def _table(headers, rows, weights):
    widths = [int(WIDTH*w/sum(weights)) for w in weights]
    widths[-1] += WIDTH-sum(widths)
    border = ''.join(f'<w:{k} w:val="single" w:sz="4" w:color="D5DEED"/>' for k in
                     ("top","left","bottom","right","insideH","insideV"))
    margins = ''.join(f'<w:{k} w:w="90" w:type="dxa"/>' for k in ("top","left","bottom","right"))
    grid = ''.join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    xml = [f'<w:tbl><w:tblPr><w:tblW w:w="{WIDTH}" w:type="dxa"/><w:tblBorders>{border}</w:tblBorders>'
           f'<w:tblLayout w:type="fixed"/><w:tblCellMar>{margins}</w:tblCellMar></w:tblPr><w:tblGrid>{grid}</w:tblGrid>']
    for n, cells in enumerate([headers, *rows]):
        # Permit long evidence rows to flow across pages.
        props = '<w:cantSplit/>' if max(len(str(x)) for x in cells) < 180 else ''
        if not n:
            props += '<w:tblHeader/>'
        xml.append('<w:tr><w:trPr>'+props+'</w:trPr>')
        shade = "2456C6" if not n else ("F4F7FC" if n%2==0 else "FFFFFF")
        for head, width, text in zip(headers, widths, cells):
            align = 'right' if head in ("分值","权重","占比","数量","综合重复率") else "left"
            value = _run(text, 21, '24324B' if n else 'FFFFFF', not n)
            xml.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:shd w:fill="{shade}"/></w:tcPr>'
                       + _p(value, after=0, align=align, keep=not n) + '</w:tc>')
        xml.append('</w:tr>')
    return ''.join(xml) + '</w:tbl>'


def _styles():
    styles = []
    for key, name, size, level in [('Normal','Normal',24,None),('Title','Title',38,None),
                                   ('Heading1','heading 1',31,0),('Heading2','heading 2',26,1),
                                   ('Heading3','heading 3',24,2)]:
        base = '<w:basedOn w:val="Normal"/>' if key != 'Normal' else ''
        flags = ' w:default="1"' if not base else ''
        props = f'<w:pPr><w:keepNext/><w:outlineLvl w:val="{level}"/></w:pPr>' if level is not None else ''
        styles.append(f'<w:style w:type="paragraph"{flags} w:styleId="{key}"><w:name w:val="{name}"/>{base}'
                      f'<w:qFormat/>{props}<w:rPr>{FONTS}<w:sz w:val="{size}"/><w:lang w:eastAsia="zh-CN"/></w:rPr></w:style>')
    return f'<w:styles xmlns:w="{W}">' + ''.join(styles) + '</w:styles>'


def _body(blocks):
    title = next((text for kind,text,_ in blocks if kind=='title'), '')
    report = next((opt['report'] for k,_,opt in blocks if k=='title' and 'report' in opt), '百炼标书')
    parts = [_p(_run(report,26,"2456C6",True), before=800, after=240),
             _p(_run(title,38,"19253B",True),'Title',after=320)]
    heads = [v for k,v,_ in blocks if k=='h2']
    for k,v,_ in blocks:
        if k=='subtitle':
            parts.append(_p(_run(v,21,"667085")))
    if heads:
        # Cached links keep the contents usable in viewers without field updates.
        links = [_p(f'<w:hyperlink w:anchor="sec{n}">{_run(h,23,"2456C6")}</w:hyperlink>') for n,h in enumerate(heads)]
        cached = ''.join(links).removeprefix('<w:p>').removesuffix('</w:p>')
        first, cached = cached.split('</w:pPr>',1)
        parts += [_p(_run("目录",28,bold=True),before=600,after=200,keep=True),
                  '<w:p>'+first+'</w:pPr>'+_field(r'TOC \o "1-1" \h \z',cached)+'</w:p>']
    section=0
    colors = {'muted':'667085','tender':'46556D','bid':'854409','sug':'224FBA','callout':'224FBA'}
    for k,v,o in blocks:
        if k in ('title','subtitle'):
            continue
        if k=='table':
            parts.append(_table(v,o['rows'],o['widths']))
        elif k=='h2':
            value = (f'<w:bookmarkStart w:id="{section}" w:name="sec{section}"/>'+_run(v,31,'2456C6',True)
                     + f'<w:bookmarkEnd w:id="{section}"/>')
            parts.append(_p(value,'Heading1',260,140,True,page=section==0))
            section+=1
        elif k in ('h3','issue'):
            ink = _DOCX_RISK_COLOR.get(o.get('risk'),'24324B')
            parts.append(_p(_run(v,25,ink,True),'Heading2' if k=='h3' else 'Heading3',180,90,True))
        else:
            value = ('•  ' if k=='bullet' else '')+str(v)
            parts.append(_p(_run(value,21 if k in ('muted','tender','bid') else 23,
                                 colors.get(k,'24324B'),k=='callout'),before=50))
    return ''.join(parts),report,title


def build_docx(blocks):
    body, report, title = _body(blocks)
    short = title[:27] + ('…' if len(title)>27 else '')
    header = _p(_run(report+'    '+short,18,'46556D'))
    footer = _p(_run('百炼标书      ',19)+_field('PAGE',_run('1',19)),align="center")
    section = ('<w:sectPr><w:headerReference w:type="default" r:id="header"/>'
               '<w:footerReference w:type="default" r:id="footer"/>'
               '<w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1350" w:right="1134" '
               'w:bottom="1250" w:left="1134" w:header="650" w:footer="600" w:gutter="0"/><w:titlePg/></w:sectPr>')
    files = {'styles':('styles', _styles()),'header':('header1',f'<w:hdr xmlns:w="{W}">{header}</w:hdr>'),
             'footer':('footer1',f'<w:ftr xmlns:w="{W}">{footer}</w:ftr>'),
             'settings':('settings',f'<w:settings xmlns:w="{W}"><w:updateFields w:val="true"/></w:settings>')}
    def rels(entries):
        return ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+
                ''.join(f'<Relationship Id="{key}" Type="{R}/{key}" Target="{path}.xml"/>' for key,path in entries)
                +'</Relationships>')
    mime = 'application/vnd.openxmlformats-officedocument.wordprocessingml.'
    types = {'document':'document.main', **{name:k for k,(name,_) in files.items()}}
    buf = io.BytesIO()
    with ZipFile(buf,'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'+
            ''.join(f'<Override PartName="/word/{k}.xml" ContentType="{mime}{v}+xml"/>' for k,v in types.items())+'</Types>')
        z.writestr('_rels/.rels',rels([('officeDocument','word/document')]))
        z.writestr('word/_rels/document.xml.rels',rels([(k,name) for k,(name,_) in files.items()]))
        for name,xml in files.values():
            z.writestr(f'word/{name}.xml',xml)
        z.writestr('word/document.xml',f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>{body}{section}</w:body></w:document>')
    return buf.getvalue()
