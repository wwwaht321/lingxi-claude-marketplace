#!/usr/bin/env bash
# PPT 幻灯片工具集
#
# 用法:
#   pptx.sh check-layout <htmls...> [--mode full|static]  提交布局检测任务（异步，输出 task_id）
#   pptx.sh html-to-pptx <htmls...> -o <output>            提交 PPTX 转换任务（异步，输出 task_id）
#   pptx.sh screenshot   <htmls...> [-o <dir>]             提交截图任务（异步，输出 task_id）
#   pptx.sh check-visual <htmls...> [-o <dir>]             截图并拼接网格图，用于视觉检查
#   pptx.sh query-task <task_id> [-o <output>]             查询任务状态 / 下载结果
#   pptx.sh cancel-task <task_id>                          取消任务

#   pptx.sh get-allowed-fonts                              获取当前系统允许使用的字体列表（白名单 ∩ 系统已安装字体）
#   pptx.sh list-templates                                 获取模板索引（随机排列后输出 JSON）
#   pptx.sh fetch-builtin-template <template_id> -o <dir>  下载内置模板到工作区
#   pptx.sh list-user-templates                            列出当前用户的个人模板
#   pptx.sh fetch-template <theme_id> -o <dir>             预取个人模板资源（后台执行，用 await 等待）
#
#   pptx.sh export-screenshots <pptx> -o <dir>              云端导出逐页 PNG
#   pptx.sh flatten <pptx> --template-dir <dir>            解压并摊平模板（raw/、flat/）
#   pptx.sh shell-report <flat> -o <report.json>           检测跨页共享元素
#   pptx.sh make-skeleton --template-dir <dir> --edit-dir <dir> --pages ...
#   pptx.sh apply-flat build --edit-dir <dir>
#   pptx.sh pack <build> -o <output.pptx>                  打包 PPTX
#
#   pptx.sh cover-prepare --ppt-dir <dir>                  个人模板封面预览：摊平、搭骨架、复制到 edit/pages/
#   pptx.sh cover-build --ppt-dir <dir>                    个人模板封面预览：写回并打包 slide_cover_01.pptx
#   pptx.sh cover-screenshots --ppt-dir <dir>              个人模板封面预览：云端导出截图到 cover_template/
#
#   pptx.sh extract-style <pptx> -o <dir> --slides 3,5    提取指定页样式（style_report.json）
#   pptx.sh gen-part --ppt-dir <dir>                       混合做同款：生成页导出 gen_part.pptx
#   pptx.sh hybrid-manifest --ppt-dir <dir>                混合做同款：核对并汇总产物
#   pptx.sh assemble --ppt-dir <dir> -o <output.pptx>      混合做同款：合并出成品 PPTX
#   pptx.sh stage plan|gen [--skill <skill>]               标记耗时阶段（仅上报指标，默认 template_ppt）
#
# 注意: 由于 bash 工具可能在 10s 后自动转入后台，check-layout、html-to-pptx 和 screenshot
#       仅完成"提交"即返回 task_id。模型需手动调用 query-task 获取最终结果。
SCRIPT_DIR="$(dirname "$0")"
python "$SCRIPT_DIR/pptx_cli.py" "$@" 2>&1
