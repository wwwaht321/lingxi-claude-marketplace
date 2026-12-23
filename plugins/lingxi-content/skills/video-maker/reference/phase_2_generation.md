# 阶段二：视频生成与交付

阶段二只执行用户已经确认的 `拍摄剧本.md`。禁止临时改写剧情、预制首帧或擅自改变已确认参数。

## 入口条件

- `拍摄剧本.md` 存在并包含每段的 `brief`、`prompt`、`size`、`duration`、`ratio` 和素材绑定。
- 每段请求的 `mode` 使用剧本「生成档位」中已确认的档位（`mini`、`fast` 或 `pro`），续写段落保持同一档位。
- 用户已确认素材与剧本，并选择“逐段确认”或“一次性全部生成”。
- 剧本「预计费用」已由 `estimate` 生成并经用户确认；确认后任何请求参数发生变化，都必须重新 `estimate` 并再次确认。
- 已重新运行 `capabilities`，确认剧本参数仍符合当前能力。

任一条件不满足时返回阶段一。

## 每段严格流程

1. 阅读 `video_cli.md`，核对 `$TASK_DIR/requests/segment_N.json` 与剧本一致；剧本在确认后有修订时先更新请求文件。
2. 检查所有 `@图片N`、`@视频N`、`@音频N` 与素材数组顺序一致。
3. 确认费用已经用户确认（“逐段确认”时在本次确认中附上 `estimate` 输出里该段的 `credits`），然后运行一次正式提交：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" submit \
  --request "$TASK_DIR/requests/segment_N.json"
```

4. 把返回的 `task_id` 和状态写回 `拍摄剧本.md`，随后查询并等待终态：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" query \
  --task-id "<task_id>" \
  --output-dir "$TASK_DIR/media" \
  --basename "segment_N"
```

5. `query` 会在脚本内轮询至终态；等待期间不要创建第二个任务或重复执行 `query`。
6. `succeeded` 时记录 `video_url`、`last_frame_url`、`local_path` 和 `last_frame_path`。只有本段成功后才能继续依赖它的下一段。
7. `failed` 时立即停止；不继续后续段落，也不合成。

## 串行续写

上一段视频满足输入限制时，下一段可使用：

```json
{
  "input_videos": [
    {"type": "url", "url": "<上一段 video_url>"}
  ]
}
```

并在 prompt 写明：`@视频1是上一段视频，向后延长@视频1，继续生成本段内容。`

需要尾帧衔接并同时使用其他参考图时，可将上一段尾帧放在 `reference_images[0]`：

```json
{
  "reference_images": [
    {"type": "url", "url": "<上一段 last_frame_url>"},
    {"type": "path", "path": "<其他参考图>"}
  ]
}
```

此时不要同时传 `first_frame` 或 `last_frame`。

## 失败边界

- 参数、path、文件格式或上传错误发生在提交前，可按 CLI 的 `field`/`path` 修正后重新执行；参数修正后先重新 `estimate` 并再次确认费用。
- 单轮查询因连接中断而未取得终态时，使用本轮 `submit` 返回的 `task_id` 继续 `query`；不要重新提交相同请求。
- 已提交任务变成 `failed` 后，不自动重试、不改写 prompt 重提。向用户报告失败段落、网关错误、完整参数及参考素材；用户决定调整参数重提时，重新 `estimate` 并再次确认费用。
- `succeeded` 但 `download_status=failed` 仅代表本地归档失败；远端视频已经生成，稍后可用同一 `task_id` 再查并下载。

## 最终合成

所有段落成功后，在 `$TASK_DIR/media` 生成 `concat.txt`，再使用 ffmpeg 合成 `final.mp4`。编码一致时优先流复制；失败后再转码：

```bash
ffmpeg -y -f concat -safe 0 -i concat.txt -c copy final.mp4
```

```bash
ffmpeg -y -f concat -safe 0 -i concat.txt \
  -c:v libx264 -pix_fmt yuv420p -preset medium -crf 18 \
  -c:a aac -b:a 192k final.mp4
```
