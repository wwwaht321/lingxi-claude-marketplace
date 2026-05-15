"""
第四次全国农业普查 - 普查数据质量检查脚本

功能：
1. 必填字段完整性检查
2. 数值范围合理性检查
3. 逻辑关系一致性检查
4. 重复记录检查
5. 输出清洗报告（Excel）

用法：
    python census_data_check.py <input_file> [--sheet SHEET] [--output OUTPUT]

参数：
    input_file  : Excel 或 CSV 文件路径
    --sheet     : Excel 工作表名（默认第一个）
    --output    : 输出报告路径（默认 census_check_report.xlsx）
"""

import sys
import os
import argparse
import pandas as pd
import numpy as np


def load_data(filepath: str, sheet: str = None) -> pd.DataFrame:
    """读取普查数据文件"""
    ext = os.path.splitext(filepath)[1].lower()
    if ext in (".xlsx", ".xls"):
        df = pd.read_excel(filepath, sheet_name=sheet or 0)
    elif ext == ".csv":
        df = pd.read_csv(filepath, encoding="utf-8-sig")
    else:
        raise ValueError(f"不支持的文件格式: {ext}，仅支持 .xlsx/.xls/.csv")
    return df


def check_required_fields(df: pd.DataFrame) -> pd.DataFrame:
    """检查必填字段的缺失情况"""
    required = [
        "乡镇", "村", "户主姓名", "登记编码",
        "耕地面积", "播种面积"
    ]
    # 自动检测实际存在的必填字段
    actual_required = [c for c in required if c in df.columns]
    if not actual_required:
        return pd.DataFrame({"提示": ["未检测到标准必填字段，请确认列名是否正确"]})

    results = []
    for col in actual_required:
        null_count = df[col].isnull().sum()
        empty_str = (df[col].astype(str).str.strip() == "").sum() if df[col].dtype == object else 0
        total = null_count + empty_str
        if total > 0:
            rows = df[df[col].isnull() | (df[col].astype(str).str.strip() == "")].index.tolist()
            results.append({
                "检查类型": "必填缺失",
                "字段名": col,
                "异常记录数": total,
                "异常行号": str([r + 2 for r in rows[:20]])  # Excel行号从1起，加上表头
            })
    return pd.DataFrame(results) if results else pd.DataFrame()


def check_numeric_ranges(df: pd.DataFrame) -> pd.DataFrame:
    """检查数值字段的合理范围"""
    rules = {
        "耕地面积": {"min": 0, "max": 5000, "unit": "亩"},
        "播种面积": {"min": 0, "max": 10000, "unit": "亩"},
        "粮食产量": {"min": 0, "max": 100000, "unit": "吨"},
        "农业收入": {"min": 0, "max": 50000000, "unit": "元"},
        "家庭人口": {"min": 1, "max": 50, "unit": "人"},
        "从业人员": {"min": 0, "max": 100, "unit": "人"},
    }
    actual_rules = {k: v for k, v in rules.items() if k in df.columns}
    if not actual_rules:
        return pd.DataFrame()

    results = []
    for col, rule in actual_rules.items():
        if df[col].dtype not in (np.float64, np.int64, float, int):
            continue
        out_of_range = df[
            (df[col] < rule["min"]) | (df[col] > rule["max"])
        ]
        if len(out_of_range) > 0:
            rows = out_of_range.index.tolist()
            values = out_of_range[col].tolist()
            results.append({
                "检查类型": "数值超范围",
                "字段名": f"{col}({rule['unit']})",
                "合理范围": f"{rule['min']}~{rule['max']}",
                "异常记录数": len(rows),
                "异常行号": str([r + 2 for r in rows[:20]]),
                "示例值": str(values[:5])
            })
    return pd.DataFrame(results) if results else pd.DataFrame()


def check_logic_consistency(df: pd.DataFrame) -> pd.DataFrame:
    """检查逻辑关系一致性"""
    results = []

    # 复种指数 = 播种面积 / 耕地面积
    if "播种面积" in df.columns and "耕地面积" in df.columns:
        valid = df[(df["耕地面积"] > 0) & df["播种面积"].notna() & df["耕地面积"].notna()]
        if len(valid) > 0:
            ratio = valid["播种面积"] / valid["耕地面积"]
            invalid = valid[(ratio < 0.3) | (ratio > 5.0)]
            if len(invalid) > 0:
                rows = invalid.index.tolist()
                ratios = (invalid["播种面积"] / invalid["耕地面积"]).round(2).tolist()
                results.append({
                    "检查类型": "逻辑异常",
                    "规则": "复种指数=播种面积/耕地面积，合理范围0.3~5.0",
                    "异常记录数": len(rows),
                    "异常行号": str([r + 2 for r in rows[:20]]),
                    "示例值": str(ratios[:5])
                })

    # 从业人员 <= 家庭人口
    if "从业人员" in df.columns and "家庭人口" in df.columns:
        invalid = df[df["从业人员"] > df["家庭人口"]]
        if len(invalid) > 0:
            rows = invalid.index.tolist()
            results.append({
                "检查类型": "逻辑异常",
                "规则": "从业人员不得大于家庭人口",
                "异常记录数": len(rows),
                "异常行号": str([r + 2 for r in rows[:20]]),
                "示例值": ""
            })

    # 产量应与播种面积正相关（单产检查：亩产 kg）
    if all(c in df.columns for c in ["粮食产量", "播种面积"]):
        valid = df[(df["播种面积"] > 0) & (df["粮食产量"] >= 0)]
        if len(valid) > 0:
            yield_per_mu = valid["粮食产量"] * 1000 / valid["播种面积"]  # 吨→kg / 亩
            invalid = valid[(yield_per_mu < 50) | (yield_per_mu > 1500)]
            if len(invalid) > 0:
                rows = invalid.index.tolist()
                yields = (invalid["粮食产量"] * 1000 / invalid["播种面积"]).round(1).tolist()
                results.append({
                    "检查类型": "逻辑异常",
                    "规则": "粮食亩产合理范围50~1500 kg/亩",
                    "异常记录数": len(rows),
                    "异常行号": str([r + 2 for r in rows[:20]]),
                    "示例值": f"{yields[:5]} kg/亩"
                })

    return pd.DataFrame(results) if results else pd.DataFrame()


def check_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    """检查重复记录"""
    id_cols = [c for c in ["登记编码", "户主姓名", "身份证号"] if c in df.columns]
    if not id_cols:
        return pd.DataFrame()

    results = []
    for col in id_cols:
        dup = df[df.duplicated(subset=[col], keep=False)]
        if len(dup) > 0:
            rows = sorted(set(dup.index.tolist()))
            results.append({
                "检查类型": "重复记录",
                "去重字段": col,
                "涉及记录数": len(rows),
                "异常行号": str([r + 2 for r in rows[:20]])
            })
    return pd.DataFrame(results) if results else pd.DataFrame()


def generate_report(results: dict, output_path: str):
    """生成 Excel 质量检查报告"""
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        # 汇总页
        summary_data = []
        total_errors = 0
        for name, df_result in results.items():
            count = len(df_result) if df_result is not None and len(df_result) > 0 else 0
            total_errors += count
            summary_data.append({"检查项目": name, "异常记录数": count, "状态": "通过" if count == 0 else "需复核"})
        summary_data.append({"检查项目": "合计", "异常记录数": total_errors, "状态": "合格" if total_errors == 0 else "需复核"})

        pd.DataFrame(summary_data).to_excel(writer, sheet_name="汇总", index=False)

        # 各检查项明细
        for name, df_result in results.items():
            if df_result is not None and len(df_result) > 0:
                sheet_name = name[:31]  # Excel sheet名最长31字符
                df_result.to_excel(writer, sheet_name=sheet_name, index=False)

    print(f"[OK] 质量检查报告已生成: {output_path}")
    print(f"     共发现 {total_errors} 条异常记录，请逐项复核。")


def main():
    parser = argparse.ArgumentParser(description="第四次全国农业普查 - 数据质量检查")
    parser.add_argument("input_file", help="普查数据文件路径（Excel/CSV）")
    parser.add_argument("--sheet", default=None, help="Excel工作表名（默认第一个）")
    parser.add_argument("--output", default=None, help="输出报告路径（默认 census_check_report.xlsx）")
    args = parser.parse_args()

    df = load_data(args.input_file, args.sheet)
    print(f"[OK] 已读取 {len(df)} 条记录，{len(df.columns)} 个字段")

    results = {
        "必填字段检查": check_required_fields(df),
        "数值范围检查": check_numeric_ranges(df),
        "逻辑一致性检查": check_logic_consistency(df),
        "重复记录检查": check_duplicates(df),
    }

    output = args.output or "census_check_report.xlsx"
    generate_report(results, output)


if __name__ == "__main__":
    main()
