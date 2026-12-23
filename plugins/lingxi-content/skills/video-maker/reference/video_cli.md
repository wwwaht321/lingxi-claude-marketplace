# 视频生成 CLI 参考

CLI 是视频任务的唯一调用入口：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" <command>
```

可用命令只有 `capabilities`、`estimate`、`submit` 和 `query`。每次命令只输出一个最终 JSON；不要用 `curl` 直接请求 Server。任何 `submit` 之前必须先用 `estimate` 统一预估智点并取得用户确认。

## 能力查询

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" capabilities
```

返回当前可用的 `supported_sizes`、`supported_ratios`、`min_duration`、`max_duration` 和三类素材数量上限。不要假设模型名称，也不要把模型或网关配置写进请求。

## 费用预估

`estimate` 在提交前统一预估本次要扣的全部智点。把本次所有请求文件一次传给它，它校验参数后交由 Server 按定价配置计算智点，不上传素材、不创建任务：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" estimate \
  --request "$TASK_DIR/requests/segment_1.json" \
  --request "$TASK_DIR/requests/segment_2.json"
```

- 多段视频必须一次传入全部请求文件，以同一次输出的 `total.credits` 为准；不要逐段预估后自行相加，也不要自行计算费用。
- CLI 不探测输入视频时长：未传入时长时按价格上限估算。需要更贴近实际时，追加 `--input-video-seconds <输入视频总时长>`（只能配合单个 `--request`，时长取自 `拍摄剧本.md`）。
- 请求参数在费用确认后有任何变化，必须重新运行 `estimate` 并再次向用户确认。
- CLI 返回错误时按 `field`、`allowed_values` 修正请求后重新预估。

输出示例：

```json
{
  "segments": [
    {"request": "requests/segment_1.json", "brief": "海边人物日落慢跑", "mode": "mini", "size": "480p", "output_seconds": 5.0, "has_input_video": false, "input_video_seconds": null, "credits": 103}
  ],
  "total": {"segment_count": 1, "credits": 103},
  "summary": "预计消耗约 103 智点",
  "note": "预估值为生成视频估算的智点，以实际扣费为主。"
}
```

`summary` 是可以直接放进确认问句的费用说明；`total.credits` 是全部段落的合计智点，`segments[i].credits` 是第 i 个请求文件的预估智点。

### 费用确认

拿到 `estimate` 输出后，调用一次 `ask_user_question` 让用户确认费用。问句中的段数和智点只能使用本次 `estimate` 输出的 `total.segment_count` 和 `summary` 原文，不要自行计算或改写数字，也不要在用户确认前运行 `submit`：

```json
{
  "header": "费用确认",
  "questions": [
    {
      "question": "本次视频生成共 <total.segment_count> 段，<summary>，是否继续生成？",
      "options": [
        {"label": "确认生成", "description": "按预估费用提交视频任务"},
        {"label": "取消", "description": "不提交任何视频任务"}
      ],
      "multiSelect": false
    }
  ]
}
```

预估值为生成视频估算的智点，以实际扣费为主。向用户确认时照搬 `summary` 原文，不要把预估数字表述为最终扣费承诺。用户选择「取消」时不提交任务，保留请求文件等待用户调整需求；选择「确认生成」后才可按原参数 `submit`。

## 提交请求

`submit` 只接受一个 UTF-8 JSON 文件：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" submit --request "$TASK_DIR/requests/segment_1.json"
```

完整示例：

```json
{
  "brief": "海边人物日落慢跑",
  "prompt": "@图片1中的人物在海边慢跑……",
  "reference_images": [
    {"type": "path", "path": "output/video-maker/demo/assets/characters/hero.png"}
  ],
  "input_videos": [
    {"type": "url", "url": "https://ai-gateway-save.ks3-cn-beijing.ksyuncs.com/<generated-video>.mp4"}
  ],
  "audios": [],
  "size": "1080p",
  "duration": "10",
  "ratio": "16:9",
  "mode": "mini",
  "enable_web_search": false,
  "generate_audio": true
}
```

`mode` 可选，取值为 `mini`、`fast` 或 `pro`，按照顺序生成视频能力递增；省略时沿用默认`mini`视频模型配置。`capabilities --mode <档位>` 返回该档位对应模型的能力边界，提交前按同一档位查询，避免预检与提交口径不一致。

`adapt`：仅 `pro` 档位做视频生视频（`input_videos` 非空）时由 CLI 在 `submit` 时自动补上，并按 `16:9` 提交（费用预估同样按 16:9 口径，不受该字段影响）；请求 JSON 中不要自行填写该字段。

固定必填字段：`brief`、`prompt`、`duration`、`ratio`。`size` 可选：用户未说明具体清晰度时省略或留空，CLI 默认传递 `supported_sizes` 中的最低画质，显式传入时必须位于 `supported_sizes` 内。`duration` 表示生成视频时长，普通取值必须位于 `min_duration` 到 `max_duration` 之间；`-1` 是沿用输入视频时长的特殊值。CLI 会拒绝未知字段、错误布尔类型和超出数值能力范围的值。

严格编辑输入视频并保持原时长时，使用 `duration=-1` 和 `ratio=adaptive`；用于续写时可以按目标新增时长传入能力范围内的 `duration`。CLI 不根据 `input_videos` 猜测任务类型，也不校验这些参数组合；若组合不受网关支持，按返回的原始错误调整参数。输入视频的时长限制以同档位 `capabilities` 返回值和下方能力表为准。

`brief` 用于标识本次生成语义。去除首尾空格后建议不超过 30 个字符；Server 还会执行最终截取。

## path/url 媒体对象

所有媒体字段均明确使用二选一对象：

```json
{"type":"path","path":"output/video-maker/demo/assets/ref.png"}
```

```json
{"type":"url","url":"https://example.com/ref.png"}
```

- `first_frame`、`last_frame` 是单个对象。
- `reference_images`、`input_videos`、`audios` 是对象数组。
- 本地 path 必须存在、可读、是普通文件并位于 `WORKSPACE_DIR` 内。
- path 会由 CLI 内部校验并通过预签名链路上传；上传成功不会产生额外输出，Server 只收到 URL。
- `input_videos` 只接受两种来源：工作区内的 `{ "type":"path", "path":"..." }`，或上一段生成结果的 `{ "type":"url", "url":"https://ai-gateway-save.ks3-cn-beijing.ksyuncs.com/..." }`。其他外部视频 URL 必须先下载到 `WORKSPACE_DIR`，再以 `type="path"` 提交；不要直接透传。
- 图片支持 jpeg/jpg、png、webp、bmp、tiff/tif、gif、heic、heif；视频支持 mp4、mov；音频支持 mp3、wav。
- 单文件上限：图片 30 MB、视频 200 MB、音频 15 MB。
- `reference_images` 不能与 `first_frame` 或 `last_frame` 同时传。

CLI 输出 `field`、`path` 或 `allowed_values` 时，按这些信息修正后重新运行即可。失败的 path 上传不会创建视频任务。

提交前还要遵守视频网关的静态媒体约束：

| 媒体 | 约束 |
| --- | --- |
| 图片 | 宽高比 0.4 到 2.5；宽、高各 300 到 6000 像素 |
| 单个输入视频 | 豆包 2.5 为 2 到 30 秒；豆包 2.0、快速和普通档位为 2 到 15 秒。Server 会按当前模型的独立输入视频时长配置做最终校验；24 到 60 FPS；宽高比 0.4 到 2.5；宽、高各 300 到 6000 像素；总像素 409600 到 8295044 |
| 全部输入视频 | 总时长不超过 30 秒；数量以 `max_input_videos` 为准 |
| 单个音频 | 2 到 30 秒 |
| 全部音频 | 总时长不超过 30 秒；数量以 `max_input_audios` 为准 |

对本地视频和音频可先用 `ffprobe -v error -print_format json -show_format -show_streams <path>` 检查。输入视频的实际时长由 Server 对可信来源重新探测，不能用请求 JSON 中的任何时长字段代替。

## 查询并等待

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" query \
  --task-id "<task_id>" \
  --output-dir "$TASK_DIR/media" \
  --basename "segment_1"
```

`query` 会立即查询一次，并在任务未结束时于脚本内部持续轮询，直至任务变为 `succeeded` 或 `failed`，不设置最长等待时间。不要在等待期间重复运行 `query`。

任务终态失败会正常输出 `status=failed` 的 JSON，其中包含服务端返回的 `error`；这不是 CLI 参数或网络异常。

任务成功时 CLI 自动下载视频与尾帧，使用 `.part` 临时文件并原子落盘。JSON 同时保留远端 URL 和真实 `local_path`。省略下载参数时默认保存到：

```text
$WORKSPACE_DIR/output/video-maker/recovered/<task_id>/
```

若视频已成功而下载失败，返回仍是 `status=succeeded`，并附带 `download_status=failed` 和远端 URL；可稍后用同一 `task_id` 再次查询下载。

