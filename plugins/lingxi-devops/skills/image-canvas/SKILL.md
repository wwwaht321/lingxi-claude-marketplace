---
name: image-canvas
description: "编辑用户已经提供的图片。当本轮 Canvas 上下文包含编辑操作，或用户明确要求修改已有图片时使用。包含以下六类能力：\n- 抠图：分离图中的指定主体，交付透明背景 PNG。\n- 变清晰：提升清晰度、边缘细节与材质纹理，保持主体、构图和颜色不变。\n- 调整比例：改变画布宽高比，完整保留原图内容并只向外扩展。\n- 智能擦除：删除画笔圈定的区域或描述指向的内容，并用周围背景自然补全。\n- 局部编辑：按区域修改或替换图中对象，可在一次调用中处理多个区域。\n- 跨图合成：将一张图中的主体按用户描述放入另一张图。"
---

# 图片 Canvas（image-canvas）

对**已经存在的图片**执行编辑，输出一张新的图片。

- 新建图片、或产物是全新画面 → 用 `generate_image`；

## 操作选择

| 用户意图 | operation | 输入 | 选区/轨迹 |
|---|---|---|---|
| 抠出主体、去背景、要透明图 | `cutout` | 1 张 | 不需要；主体描述写在 `--prompt`。一次最多返回 6 个透明图层 |
| 变清晰、修复模糊、增强细节 | `enhance` | 1 张 | 不接受 |
| 改横竖版、换画布比例 | `ratio` | 1 张 | 不需要；Canvas 轮次用上下文里的比例，普通对话需传 `--aspect-ratio` |
| 删掉某物、涂抹擦除 | `erase` | 1 张 | 可选；有轨迹按轨迹，无轨迹按描述定位 |
| 改颜色、换物体、局部替换 | `edit` | 1 张 | Canvas 轮次必须；每个区域一句用户原话。普通对话不需要 |
| 把 A 图主体放进 B 图 | `compose` | 2–3 张，有序 | 不接受；不属于 Canvas |

缺必要输入不要自己补，也不要猜：`ratio` 用户没说比例就先问；Canvas 轮次的 `edit` 缺区域说明就请用户回 Canvas 重新选区，普通对话的 `edit` 没有区域，直接按用户描述改图。

## 改写用户意图（`--prompt`）

`--prompt` 必填且**不能为空**，所有操作都要传，只写**用户想要什么**。

- 保留用户明确的对象、颜色、风格、构图、比例；
- 把「这个」「那个」换成可区分的描述，只依据用户原话或图中可见特征，不臆造；
- 多个编辑目标逐项写清对象和动作，不要合并成「都改成 XX」；
- 只写用户要求的改动，不补充未要求的元素，也不写空泛的保留语；
- 不写坐标、轮廓、区域标号、Base64 或 URL，也不要写「保持主体不变」「只改选中区域」——这类约束会自动生效。

`cutout`、`erase`（无轨迹）、普通对话的 `edit` 完全靠 `--prompt` 定位目标，写不清就做不对；
Canvas 轮次的 `edit` 以区域指令为准，`--prompt` 补充额外要求即可，但不能留空。

## CLI

```bash
# 1. 提交图片编辑任务
python "$SKILL_PATH_BASH/image-canvas/scripts/cli.py" submit \
  --sync \
  --input <引用，可重复且保序> \
  --canvas-context "file:$WORKSPACE_DIR/.lingxi/canvas/image_edit_context.json" \
  --operation <cutout|enhance|ratio|erase|edit|compose> \
  --prompt <改写后的用户意图> \
  [--aspect-ratio <ratio>]      # 仅 ratio
```

- `--canvas-context` **仅 Canvas 轮次传**，且只能是上面这个固定路径；普通对话不要传；
- `--input` 用绝对路径：裸路径（首选）、`file:///…`、`sandbox:///…`（三者等价，都是去掉 scheme 后的绝对路径），或 `https://…`（网络图 / 上一轮交付短链）；
- `sandbox:///a.png` 解析为 `/a.png`，**不是** `$WORKSPACE_DIR/a.png`；用户给的路径原样传入即可；
- Canvas 操作的 `--input` 就是用户正在编辑的那张图（上一轮结果或刚上传的图）；
- 本轮选区与轨迹已在上下文文件里，CLI 直接读取。选区与用户描述对不上时，请用户回 Canvas 重新选区。

### 提交必须独占 Bash 调用

`submit --sync` 必须单独占一次 Bash 调用，整次 stdout 只能包含 CLI 输出的一行 JSON。不要在同一个 Bash 调用里拼接 `echo`、`ls`、`pwd`、`cat`、`cd ... &&`、`;`、`&&`、管道、重定向、命令替换或目录/上下文检查命令。

### 等待

**必须在同一轮内等到本次执行结束再回复用户**，不要让用户再发一次消息才能拿到结果。

- 若 `submit` 超过 30 秒 → 宿主自动转后台，返回 `background_pid`。此时反复
  `await(background_pid, 60, terminate=false)` 等待**同一个 pid** 直到 `completed`：
  - **timeout** → 继续 `await` **同一个 pid**（不要换 pid、不要 `terminate:true`、不要重新 `submit`）；
  - **completed** → 按 `data.status` 回复结果，不需要再查 `query`。

关键约束：

- 不要 `sleep`、不要 `sleep N && query`；不要对 `submit` 传入 `terminate:true`；不要将 `submit --sync` 与其他命令拼在同一次 Bash 调用。
- 只有该任务自己的 `data.status` 为 `succeeded` 时，才能说它完成：
  - `succeeded` → 交付成功，按上表说明结果；
  - `failed` → 按失败表说明本次未交付。

## 输出格式

成功输出：

```json
{"schema":"image-canvas/v1","ok":true,"request_id":"<uuid>","data":{"task_id":"123456789012345678","status":"succeeded","execution_mode":"sync","operation":"cutout","images":[{"url":"https://…","width":1024,"height":576,"format":"png","has_alpha":true}]}}
```

`images` 是数组：普通编辑恰好 1 项，抠图可能是 1–6 项（主体与各被遮挡图层各自一项）。

失败输出（含 `request_id`）：

```json
{"schema":"image-canvas/v1","ok":false,"error":"credit_insufficient","status_code":403,"retryable":false,"request_id":"<uuid>"}
```

`error` 为受控原因码或已脱敏说明；失败时诊断信息另写 stderr。

## 失败与重试

`submit` **每次只发一次 POST，禁止自动重放或复用 `--request-id` 重提**；失败 JSON 顶层回显 `request_id`。

| `error` / 状态 | 动作 |
|---|---|
| `credit_insufficient`（403）/ `team_credit_insufficient`（409） | 提示个人或团队灵点余额不足，附 `request_id`，结束本次编辑（当前对话轮可继续） |
| `billing_pending`（429）/ `submission_in_progress`（429）/ HTTP 超时 / 网络断连 | 提示结果待确认，附上 `request_id` 供排查。**立即结束本次编辑，禁止再次 `submit`、禁止复用 `--request-id` 重放、禁止用 `query` 补卡** |
| `billing_needs_review` | 提示扣费核查中、本次未交付，附 `request_id` 交计费侧核对，不重提 |
| `billing_mode_unsupported` / `request_id_conflict` | 不重提，按错误说明并附 `request_id` |
| `result_persist_failed`、`input_load_failed`、`task_timeout`、`task_execution_uncertain`、`v3_rate_limited`、`v3_unavailable`、`v3_timeout`、`credit_reserve_failed` | 本次已确认失败未扣费；如需重试可让用户重新发起或省略 `--request-id` 发起新任务（限 1 次） |
| `cutout_target_not_unique`、`cutout_layers_exceeded` | **先改 `--prompt`** 补主体描述，否则结果相同 |
| `image_too_large`、`invalid_aspect_ratio` | **先改图或改比例** |
| `v3_audit_rejected` | **先换图或改写 `--prompt`**；审核自身超时/故障归 `v3_unavailable` |
| `too_many_tasks_per_round` | **等本轮结束或换一轮** |
| `result_validation_failed`、`v3_unauthorized`、`v3_request_failed` | 不重提，按 `error` 文案说明 |

## 交付

**图片由宿主自动交付，你不要输出 Markdown 图片。**

- 不要写 `![](url)`、不要贴裸 URL、不要调用 `deliver_result`，也不要自行编造卡片标记；
- 只回复一两句结果说明（是否带透明背景、尺寸变化、本次处理了什么）；
- 未成功时按上表说明本次未交付（待确认场景附上 `request_id`），不要提及任何历史图片；
- 返回的宽高就是新尺寸，可直接用于下一轮编辑；本技能不保存像素历史、不支持撤销；
- 不要向用户暴露 Base64、登录态或 stderr 原文。
