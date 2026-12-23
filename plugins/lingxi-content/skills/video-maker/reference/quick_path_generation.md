# 快速通道：单段视频

快速通道只适用于一次视频任务可以完成的需求。档位已在入口询问确定，`capabilities` 已按该档位查询；普通生成或续写所需时长必须不超过本次 `max_duration`。

## 执行顺序

1. 创建任务目录：

```text
output/video-maker/<Taskname-dir>/
  assets/
    characters/
    scenes/
    audio/
    references/
  requests/
    segment_1.json
  media/
```

2. 按需准备素材，准备素材前读取 `image_asset_preparation.md`。生成提示词前阅读 `prompting.md`，提交前阅读 `video_cli.md`。除用户自上传音频素材，不在本地额外生成音频素材，音频需求直接在生成视频 prompt描述。
3. 把完整业务参数写入 `requests/segment_1.json`，`mode` 使用入口询问确定的档位。素材可以使用 `{ "type":"path", "path":"..." }` 或 `{ "type":"url", "url":"..." }`；不要自行上传 path。`input_videos` 的 URL 仅可使用上一段生成结果的 `ai-gateway-save.ks3-cn-beijing.ksyuncs.com` 地址，其他外部视频须先下载到工作区再以 path 提交。
4. 提交前阅读 `video_cli.md` 的「费用预估」，运行一次 `estimate` 预估本段要扣的智点，再按固定结构调用 `ask_user_question` 让用户确认费用；用户确认前不得提交：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" estimate \
  --request "$TASK_DIR/requests/segment_1.json"
```

5. 用户确认后正式提交一次：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" submit \
  --request "$TASK_DIR/requests/segment_1.json"
```

6. 将返回的 `task_id` 记入任务记录，随后查询并等待终态：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" query \
  --task-id "<task_id>" \
  --output-dir "$TASK_DIR/media" \
  --basename "final"
```

7. `query` 会在脚本内轮询至终态；等待期间不要重复查询或重复提交。`succeeded` 时以 JSON 中的 `local_path` 为最终文件位置。

## 请求要求

- `brief`：必填，概括本段语义，建议不超过 30 个字符。
- `prompt`、`duration`、`ratio`：必填；值必须符合本次 `capabilities`。需求为严格编辑视频时并保持原视频时长时使用 `duration=-1`、`ratio=adaptive`；续写可以在能力范围内指定 `duration`。
- `size`：可选；用户未说明具体清晰度时省略该字段，CLI 默认传递本次 `capabilities` 中 `supported_sizes` 的最低画质。显式传入时取值必须符合本次 `capabilities`。
- `reference_images`、`input_videos`、`audios`：优先使用用户已有素材。
- `reference_images` 不能与 `first_frame` 或 `last_frame` 同时传。
- `@图片N`、`@视频N`、`@音频N` 必须与对应数组顺序一致。

## 失败处理

- CLI 返回 `field`、`path` 或 `allowed_values` 时，任务尚未创建。修正 JSON 或素材后必须重新运行 `estimate` 并再次确认费用，才可重新运行 `submit`。
- 任务状态为 `failed` 时立即停止，不自动重提。向用户展示错误、本次完整参数和参考素材，等待用户决定。
- `status=succeeded` 且 `download_status=failed` 时不要说生成失败；保留远端 URL，可稍后以同一 `task_id` 重试 `query`。
