---
name: video-maker
description: "当用户希望创作、生成、续写、编辑或规划任何形式的视频或动态影像内容时使用本技能，包括动画、卡通、二维/三维动画、动效、短剧、宣传片、角色或产品展示、口播广告及教学演示等视频任务。"
---

## 入口

1. 在任何能力查询或视频任务提交前，调用一次 `ask_user_question` 让用户选择模型能力。调用参数必须使用下面的固定结构：选项只放用户可见的中文名称，不得在 `header`、`question`、`label` 或 `description` 中混入 `mini`、`fast`、`pro` 等内部值，也不得自行增删或改写选项。

```json
{
  "header": "视频模型",
  "questions": [
    {
      "question": "请选择视频模型能力",
      "options": [
        {"label": "普通", "description": "性价比最高，生成费用最低"},
        {"label": "快速（推荐）", "description": "生成更快，费用适中"},
        {"label": "专业", "description": "效果能力最强，生成费用最高"}
      ],
      "multiSelect": false
    }
  ]
}
```

   收到选择后，仅按下列固定映射确定本轮 `mode`：`普通` → `mini`；`快速` → `fast`；`专业` → `pro`。`mode` 只用于后续 CLI 命令和请求 JSON，绝不作为询问选项的展示值。用户没有完成选择时不得查询能力或提交任务。
2. 用户选择档位后再运行能力查询，携带所选档位，当前 Server 返回的时长、清晰度、比例和素材数量限制才是本轮任务的准确信息：

```bash
bash "$SKILL_PATH_BASH/video-maker/scripts/video.sh" capabilities --mode <mini|fast|pro>
```

3. 根据返回的 `max_duration` 路由：
- 快速通道：用户只需生成或编辑一个视频段落，且总时长不超过 `max_duration`，读取 `reference/quick_path_generation.md`。
- 常规两阶段流程：总时长超过 `max_duration`、需要多段续写或用户需要先确认剧本时，读取 `generate_video.md`。

快速通道与常规流程互斥。不要根据文档中的示例值猜测能力边界。

## 阶段文档

| 路径/阶段 | 读取文档 | 目标 |
| --- | --- | --- |
| 快速通道 | `reference/quick_path_generation.md` | 使用一次正式请求生成单段视频 |
| 阶段一 | `reference/phase_1_planning.md` | 完成需求分析、视频段落规划、素材准备和 `拍摄剧本.md`，最后发起一次总确认 |
| 阶段二 | `reference/phase_2_generation.md` | 按已确认剧本提交、查询、归档并串行续写 |

按阶段闸门读取，不要提前加载后续阶段文档。

## 按需参考

- `reference/video_cli.md`：提交前必须阅读，包含费用预估与确认、请求 JSON、path/url 和异步查询规则。
- `reference/prompting.md`：编写每个视频段落的 `prompt` 时阅读。
- `reference/image_asset_preparation.md`：调用 `generate_image` 准备主体、产品或场景素材前阅读。

## 基本规则

1. 任务产物写入 `output/video-maker/<任务名或时间戳>/`，素材、请求和结果都放在该任务目录内。
2. 常规流程只维护一份过程文档 `拍摄剧本.md`；每段完整请求参数、素材 URL/本地 path、任务 ID 和终态结果都写入该文档。
3. 阶段一禁止提交视频任务；用户总确认后才进入阶段二。
4. 每个视频段落对应一个异步任务。段内可写多个镜头，但不要为段内镜头拆分任务。
5. 每次 `submit` 都必须包含有语义的 `brief`，去除首尾空格后建议不超过 30 个字符。
6. 任何 `submit` 之前，必须先用 `video.sh estimate` 一次传入本次全部请求文件，统一预估本次要扣的智点，再按 `reference/video_cli.md` 的固定结构调用 `ask_user_question` 让用户确认费用；费用数字只能来自 `estimate` 输出，用户确认前不得提交，请求参数变化后必须重新预估并再次确认。
7. 用户未说明具体清晰度时，请求不传 `size` 或留空，CLI 默认传递本次 `capabilities` 中 `supported_sizes` 的最低画质；用户明确要求更高清晰度时才使用其他档位。
8. `submit` 返回 `task_id` 只表示受理成功。`query` 会在脚本内轮询，直至任务成功或失败；除非用户明确要求停止，否则始终继续等待。轮询期间不得重复执行 `query`、重复提交或终止该任务。
9. CLI 查询成功时会自动下载视频和尾帧，并在最终 JSON 中返回真实 `local_path`。生成成功但下载失败时，任务仍是 `succeeded`，根据 URL 或重新执行 `query` 恢复下载。
10. 已受理任务返回 `failed` 后立即停止，不自动改写 prompt 或重新提交。仅 CLI 在任务创建前返回的参数、路径或上传错误可以纠正后重试命令。
11. 多段连续视频必须串行：上一段成功后，使用其 URL 或尾帧作为下一段素材。全部成功后再用 ffmpeg 合成 `media/final.mp4`。
12. `input_videos` 仅可引用工作区内的本地 path，或上一段生成结果的 `ai-gateway-save.ks3-cn-beijing.ksyuncs.com` URL。其他外部视频先下载到工作区，再交给 CLI 通过 path 上传。
