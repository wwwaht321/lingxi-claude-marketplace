# 官网图片预采集

1. 使用**搜索工具**确认目标 URL：具体产品取该产品的官网详情页，其他主题取官网首页。验证 URL 可正常访问，**禁止**自行猜测官网或具体产品页的 URL。
2. 将确认后的 URL 作为 `img_fetch.collect` 的 `url` 参数，通过 `python_cell_exec` 调用：
```python
import os
import sys

sys.path.insert(0, os.path.join(os.getenv("SKILL_PATH"), "pptx", "scripts"))
import img_fetch
print(await img_fetch.collect(
    url="<官网 URL>",
    ppt_dir="<ppt-dir>",
))
```

脚本已内置滚动懒加载、多源采图、带防盗链信息的下载、图片校验、尺寸过滤等逻辑，并写入 `<ppt-dir>/assets/`。**不要调用 Browser CLI、临时改写采集 JS，或另写 Python/curl 下载脚本**。

将入库图片按 `official_<序号>` 顺序分批，每批最多九张，使用 `image-grid` 拼接为自适应网格：
```bash
# 将所有页面截图拼接为自适应网格
bash "$SKILL_PATH_BASH/pptx/scripts/pptx.sh" image-grid \
  <图片1路径> <图片2路径> ... \
  -o "<ppt-dir>/check_grid_01.png"
# 每批最多九张图片，多的需要开启更多批次的拼接。
```

随后使用 `view_image` 查看每张拼接图。网格中的图片按命令输入顺序从左到右、从上到下排列，据此逐张识别实际内容并记录实际宽高。将结果写入 `<ppt-dir>/official_assets.md`：
```markdown
# 官网图片素材

| 图片 ID | 图片内容 | 本地路径 | 尺寸 |
|---|---|---|---|
| official_01 | （基于 view_image 结果填写） | <ppt-dir>/assets/official_01.jpg | 3200×1800 |
```

若官网无可用图片，在 `official_assets.md` 中注明：
> 已检查 [实体名] 官网（https://...），未发现内容相关且可用的高清图片素材。
