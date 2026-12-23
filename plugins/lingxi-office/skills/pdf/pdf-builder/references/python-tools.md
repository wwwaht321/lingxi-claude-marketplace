# 共用 Python 与辅助操作

doctor 成功只证明该启动环境可用，不保证之后的裸 `python` 具有相同 DLL 路径。构建、报告读取与图片处理都通过本包 Shell 入口执行；用 `PDF_BUILDER_PYTHON` 固定已确认的解释器文件，不在任务中安装或切换 Python。

```bash
# 配置仅限当前执行环境；若工具不保留环境变量，随调用传入同一值。
export PDF_BUILDER_PYTHON="<doctor 的 python.executable>"

# 可选：stdout 被截断时读取已有报告摘要，不再渲染或验证 PDF。
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_tools.sh" report "<build 的 reportPath>"

# 自写辅助脚本同样通过启动器运行，不重复编写解释器探测命令。
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_python.sh" "<workspace>/helper.py" <参数>
```

report 摘要在构建尚不可交付时也返回退出码 1，这是质量/发布状态，不代表 Python 未启动；读取 agentAction 和 errors 一次即可，不因此重复运行摘要。

图片预处理在首次构建前完成。为照片创建 `images.json`，路径相对于该 JSON：

```json
{"images":[{"source":"original/photo.png","output":"media/photo.jpg"}]}
```

```bash
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_tools.sh" prepare-images \
  "<project_dir>/.src/images.json" --max-width 1600 --quality 84
```

此命令使用已有 Pillow，按 EXIF 方向转正，等比缩小，不放大、不修改源图、不覆盖已有输出；返回尺寸及字节数。仅用于明确需要 JPEG 的普通照片。SVG、图表、透明素材保留原格式，不用此命令转 JPEG。已完成构建的低分辨率 advisory 只报告，不自动预处理并重建。

`pdf_python.sh` 在 Windows Git Bash 中识别所选解释器旁已存在的 `Library/bin`，为探针和最终子进程使用一致的 PATH，并固定子进程 JSON 输出为 UTF-8；不修改全局配置或安全策略，不承诺修复所有权限/DLL 故障。显式解释器不可用时返回 JSON 及非零退出码，不切换解释器继续尝试。

不要在命令末尾直接追加 `; echo code=$?`，那会让最后一次 echo 的 0 掩盖 Python 失败。工具本身已提供退出码；确需打印时用 `status=$?; printf 'exit=%s\n' "$status"; exit "$status"` 保留同一状态。遇环境错误保留原始输出并停止，不反复尝试裸 python/python3、反复读取相同 JSON 或改用模型页图检查。
