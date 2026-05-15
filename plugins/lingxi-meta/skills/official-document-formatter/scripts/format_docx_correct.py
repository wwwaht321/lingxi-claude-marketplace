#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
官方文档格式化脚本 - 修正版
严格遵循用户提供的正确格式样例
"""

import sys
import re
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_PARAGRAPH_ALIGNMENT
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

def format_official_document(input_path, output_path, doc_type='general'):
    """
    格式化官方文档
    :param input_path: 输入docx路径
    :param output_path: 输出docx路径
    :param doc_type: 文档类型：general/请示/方案/附件
    """
    doc = Document(input_path)
    
    # ========== 1. 设置页面边距 ==========
    sections = doc.sections
    for section in sections:
        section.top_margin = Cm(3.7)
        section.bottom_margin = Cm(3.5)
        section.left_margin = Cm(2.8)
        section.right_margin = Cm(2.6)
    
    # ========== 2. 格式化段落 ==========
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        
        # 重置样式
        para.style = doc.styles['Normal']
        para.paragraph_format.space_before = Pt(0)
        para.paragraph_format.space_after = Pt(0)
        para.paragraph_format.line_spacing = Pt(28)  # 固定值28磅
        
        # 所有文字默认黑色
        for run in para.runs:
            run.font.color.rgb = RGBColor(0, 0, 0)
            run.font.highlight_color = None
        
        # ---------- 2.1 检测附件标识（附件开头的"附件1"） ----------
        if doc_type == '附件' and re.match(r'^附件\d+$', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0)
            for run in para.runs:
                run.font.name = '黑体'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
                run.font.size = Pt(16)
                run.bold = True
            continue
        
        # ---------- 2.2 检测大标题 ----------
        is_title = any(keyword in text for keyword in ['请示', '报告', '通知', '方案', '总结', '规定', '办法', '意见', '函', '纪要', '明细表']) and len(text) < 80
        if is_title and not re.match(r'^[一二三四五六七八九十]+、', text) and not re.match(r'^（[一二三四五六七八九十]+）', text) and not re.match(r'^\d+\.\s*', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.CENTER
            para.paragraph_format.first_line_indent = Cm(0)
            for run in para.runs:
                run.font.name = '方正小标宋简体'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '方正小标宋简体')
                run.font.size = Pt(22)
                run.bold = False
            continue
        
        # ---------- 2.3 检测称谓 ----------
        if text.endswith('：') and any(keyword in text for keyword in ['领导', '公司', '局', '委', '办', '同志']):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0)
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # ---------- 2.4 检测一级标题（一、XXX）----------
        # 特征：以中文数字加顿号开头，**加粗**
        if re.match(r'^[一二三四五六七八九十]+、', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)  # 缩进2字符
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = True  # 一级标题加粗
            continue
        
        # ---------- 2.5 检测二级标题（（一）XXX）----------
        # 特征：以（中文数字）开头，**不加粗**
        if re.match(r'^（[一二三四五六七八九十]+）', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)  # 缩进2字符
            for run in para.runs:
                run.font.name = '楷体_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '楷体_GB2312')
                run.font.size = Pt(16)
                run.bold = False  # 二级标题不加粗
            continue
        
        # ---------- 2.6 检测三级标题（1.XXX - 顶格不缩进！）----------
        # 特征：以数字加点开头（**无空格**），**顶格不缩进**，**不加粗**
        if re.match(r'^\d+\.\s*\S', text) and not text.startswith('附件：'):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0)  # **顶格不缩进！**
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False  # 三级标题不加粗
            continue
        
        # ---------- 2.7 检测四级标题（（1）XXX）----------
        if re.match(r'^（\d+）', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)  # 缩进2字符
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # ---------- 2.8 检测五级标题（① XXX）----------
        if re.match(r'^[①②③④⑤⑥⑦⑧⑨⑩]', text):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0.74)  # 缩进2字符
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # ---------- 2.9 检测附件说明 ----------
        if text.startswith('附件：') or text.startswith('附：'):
            para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
            para.paragraph_format.first_line_indent = Cm(0)  # **顶格不缩进！**
            for run in para.runs:
                run.font.name = '仿宋_GB2312'
                run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                run.font.size = Pt(16)
                run.bold = False
            continue
        
        # ---------- 2.10 检测落款和日期（仅请示有）----------
        if doc_type == '请示':
            is_signature = (len(text) < 30 and 
                          any(suffix in text for suffix in ['部', '司', '局', '委', '办', '公司', '集团', '所', '院', '中心', '组', '室']))
            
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
        
        # ---------- 2.11 其他正文 ----------
        # 正文：仿宋_GB2312三号，缩进2字符
        para.alignment = WD_PARAGRAPH_ALIGNMENT.LEFT
        para.paragraph_format.first_line_indent = Cm(0.74)  # 缩进2字符
        for run in para.runs:
            run.font.name = '仿宋_GB2312'
            run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
            run.font.size = Pt(16)
            run.bold = False
            
            # 数字和英文统一为Times New Roman
            if re.match(r'^[0-9a-zA-Z\.\-\:\/\,\%]+$', run.text):
                run.font.name = 'Times New Roman'
                run._element.rPr.rFonts.set(qn('w:ascii'), 'Times New Roman')
                run._element.rPr.rFonts.set(qn('w:eastAsia'), 'Times New Roman')
    
    # ========== 3. 格式化表格 ==========
    for table in doc.tables:
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.autofit = True
        
        for row in table.rows:
            for cell in row.cells:
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                tcPr = cell._tc.get_or_add_tcPr()
                tcBorders = OxmlElement('w:tcBorders')
                for border_name in ['top', 'left', 'bottom', 'right', 'insideH', 'insideV']:
                    border = OxmlElement(f'w:{border_name}')
                    border.set(qn('w:val'), 'single')
                    border.set(qn('w:sz'), '4')
                    border.set(qn('w:color'), '000000')
                    tcBorders.append(border)
                tcPr.append(tcBorders)
                
                for para in cell.paragraphs:
                    para.alignment = WD_PARAGRAPH_ALIGNMENT.CENTER
                    para.paragraph_format.first_line_indent = Cm(0)
                    para.paragraph_format.line_spacing = Pt(28)
                    for run in para.runs:
                        run.font.name = '仿宋_GB2312'
                        run._element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋_GB2312')
                        run.font.size = Pt(16)
    
    doc.save(output_path)
    print(f"✅ 文档格式化完成：{output_path}")
    print("✅ 格式规范（基于正确样例）：")
    print("   • 一级标题：仿宋_GB2312三号，加粗，缩进2字符")
    print("   • 二级标题：楷体_GB2312三号，不加粗，缩进2字符")
    print("   • 三级标题：仿宋_GB2312三号，不加粗，顶格不缩进")
    print("   • 四级标题：仿宋_GB2312三号，不加粗，缩进2字符")
    print("   • 五级标题：仿宋_GB2312三号，不加粗，缩进2字符")
    print("   • 正文：仿宋_GB2312三号，缩进2字符")
    print("   • 附件列表：顶格不缩进")
    print("   • 数字/英文：Times New Roman三号")
    print("   • 所有文字：默认黑色")

if __name__ == "__main__":
    if len(sys.argv) < 4:
        print("用法：python format_docx.py 输入文件.docx 输出文件.docx 文档类型")
        print("文档类型：请示/方案/附件/general")
        sys.exit(1)
    
    input_path = sys.argv[1]
    output_path = sys.argv[2]
    doc_type = sys.argv[3]
    
    try:
        format_official_document(input_path, output_path, doc_type)
    except Exception as e:
        print(f"❌ 格式化失败: {str(e)}")
        sys.exit(1)
