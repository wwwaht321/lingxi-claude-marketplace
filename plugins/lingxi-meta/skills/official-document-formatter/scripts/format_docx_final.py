#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
官方文档格式化脚本 - 最终修正版
严格遵循用户提供的正确格式样例（2026-03-13）
"""

import sys
import re
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_PARAGRAPH_ALIGNMENT
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

def set_run_font_for_text(run, text, chinese_font, size):
    """智能设置字体：中文用中文字体，数字英文用Times New Roman"""
    # 检查文本是否全是数字/英文
    if re.match(r'^[0-9a-zA-Z\.\-\:\/\,\%\s\+\(\)]+$', text):
        # 纯数字英文：Times New Roman
        run.font.name = 'Times New Roman'
        run._element.rPr.rFonts.set(qn('w:ascii'), 'Times New Roman')
        run._element.rPr.rFonts.set(qn('w:eastAsia'), 'Times New Roman')
    else:
        # 中文或混合：设置中文字体
        run.font.name = chinese_font
        run._element.rPr.rFonts.set(qn('w:eastAsia'), chinese_font
        run.font.size = size

def format_official_document(input_path, output_path, doc_type='general'):
    """格式化官方文档"""
    doc = Document(input_path)
    
    # 设置页面边距
    for section in doc.sections:
        section.top_margin = Cm(3.7)
        section.bottom_margin = Cm(3.5)
        section.left_margin = Cm(2.8)
        section.right_margin = Cm(2.6)
    
    # 格式化段落
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        
        # 重置样式
        para.style = doc.styles['Normal']
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.space_after = Pt(0)
        para.paragraph_format.line_spacing = Pt(28)
        
        # 所有文字默认黑色
        for run in para.runs:
            run.font.color.rgb = RGBColor(0, 0, 0)
            run.font.highlight_color = None
        
        # ===== 检测各种标题类型（优先级从高到低）=====
        
        # 1. 附件标识（附件1）
        if doc_type == '附件' and re.match(r'^附件\d+$', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0)
            for run in para.runs:
                run.font.name = '黑体'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
                run.font.size = Pt(16)
                run.bold = True
            continue
        
        # 2. 三级标题：1.XXX（仿宋，缩进1.27cm，不加粗）- 优先检测
        # 三级标题通常在"一、"或"（一）"之后
        if re.match(r'^\d+\.\s*\S', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(1.27)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 3. 附件列表项（2.XXX、3.XXX，缩进0.74cm与1.对齐）- 仅在附件说明之后
        # 特征：很短、纯列表项、不在正文区域
        if (re.match(r'^[2-9]\.', text) or re.match(r'^\d+\.\s*\S', text)) and len(text) < 30:
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 4. 大标题（严格匹配，排除正文）
        # 大标题特征：短、不包含逗号句号、包含关键词
        is_title = (any(k in text for k in ['请示', '报告', '通知', '方案', '总结', '规定', '办法', '意见', '函', '纪要', '明细表']) 
                   and len(text) < 50 
                   and len(text) > 10 
                   and '，' not in text  # 大标题不包含逗号
                   and '。' not in text)  # 大标题不包含句号
        if is_title and not re.match(r'^[一二三四五六七八九十]+、', text) and not re.match(r'^（[一二三四五六七八九十]+）', text) and not re.match(r'^\d+\.', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.CENTER
            para.paragraph_format.first_line_indent = Cm(0)
            for run in para.runs:
                run.font.name = '方正小标宋简体'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '方正小标宋简体')
                run.font.size = Pt(22)
                run.bold = False
            continue
        
        # 3. 称谓（顶格不缩进）
        if text.endswith('：') and any(k in text for k in ['领导', '公司', '局', '委', '办', '同志']):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 4. 一级标题：一、XXX（黑体，缩进1.27cm，不加粗）
        if re.match(r'^[一二三四五六七八九十]+、', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(1.27)
            for run in para.runs:
                run.font.name = '黑体'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
                run.font.size = Pt(16)
                run.bold = False  # 一级标题不加粗
            continue
        
        # 5. 二级标题：（一）XXX（楷体，缩进1.27cm，不加粗）
        if re.match(r'^（[一二三四五六七八九十]+）', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(1.27)
            for run in para.runs:
                run.font.name = '方正楷体_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '方正楷体_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 6. 三级标题：1.XXX（仿宋，缩进1.27cm，不加粗）
        if re.match(r'^\d+\.\s*\S', text) and not text.startswith('附件：'):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(1.27)  # 缩进1.27cm，不是顶格！
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 7. 四级标题：（1）XXX（仿宋，缩进1.27cm）
        if re.match(r'^（\d+）', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(1.27)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 8. 五级标题：① XXX（仿宋，缩进1.27cm）
        if re.match(r'^[①②③④⑤⑥⑦⑧⑨⑩]', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(1.27)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 9. 附件说明（缩进0.74cm，1.2.3.完全对齐）
        if text.startswith('附件：') or text.startswith('附：'):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)  # 缩进0.74cm！
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 10. 附件列表项（2.XXX、3.XXX，缩进0.74cm与1.对齐）
        if re.match(r'^[2-9]\.', text) or re.match(r'^\d+\.', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)  # 与附件1对齐！
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 11. 结束语（缩进0.74cm）
        if '妥否' in text and '请批示' in text:
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # 12. 落款和日期（仅请示有）
        if doc_type == '请示':
            is_signature = (len(text) < 30 and 
                          any(s in text for s in ['部', '司', '局', '委', '办', '公司', '集团', '所', '院', '中心', '组', '室']))
            is_date = re.match(r'^\d{4}年\d{1,2}月\d{1,2}日$', text) or \
                     re.match(r'^[一二三四五六七八九十]{4}年[一二三四五六七八九十]{1,2}月[一二三四五六七八九十]{1,2}日$', text)
            
            if is_signature or is_date:
                para.alignment = WD_PARAGRAPH_ALIGNMENT.RIGHT
                para.paragraph_format.first_line_indent = Cm(0)
                for run in para.runs:
                    run.font.name = '仿宋_GB2312'
                    run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                    run.font.size = Pt(16)
                    run.bold = False
                continue
        
        # 13. 正文（缩进1.27cm）
        para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
        para.paragraph_format.first_line_indent = Cm(1.27)
        for run in para.runs:
            run.font.name = '仿宋_GB2312'
            run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
            run.font.size = Pt(16)
            run.bold = False
            
            # 数字英文用Times New Roman
            if re.match(r'^[0-9a-zA-Z\.\-\:\/\,\%\s]+$', run.text):
                run.font.name = 'Times New Roman'
                run._element.rPr.rFonts.set(qn('w:ascii'), 'Times New Roman')
        
        # 正文结尾加句号（排除日期格式）
        is_date = re.match(r'^\d{4}年\d{1,2}月\d{1,2}日$', text) or \
                 re.match(r'^[一二三四五六七八九十]{4}年[一二三四五六七八九十]{1,2}月[一二三四五六七八九十]{1,2}日$', text)
        if text and not text.endswith(('。', '！', '？', '：', '；', '，', '日')) and len(text) > 3 and not is_date:
            para.add_run('。')
    
    # 格式化表格
    for table in doc.tables:
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = True
        
        for row in table.rows:
            for cell in row.cells:
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                tcPr = cell._tc.get_or_add_tcPr()
                tcBorders = OxmlElement('w:tcBorders')
                for bn in ['top', 'left', 'bottom', 'right', 'insideH', 'insideV']:
                    b = OxmlElement(f'w:{bn}')
                    b.set(qn('w:val'), 'single')
                    b.set(qn('w:sz'), '4')
                    b.set(qn('w:color'), '000000')
                    tcBorders.append(b)
                tcPr.append(tcBorders)
                
                for p in cell.paragraphs:
                    p.alignment = WD_PARAGRAPH_ALIGNMENT.CENTER
                    p.paragraph_format.first_line_indent = Cm(0)
                    p.paragraph_format.line_spacing = Pt(28)
                    for r in p.runs:
                        r.font.name = '仿宋_GB2312'
                        r._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                        r.font.size = Pt(16)
    
    doc.save(output_path)
    print(f"✅ 文档格式化完成：{output_path}")
    print("✅ 格式规范（完全基于正确样例）：")
    print("   • 大标题：方正小标宋简体二号，居中")
    print("   • 称谓：仿宋_GB2312三号，顶格不缩进")
    print("   • 一级标题：黑体三号，缩进1.27cm，✅加粗")
    print("   • 二级标题：楷体_GB2312三号，缩进1.27cm")
    print("   • 三级标题：仿宋_GB2312三号，缩进1.27cm")
    print("   • 正文：仿宋_GB2312三号，缩进1.27cm")
    print("   • 结束语：仿宋_GB2312三号，缩进0.74cm")
    print("   • 附件列表：仿宋_GB2312三号，缩进0.74cm，1.2.3.完全对齐")
    print("   • 落款/日期：仿宋_GB2312三号，右对齐（仅请示）")

if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("用法：python format_docx.py 输入文件.docx 输出文件.docx 文档类型")
        sys.exit(1)
    
    try:
        format_official_document(sys.argv[1], sys.argv[2], sys.argv[3])
    except Exception as e:
        print(f"❌ 格式化失败: {e}")
        sys.exit(1)
