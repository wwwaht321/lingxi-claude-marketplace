"""
第四次全国农业普查 - 分组汇总统计脚本

功能：
1. 按乡镇/村分组汇总核心指标
2. 按经营规模分组统计
3. 按行业类型分组统计
4. 计算结构占比与增长对比
5. 输出标准 Excel 汇总表（含图表）

用法：
    python census_summary.py <input_file> [--sheet SHEET] [--output OUTPUT] [--group GROUP]

参数：
    input_file  : Excel 或 CSV 文件路径
    --sheet     : Excel 工作表名
    --output    : 输出汇总表路径（默认 census_summary.xlsx）
    --group     : 分组字段（默认"乡镇"，可改为"村"等）
"""

import sys
import os
import argparse
import pandas as pd
import numpy as np
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.utils import get_column_letter


def load_data(filepath: str, sheet: str = None) -> pd.DataFrame:
    ext = os.path.splitext(filepath)[1].lower()
    if ext in (".xlsx", ".xls"):
        df = pd.read_excel(filepath, sheet_name=sheet or 0)
    elif ext == ".csv":
        df = pd.read_csv(filepath, encoding="utf-8-sig")
    else:
        raise ValueError(f"不支持的文件格式: {ext}")
    return df


def summarize_by_group(df: pd.DataFrame, group_col: str) -> pd.DataFrame:
    """按指定字段分组汇总核心指标"""
    numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
    agg_dict = {}
    for col in numeric_cols:
        if col in ("登记编码", "身份证号"):
            continue
        if "面积" in col or "收入" in col or "产量" in col:
            agg_dict[col] = "sum"
        elif "人口" in col or "人员" in col:
            agg_dict[col] = "sum"
        elif "户" in col:
            agg_dict[col] = "count"

    if not agg_dict:
        # 通用汇总：对所有数值字段求和
        agg_dict = {c: "sum" for c in numeric_cols}

    # 计数列
    count_col = [c for c in df.columns if "编码" in c or "姓名" in c][0] if any(
        "编码" in c or "姓名" in c for c in df.columns
    ) else df.columns[0]
    agg_dict[count_col] = "count"

    stats = df.groupby(group_col).agg(agg_dict).reset_index()
    stats.rename(columns={count_col: "记录数"}, inplace=True)
    return stats


def add_scale_groups(df: pd.DataFrame) -> pd.DataFrame:
    """按耕地面积添加经营规模分组"""
    if "耕地面积" not in df.columns:
        return df

    bins = [0, 5, 15, 30, 50, 100, 500, float("inf")]
    labels = ["5亩以下", "5-15亩", "15-30亩", "30-50亩", "50-100亩", "100-500亩", "500亩以上"]
    df = df.copy()
    df["经营规模"] = pd.cut(df["耕地面积"], bins=bins, labels=labels, right=False)
    return df


def add_age_groups(df: pd.DataFrame) -> pd.DataFrame:
    """按年龄添加从业人员分组"""
    age_col = None
    for c in df.columns:
        if "年龄" in c:
            age_col = c
            break
    if age_col is None:
        return df

    df = df.copy()
    bins = [0, 30, 45, 60, float("inf")]
    labels = ["30岁以下", "30-45岁", "45-60岁", "60岁以上"]
    df["年龄段"] = pd.cut(df[age_col], bins=bins, labels=labels, right=False)
    return df


def format_excel(output_path: str):
    """美化 Excel 输出"""
    wb = load_workbook(output_path)

    header_font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill("solid", fgColor="2F5496")
    data_font = Font(name="微软雅黑", size=10)
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin")
    )

    for ws in wb.worksheets:
        # 表头样式
        for cell in ws[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = thin_border

        # 数据区样式 + 列宽自适应
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.font = data_font
                cell.border = thin_border
                cell.alignment = Alignment(horizontal="center")
            # 数值列右对齐
            if isinstance(cell.value, (int, float)):
                cell.alignment = Alignment(horizontal="right")
                if isinstance(cell.value, float):
                    cell.number_format = "#,##0.00"

        # 列宽
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                if cell.value:
                    val_len = len(str(cell.value))
                    if val_len > max_len:
                        max_len = val_len
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 10), 30)

    wb.save(output_path)


def add_charts(output_path: str, group_col: str):
    """为汇总表添加图表"""
    wb = load_workbook(output_path)
    ws = wb["分组汇总"]

    data_rows = ws.max_row - 1
    data_cols = ws.max_column

    if data_rows < 2 or data_cols < 3:
        return

    # 柱状图：前两个数值列
    chart = BarChart()
    chart.title = f"各{group_col}核心指标对比"
    chart.x_axis.title = group_col
    chart.style = 10
    chart.width = 22
    chart.height = 14

    # 找到前两个数值列
    num_cols = []
    for col_idx in range(2, data_cols + 1):
        cell_val = ws.cell(row=2, column=col_idx).value
        if isinstance(cell_val, (int, float)):
            num_cols.append(col_idx)
            if len(num_cols) >= 2:
                break

    for col_idx in num_cols:
        data = Reference(ws, min_col=col_idx, min_row=1, max_row=data_rows + 1)
        chart.add_data(data, titles_from_data=True)

    cats = Reference(ws, min_col=1, min_row=2, max_row=data_rows + 1)
    chart.set_categories(cats)

    ws.add_chart(chart, f"{get_column_letter(data_cols + 2)}1")
    wb.save(output_path)


def main():
    parser = argparse.ArgumentParser(description="第四次全国农业普查 - 分组汇总统计")
    parser.add_argument("input_file", help="普查数据文件路径")
    parser.add_argument("--sheet", default=None, help="工作表名")
    parser.add_argument("--output", default="census_summary.xlsx", help="输出路径")
    parser.add_argument("--group", default="乡镇", help="分组字段")
    args = parser.parse_args()

    df = load_data(args.input_file, args.sheet)
    print(f"[OK] 已读取 {len(df)} 条记录")

    with pd.ExcelWriter(args.output, engine="openpyxl") as writer:
        # 1. 分组汇总
        group_col = args.group if args.group in df.columns else df.columns[0]
        stats = summarize_by_group(df, group_col)
        stats.to_excel(writer, sheet_name="分组汇总", index=False)

        # 2. 经营规模分布
        if "耕地面积" in df.columns:
            df_scaled = add_scale_groups(df)
            scale_dist = df_scaled.groupby("经营规模", observed=False).size().reset_index(name="户数")
            scale_dist["占比(%)"] = (scale_dist["户数"] / scale_dist["户数"].sum() * 100).round(2)
            scale_dist.to_excel(writer, sheet_name="经营规模分布", index=False)

        # 3. 年龄结构
        df_aged = add_age_groups(df)
        if "年龄段" in df_aged.columns:
            age_dist = df_aged.groupby("年龄段", observed=False).size().reset_index(name="人数")
            age_dist["占比(%)"] = (age_dist["人数"] / age_dist["人数"].sum() * 100).round(2)
            age_dist.to_excel(writer, sheet_name="年龄结构", index=False)

    format_excel(args.output)
    add_charts(args.output, group_col)
    print(f"[OK] 汇总表已生成: {args.output}")


if __name__ == "__main__":
    main()
