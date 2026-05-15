#!/usr/bin/env python3
"""
招投标文件审核报告生成器

用法:
    python audit_report.py --output 报告路径 [--title 标题]

示例:
    python audit_report.py --output ./audit_report.docx
    python audit_report.py --output ./audit_report.docx --title "XX项目投标审核报告"

注意: 本脚本为模板，agent 应根据实际审核结果填充数据后执行。
      直接运行会生成一个带占位内容的示例报告。
"""

import argparse
import os
import sys
from datetime import datetime

def generate_report(output_path: str, title: str = "招投标文件审核报告"):
    """生成 Word 格式的审核报告。"""
    try:
        from docx import Document
        from docx.shared import Pt, Inches, Cm, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.oxml.ns import qn
    except ImportError:
        print("正在安装 python-docx...")
        os.system(f"{sys.executable} -m pip install python-docx -q")
        from docx import Document
        from docx.shared import Pt, Inches, Cm, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.oxml.ns import qn

    doc = Document()

    # --- 页面设置 ---
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2.5)
    section.top_margin = Cm(2.5)
    section.bottom_margin = Cm(2.5)

    # --- 样式设置 ---
    style = doc.styles['Normal']
    font = style.font
    font.name = '仿宋'
    font.size = Pt(12)
    style.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')

    def add_heading_custom(text, level=1):
        heading = doc.add_heading(text, level=level)
        for run in heading.runs:
            run.font.color.rgb = RGBColor(0, 0, 0)
            run.font.name = '黑体'
            run.element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
        return heading

    def add_table_from_data(headers, rows, col_widths=None):
        table = doc.add_table(rows=1 + len(rows), cols=len(headers))
        table.style = 'Table Grid'
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        # Header row
        for i, header in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.text = header
            for paragraph in cell.paragraphs:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for run in paragraph.runs:
                    run.bold = True
                    run.font.size = Pt(10)
                    run.font.name = '仿宋'
                    run.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')
        # Data rows
        for r_idx, row_data in enumerate(rows):
            for c_idx, cell_data in enumerate(row_data):
                cell = table.rows[r_idx + 1].cells[c_idx]
                cell.text = str(cell_data)
                for paragraph in cell.paragraphs:
                    for run in paragraph.runs:
                        run.font.size = Pt(10)
                        run.font.name = '仿宋'
                        run.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')
        if col_widths:
            for i, width in enumerate(col_widths):
                for row in table.rows:
                    row.cells[i].width = Cm(width)
        return table

    # ========== 封面 ==========
    for _ in range(6):
        doc.add_paragraph()
    title_para = doc.add_paragraph()
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title_para.add_run(title)
    run.bold = True
    run.font.size = Pt(26)
    run.font.name = '黑体'
    run.element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
    run.font.color.rgb = RGBColor(0x1a, 0x3c, 0x6e)

    doc.add_paragraph()
    date_para = doc.add_paragraph()
    date_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = date_para.add_run(f"审核日期：{datetime.now().strftime('%Y年%m月%d日')}")
    run.font.size = Pt(14)
    run.font.name = '仿宋'
    run.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')

    doc.add_page_break()

    # ========== 一、审核概要 ==========
    add_heading_custom("一、审核概要", level=1)

    doc.add_paragraph("以下为项目基本信息和审核范围，请根据实际情况替换。")

    add_table_from_data(
        ["项目", "内容"],
        [
            ["项目名称", "[请填写项目名称]"],
            ["项目编号", "[请填写项目编号]"],
            ["采购人", "[请填写采购人名称]"],
            ["采购方式", "[公开招标/竞争性磋商/竞争性谈判/询价]"],
            ["预算金额", "[请填写预算金额]"],
            ["审核范围", "[招标文件解读/投标文件审核/废标检查/评分分析]"],
            ["审核日期", datetime.now().strftime("%Y-%m-%d")],
            ["总体评估", "[通过/有条件通过/不通过]"],
        ],
        col_widths=[4, 10]
    )

    doc.add_paragraph()

    # ========== 二、招标文件关键信息摘要 ==========
    add_heading_custom("二、招标文件关键信息摘要", level=1)

    doc.add_paragraph("以下为从招标文件中提取的关键信息。")

    add_table_from_data(
        ["信息类别", "内容摘要"],
        [
            ["投标截止时间", "[请填写]"],
            ["开标时间", "[请填写]"],
            ["投标人资格要求", "[请填写主要资格要求]"],
            ["关键技术指标", "[请填写核心参数要求]"],
            ["评分权重（价格/技术/商务）", "[请填写，如 30/50/20]"],
            ["废标条款摘要", "[请填写关键废标条款]"],
        ],
        col_widths=[5, 9]
    )

    doc.add_paragraph()

    # ========== 三、招标文件合规性审核 ==========
    add_heading_custom("三、招标文件合规性审核结果", level=1)

    doc.add_paragraph("以下为招标文件本身的合规性检查结果。")

    add_table_from_data(
        ["检查项", "审核结果", "风险等级", "说明"],
        [
            ["采购方式选择", "[合规/不合规]", "[重大/一般/无]", "[说明]"],
            ["资格条件合理性", "[合规/不合规]", "[重大/一般/无]", "[说明]"],
            ["技术参数指向性", "[合规/不合规]", "[重大/一般/无]", "[说明]"],
            ["评分标准公正性", "[合规/不合规]", "[重大/一般/无]", "[说明]"],
            ["时间节点合规性", "[合规/不合规]", "[重大/一般/无]", "[说明]"],
            ["保证金/履约金", "[合规/不合规]", "[重大/一般/无]", "[说明]"],
        ],
        col_widths=[3.5, 2.5, 2.5, 5.5]
    )

    doc.add_paragraph()

    # ========== 四、投标文件响应性审查 ==========
    add_heading_custom("四、投标文件响应性审查表", level=1)

    doc.add_paragraph("以下逐条对比招标要求与投标响应情况。")

    add_table_from_data(
        ["序号", "招标要求", "投标响应", "响应程度", "备注"],
        [
            ["1", "[要求1]", "[响应内容]", "[完全响应/正偏离/负偏离/未响应]", "[备注]"],
            ["2", "[要求2]", "[响应内容]", "[完全响应/正偏离/负偏离/未响应]", "[备注]"],
            ["3", "[要求3]", "[响应内容]", "[完全响应/正偏离/负偏离/未响应]", "[备注]"],
        ],
        col_widths=[1, 4, 4, 3, 2]
    )

    doc.add_paragraph()

    # ========== 五、废标风险清单 ==========
    add_heading_custom("五、废标风险清单", level=1)

    doc.add_paragraph("以下为可能导致废标的风险项，按优先级排序。")

    add_table_from_data(
        ["优先级", "风险项", "对应条款", "现状", "修复建议"],
        [
            ["P0", "[致命风险描述]", "[招标文件第X条]", "[实际情况]", "[修复方案]"],
            ["P1", "[严重风险描述]", "[招标文件第X条]", "[实际情况]", "[修复方案]"],
            ["P2", "[一般风险描述]", "[招标文件第X条]", "[实际情况]", "[修复方案]"],
        ],
        col_widths=[1.5, 3.5, 2.5, 3, 3.5]
    )

    doc.add_paragraph()

    # ========== 六、评分预估分析 ==========
    add_heading_custom("六、评分预估分析", level=1)

    doc.add_paragraph("以下根据评分细则逐项评估投标文件可能得分。")

    add_table_from_data(
        ["评分项", "满分", "评分标准摘要", "预估得分", "扣分原因"],
        [
            ["价格分", "[XX]", "[标准]", "[XX]", "[原因]"],
            ["技术方案", "[XX]", "[标准]", "[XX]", "[原因]"],
            ["商务方案", "[XX]", "[标准]", "[XX]", "[原因]"],
            ["业绩/案例", "[XX]", "[标准]", "[XX]", "[原因]"],
            ["售后服务", "[XX]", "[标准]", "[XX]", "[原因]"],
            ["合计", "100", "", "[XX]", ""],
        ],
        col_widths=[2.5, 1.5, 4, 1.5, 4.5]
    )

    doc.add_paragraph()

    # ========== 七、商务条款检查 ==========
    add_heading_custom("七、商务条款检查结果", level=1)

    add_table_from_data(
        ["检查项", "招标要求", "投标承诺", "合规性"],
        [
            ["投标报价", "[要求]", "[承诺]", "[合规/不合规]"],
            ["交货期/工期", "[要求]", "[承诺]", "[合规/不合规]"],
            ["质保期", "[要求]", "[承诺]", "[合规/不合规]"],
            ["付款方式", "[要求]", "[承诺]", "[合规/不合规]"],
            ["售后服务", "[要求]", "[承诺]", "[合规/不合规]"],
        ],
        col_widths=[3, 4, 4, 3]
    )

    doc.add_paragraph()

    # ========== 八、修改建议汇总 ==========
    add_heading_custom("八、修改建议汇总", level=1)

    doc.add_paragraph("以下按优先级汇总所有修改建议，请务必在投递前逐项确认。")

    add_table_from_data(
        ["序号", "优先级", "建议内容", "涉及章节", "预估影响"],
        [
            ["1", "紧急", "[必须修改的建议]", "[章节位置]", "[影响程度]"],
            ["2", "重要", "[建议修改的内容]", "[章节位置]", "[影响程度]"],
            ["3", "建议", "[可选优化项]", "[章节位置]", "[影响程度]"],
        ],
        col_widths=[1, 1.5, 5, 3, 3.5]
    )

    # ========== 保存 ==========
    doc.save(output_path)
    print(f"审核报告已生成：{output_path}")
    return output_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="招投标文件审核报告生成器")
    parser.add_argument("--output", required=True, help="输出文件路径（.docx）")
    parser.add_argument("--title", default="招投标文件审核报告", help="报告标题")
    args = parser.parse_args()

    generate_report(args.output, args.title)
