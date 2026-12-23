# 常规两阶段视频制作流程

常规流程用于超出单任务 `max_duration`、需要串行续写，或需要用户先确认完整剧本与素材的任务。

## 目录

```text
output/video-maker/<Taskname-dir>/
  拍摄剧本.md
  assets/
    characters/
    scenes/
    products/
    audio/
    references/
  requests/
    segment_1.json
    segment_2.json
  media/
    segment_1.mp4
    segment_1_last_frame.png
    final.mp4
```

所有请求文件和本地媒体必须位于 `WORKSPACE_DIR` 内。

## 阶段一：规划与素材准备

读取 `reference/phase_1_planning.md`。先运行 `capabilities`，按真实 `max_duration` 拆分视频段落，并为每段准备完整参数。阶段一可以使用 `generate_image` 和素材搜索，但禁止运行 `submit`。

阶段一只维护 `拍摄剧本.md`，至少包含：

- 全局主题、风格、分辨率、画幅和声音策略。
- 每段 `brief`、时长、起始状态、动作推进、结束状态和衔接策略。
- 每个素材的用途、本地 path 或 URL，以及在数组中的编号。
- 每段完整的 `prompt`、`size`、`duration`、`ratio`、可选 `mode`（`mini`/`pro`/`fast`）、布尔开关和媒体字段，并写入 `requests/segment_N.json`。
- 用 `estimate` 对全部请求文件统一预估的预计费用（智点）。

准备完成后只做一次总确认，让用户选择“逐段确认”或“一次性全部生成”，并确认预估费用。两项都确认前不得进入阶段二。

## 阶段二：异步执行

用户确认后读取 `reference/phase_2_generation.md` 和 `reference/video_cli.md`。每段按以下状态流执行：

```text
核对 request JSON → 费用已确认 → submit → 记录 task_id → query（CLI 内轮询）
                                                ├─ succeeded：归档并继续下一段
                                                └─ failed：停止整个流程
```

CLI 负责把 request 中的本地 path 上传为 URL，成功上传不输出中间信息。不要自行调用文件上传 API，也不要把身份、模型或网关参数写入 request。

## 连续性

多段视频必须串行。上一段成功前不能提交依赖它的下一段；成功后优先使用返回的 `video_url` 或 `last_frame_url` 续写。不要为每段预制首帧，也不要使用生成前的假尾帧代替真实结果。

## 恢复与失败

- CLI 参数、path 或上传失败：按 `field`、`path`、`allowed_values` 修正后可重新运行，因为任务尚未创建；参数修正后先重新 `estimate` 并再次确认费用。
- 单轮中断或查询失败：使用本轮 `submit` 返回的 `task_id` 继续 `query`；不要重新提交。
- 已提交任务变为 `failed`：停止、不自动重提，向用户报告网关错误、完整参数和参考素材。
- 任务 `succeeded` 但本地下载失败：生成并未失败，保留 URL，稍后用同一 `task_id` 再次查询下载。
