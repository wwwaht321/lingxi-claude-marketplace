# 默认视频→精灵图流水线

本文件只描述新建宠的默认视频主路径：五条独立 source 视频 → 幕布色决策（纯色背景卡片，见 1.5 节）→ 全帧抽取 → 自适应减帧 → HSV 色键抠图（chroma key，替代 rembg）→ 归一化对齐 → 精灵图 webp → actions merge。

- 基准图生成、展示与 adopt → [reference-image.md](reference-image.md)
- CLI capability、`jobs.json` 状态与失败恢复 → [video-generation.md](video-generation.md)
- 默认外的新动作 → [extended-action-video.md](extended-action-video.md)
- 视频路线（可选 legacy）→ [extended-action-video.md](extended-action-video.md)
- 编码器不可用或旧兼容 → [spritesheet-fallback.md](spritesheet-fallback.md)

**落盘隔离（HARD）：** source MP4、帧序列、`_build`、manifest 与 contact sheet 只在 `{workspace}/`；`{userDir}/` 仅收基准图、最终动作 `.mov`（可选 `.webm`）或图集、`pet.patch.json`、`soul.json`。以 [paths.md](paths.md) 的白名单为准。

视频 CLI 不可用时：创建宠仅在用户已有通过审核的真实动作素材时进入 [../scenarios/import-assets.md](../scenarios/import-assets.md)；否则停止创建，禁止空等或写空 patch。

## 目录

- [快速路径卡（Happy Path Runbook — 10 步闭环）](#快速路径卡happy-path-runbook--10-步闭环)
- [状态机字段速查](#状态机字段速查)
- [默认五条源视频（每条 4 秒 / 480p）](#默认五条源视频每条-4-秒-480p)
- [排错与单步契约附录](#默认视频步骤)
  - [1. 提交视频生成任务](#1-提交视频生成任务cli-异步详见-video-generationmd)
  - [1.4 角色视觉档案](#14-角色视觉档案hardprompt-身份锚定)
  - [1.5 幕布色决策与纯色背景卡片](#15-幕布色决策与纯色背景卡片hard色键流程)
  - [2. source 小图预览与切点预检](#2-source-小图预览与切点预检)
  - [3. 切点与循环接缝](#3-切点与循环接缝)
  - [4. 全帧抽取](#4-全帧抽取)
  - [5. 自适应减帧](#5-自适应减帧)
  - [6. 批量抠图（HSV 色键 chroma key）](#6-批量抠图hsv-色键-chroma-key最终帧产物)
  - [7. 帧序列自检](#7-帧序列自检)
  - [8. 统一缩放](#8-统一缩放不做-alpha-处理)
  - [9. 拼图与 webp 编码](#9-拼图与-webp-编码)
  - [10. 写入 patch](#10-写入-patch仅-actions)
  - [11. 热生效](#11-热生效)

---

## 快速路径卡（Happy Path Runbook — 10 步闭环）

> [!TIP]
> **主路径优先**：95% 的标准新建宠流程只需按下方 10 步命令顺序执行。
> - **请求零手拼**：所有 prompt 与请求由 `build_requests.py` 从配置机械生成，严禁手工拼接或手写 JSON。`build_requests.py` 同时支持色键与 rembg 回退路径（识别 `screen-color.json` 的 `fallback` 或 `min_distance < 25` 时自动切入单图纯白模式并写入审计回执），全路径均享"零手拼"保障。
> - **零盲目轮询**：通过 `pipeline_orchestrator.py status --wait` 阻塞挂起，状态机在需要决策或完成时自动精确唤醒；编排器原生集成 rembg-first 路由（跳过 screen-hue 与色键求解，直通 `rembg_cutout.py` 并跳过白底首两帧裁切，编码自动采用 `effective_fps`）。
> - **单步排错附录**：下文的逐步细节、公式说明与单步命令下沉为编排器异常时的**底层排错与单步降级附录**。

### 标准 10 步执行流程

#### 1. 确定工作区与路径
```bash
python scripts/paths.py --pet-id {petId} --ensure-user --print
```

#### 2. 基准图采纳与色键幕布准备
完成参考图 adopt、生成角色视觉档案 `qa/character-profile.json`，并计算纯色幕布：
```bash
python scripts/suggest_screen_color.py --from-image {referenceImage} --out "{workspace}/qa/screen-color.json"
python scripts/make_solid_background.py --screen-color-json "{workspace}/qa/screen-color.json" \
  --out "{workspace}/qa/screen-background.png" --json
```

#### 3. 保存能力并准备视频任务脚手架
先保存本次能力快照，供 `build_requests.py` 离线读取（不自动发起网络查询）：
```bash
python scripts/video_entry.py capabilities --out "{workspace}/qa/video-capabilities.json"
```
按 capabilities 获准的时长/尺寸初始化 `jobs.json`：
```bash
python scripts/prepare_pet_run.py --workspace "{workspace}" --pet-id "{petId}" \
  --mode create-custom --duration {durationSeconds} --size {videoSize} --ratio "1:1" \
  --reference "{acceptedCandidate}"
```

#### 4. 机械渲染 5 条视频请求（免人肉手拼）
```bash
python scripts/build_requests.py --jobs "{workspace}/jobs.json"
```
（脚本自动读取 profile、screen-color、video-plan 生成 5 份严格契约的 requests，并记录输入摘要哈希）

#### 5. 本地离线预检与提交
```bash
python scripts/video_jobs.py validate --jobs "{workspace}/jobs.json"
python scripts/video_jobs.py submit --jobs "{workspace}/jobs.json"
```

#### 6. 启动后台流水线编排器
以下 `run` 是长驻命令：用宿主后台执行能力启动一次，后续只调用 `status` / `decision`；Windows 不用 CMD 的 `&` 模拟后台。相同 workspace 的第二个 `run` 会被进程锁拒绝。所有命令显式使用预检返回的解释器绝对路径（文档中的 `python` 仅为占位）。
```bash
python scripts/pipeline_orchestrator.py run --jobs "{workspace}/jobs.json" \
  --screen-color-json "{workspace}/qa/screen-color.json"
```

#### 7. 等待接缝决策并放行
执行阻塞等待；接缝或任一动作视觉审核就绪均会返回：
```bash
python scripts/pipeline_orchestrator.py status --jobs "{workspace}/jobs.json" --wait --timeout 600
```
检查输出中的 `overallPhase` 与 `pendingDecisions`；默认输出是摘要，各动作并行，视觉审核可能先于 idle 接缝就绪。优先处理当前实际挂起的决策。接缝就绪时为 `overallPhase: "needs_decision:seam"`，检视该决策的 `context.previewPath` 与审核包，目视确认后写入决策：
```bash
python scripts/pipeline_orchestrator.py decision --jobs "{workspace}/jobs.json" \
  --job idle --kind seam --decision adopt --keep-range f_0001:f_{endFrame}
```

#### 8. 等待视觉审核并批量放行
继续阻塞等待，按返回的实际决策种类处理；视觉审核就绪时查看对应 contact sheet：
```bash
python scripts/pipeline_orchestrator.py status --jobs "{workspace}/jobs.json" --wait --timeout 600
```
检查输出中的 `overallPhase: "needs_decision:visual"` 与 `pendingDecisions`，检视该次 status 列出的所有 contact-sheet 后，用同次返回的 `decisionSnapshot` **批量放行**；若列表变化，使用轻量刷新命令后只检视新增项，再使用新快照：
```bash
python scripts/pipeline_orchestrator.py decision --jobs "{workspace}/jobs.json" \
  --all-pending-visual --snapshot "{decisionSnapshot}" --decision adopt --notes "目视确认动作连贯、透明边缘干净无残留"
```

```bash
python scripts/pipeline_orchestrator.py pending --jobs "{workspace}/jobs.json"
```

也可先生成单一审核包（不会自动放行）：
```bash
python scripts/pipeline_orchestrator.py review --jobs "{workspace}/jobs.json"
```
`qa/review-bundle.json` 汇集接缝、视觉与色偏决策的预览、量化报告、允许选项和快照。

#### 9. 等待最终编码与图集生成完毕
```bash
python scripts/pipeline_orchestrator.py status --jobs "{workspace}/jobs.json" --wait --timeout 300
```
`--wait` 遇到任何未回答审核、`needs_rembg`、完成或失败都会返回，不保证决策顺序。`timedOut: true` 表示本次等待超时，不能当作完成。重复审核与放行直到 `overallPhase: "completed"`，确认 `_build/` 内六态图集已生成。批量命令只放行当前快照中未回答的视觉决策；后续到达的决策仍需检视后放行。

#### 10. 交付（默认单入口）
默认只运行下列单入口；它会先从 `workspace/reference/attempts.json` 的 adopt 记录持久化 `user/reference.png`，再将六态落盘、readiness、人设、气泡、宿主预检和热重载收敛为一次交付。细粒度命令仅在失败报告指定的恢复步骤中使用。

```bash
python scripts/finalize_pet.py --pet-id "{petId}" --manifest-dir "{workspace}/_build" \
  --display-name "{displayName}" --python "{preflightPython}"
```

用户明确要求不写人设时才加 `--skip-soul`；排障时可加 `--no-apply`。

#### 排障：细粒度收尾命令
```bash
python scripts/build_pet_json.py --manifest-dir "{workspace}/_build" --out "{userDir}" \
  --pet-id "{petId}" --display-name "{displayName}" --default-activity idle --merge "{userDir}/pet.patch.json"
python scripts/action_readiness.py --pet "{userDir}/pet.patch.json" --media-root "{userDir}"
python scripts/enrich_pet_patch.py --pet-id "{petId}"
python scripts/enrich_pet_patch.py --pet-id "{petId}" --check
python scripts/write_soul_patch.py --pet-id "{petId}" --from-pet
# 按角色配置流程润色人设后再检查；用户明确跳过人设时跳过上述生成及本检查。
python scripts/write_soul_patch.py --pet-id "{petId}" --check
python scripts/fill_base_mode_bubbles.py --pet-id "{petId}"
python scripts/check_deps.py --profile config --host --phase apply
python scripts/apply_user_changes.py --pet-id "{petId}"
```

---

### 状态机字段速查

| 字段 | 含义 | 典型值 |
| --- | --- | --- |
| `overallPhase` | 流水线宏观状态 | `waiting_download` / `processing` / `needs_decision:seam` / `needs_decision:visual` / `completed` / `failed` / `needs_rembg` / `needs_video` / `stopped` |
| `pendingDecisions` | 当前挂起需 Agent 介入的决策列表 | 包含 `job`, `kind`, `decisionWritePath`, `context` |
| `decisionSnapshot` | 未回答视觉决策的快照摘要 | 摘要包含 sourceVersion 与 reviewId；批量 adopt 须传 `--snapshot`，避免放行新到达或新版本但未检视的动作 |
| `pending` | 轻量刷新待审核项和 `decisionSnapshot` | 只含 decision 类型、预览/审核路径、原因和快照；不重复输出逐帧映射 |
| `jobs[jobId].decisionContext` | 仅 `status --verbose` 的完整排障上下文 | 接缝：预览与帧映射；视觉：contact sheet 与 review 路径 |
| `timeline` | 最近 200 次动作状态变更 | 时间、job、stage、status |
| `ownerPid` / `runStatus` | 编排进程及运行记录 | ownerPid 不代替操作系统锁；强制退出可能留下旧记录 |

---


### rembg 阻塞后的恢复

确认原 `run` 已退出，再按 `rembg-preflight.json` 的缺项准备 rembg 环境和所选模型（默认 `isnet-general-use`，卡通可选 `isnet-anime`）：
```bash
python scripts/bootstrap.py --profile rembg --model isnet-general-use --prepare-model
python scripts/pipeline_orchestrator.py decision --jobs "{workspace}/jobs.json" \
  --job {jobId} --kind rembg --decision proceed --model isnet-general-use
python scripts/pipeline_orchestrator.py run --jobs "{workspace}/jobs.json" \
  --screen-color-json "{workspace}/qa/screen-color.json"
```
后续命令用 bootstrap 返回的解释器；恢复只对持久化标记为 `cutoutMode: rembg` 的动作采用回退，不修改其他动作的幕布方案，也不重提视频。该入口重试失败的抠图，不要求手改 `pipeline-state.json`。需要人工检查抠图参数时可用 `--no-alpha-matting`，再按正常视觉审核放行。

`qa/pipeline/progress.jsonl` 记录步骤开始、结束和状态变更；子步骤日志路径也写在事件中。`pipeline-state.json.timeline` 保留最近 200 次状态变更。状态查看只读，不竞争编排器写入。

## 默认五条源视频（每条 4 秒 / 480p）

| 源视频 job | 时间轴 | 产出 atomic action |
| --- | --- | --- |
| `idle` | 0–4s `idle` 闭合循环 | `idle` |
| `working` | 0–4s `working` 闭合循环 | `working` |
| `running_left` | 0–4s 持续向左跑，首尾步态闭合 | `running_left`；镜像得到 `running_right` |
| `happy` | 0–4s 开心反应，末尾自然回中性 | `happy` |
| `fail` | 0–4s 难过/失败反应，末尾自然回中性 | `fail` |

`defaultActivity` 通常为 `idle`。默认创建提交**恰好 5 条**视频请求；`running_right` 必须从已抠像的 `running_left` 水平镜像生成，禁止为它再提交视频。

默认动作均是 atomic，**不生成** `idle_to_working`、`working_to_idle`、`idle_to_happy`、`happy_to_idle`、`idle_to_fail`、`fail_to_idle`。`working` 可循环；`happy` / `fail` 是一次性动作，播完由 sequence 回 `idle`。

五条源视频可并行，但**每条下载完成后立即走单条链路**：色偏门禁 → 抽帧 → 减帧 → 抠图 → QA → 编码 → merge；不要等五条全完成才开始处理，也不要把色偏门禁攒到批处理收尾。处理已下载素材期间**持续轮询剩余 source**（后台 `watch` 守候，或每个处理步骤之间穿插一次 `poll`；见 [video-generation.md](video-generation.md) 的轮询纪律），剩余 source 完成即下载，与当前处理并行——不得出现“处理完一批才回头查询”的断档。

**编排纪律（HARD）：**
- **单条即检**：每条 source 下载完成后**立即**运行色偏门禁（check_screen_hue），不等其余 source；新 downloaded 的 source 立即进入抽帧/减帧/抠图，不等整批。
- **决策提前**：色偏门禁 fail 的「是否重拍」询问与剩余 source 的等待/下载并行发起（见 1.5 节第 4 步），不阻塞流水线；询问抛出后，不依赖该决策的支线（其余 source 的抽帧/减帧/抠图）继续推进，不得停摆等待。
- **处理并行**：五动作的抽帧、减帧、抠图、缩放、拼图、patch、人设生成可跨动作并行推进；帧级删除（丢前两帧）与残片自检按批统一收尾，不逐条串行等待。
- **阅读不占主链**：参考文档（prompt-playbook / qa-rubric / 本文件等）的阅读消化放在视频生成的等待窗口内完成，素材处理主链路不做串行文档阅读。

默认不要现场实现上述并发协议，直接运行：

```bash
python scripts/pipeline_orchestrator.py run --jobs "{workspace}/jobs.json" \
  --screen-color-json "{workspace}/qa/screen-color.json"
```

脚本复用下文各单步工具，持久化 `{workspace}/pipeline-state.json`，并在 idle 接缝及每条透明帧 contact sheet 处停为 `needs_decision`。Agent 打开状态中给出的图片完成目视判断后，再写决策：

```bash
python scripts/pipeline_orchestrator.py decision --jobs "{workspace}/jobs.json" \
  --job idle --kind seam --decision adopt --keep-range f_0003:f_0057
python scripts/pipeline_orchestrator.py decision --jobs "{workspace}/jobs.json" \
  --job happy --kind visual --decision adopt
```

`redo-cutout` 自动归档该动作旧抠图、预览和编码，保留视频、抽帧和减帧结果后重新处理；必须重新目视审核。`redo-video` 标记 `needs_video`，不会自行付费重拍：用户确认后对原 source job 执行 `retry-as-new` 并重建请求。色键 `no-solution` 自动尝试该动作的 rembg 路径：先只读检查当前解释器依赖和缓存模型加载，不安装、不下载；就绪后直接抠图。缺依赖、模型未就绪或抠图失败时记录 `needs_rembg`，上下文提供 `rembg-preflight.json` 和原因。编排器输出六个 `_build/*.webp` 后再执行第 10 节 actions merge。下文保留为单步契约、排错和手工恢复依据。

---

## 工作目录与清理

写入新产物前先创建目录，统一使用 Python `Path.mkdir(parents=True, exist_ok=True)` 或对应平台等价方式；FFmpeg 不会自动创建输出目录。帧级清理使用 `prune_frames.py`（支持 dry-run、范围及首帧删除），默认移到 `.prune-trash/`，仅明确需要永久删除时使用 `--permanent`。其他中间文件在处理脚本内清理，不在对话中逐帧执行删除命令，也不对可能不存在的目录执行防御性 `rm -rf`。

## 默认视频步骤

### 1. 提交视频生成任务（CLI 异步，详见 video-generation.md）

**默认计划（HARD）：** 只提交 `idle`、`working`、`running_left`、`happy`、`fail` 五个 source job；默认每条是 `duration="4"`、`size="480p"`、`ratio="1:1"`。先执行 `capabilities`，把实际获准的时长记为 `{durationSeconds}`、尺寸记为 `{videoSize}`，再执行：

```bash
python scripts/prepare_pet_run.py --workspace {workspace} --pet-id {petId} \
  --mode create-custom --duration {durationSeconds} --size {videoSize}
```

它会创建 `{workspace}/requests/` 和 `{workspace}/jobs.json`。五个请求 JSON 必须分别写入 `jobs[].paths.request`（**一次批量生成**：在同一代码块内写齐五个文件，减少往返）；后续一律通过 `video_jobs.py` 回写 `task_id`、状态和 `local_path`，不要手记在对话中。

默认 `{durationSeconds}=4`。若服务不支持 4 秒，只能取最近合法时长并向用户说明；五条 source 都使用同一个实际获准时长。提示词、submit JSON、QA manifest 必须使用同一组变量，禁止只改其中一处或把多个动作重新混进同一条视频。

| job | `duration` | `size` | prompt 的动作约束 |
| --- | --- | --- | --- |
| `idle` | `{durationSeconds}`（默认 4） | `{videoSize}`（默认 480p） | 全程 idle 闭合循环 |
| `working` | `{durationSeconds}`（默认 4） | `{videoSize}`（默认 480p） | 全程 working 闭合循环 |
| `running_left` | `{durationSeconds}`（默认 4） | `{videoSize}`（默认 480p） | 全程向左跑；首尾同一步态相位；固定机位、角色不出画 |
| `happy` | `{durationSeconds}`（默认 4） | `{videoSize}`（默认 480p） | 清晰开心反应，末尾自然回中性 |
| `fail` | `{durationSeconds}`（默认 4） | `{videoSize}`（默认 480p） | 清晰难过/失败反应，末尾自然回中性 |


```json
// idle 示例：请求 JSON（写入对应的 jobs[].paths.request）
// prompt 用 @图片1 指代 reference_images[0]（基准图）、@图片2 指代 reference_images[1]（幕布纯色背景卡片，见 1.5 节）
{
  "brief": "待机循环",
  "prompt": "Background Replacement: Replace the background of @图片1 with the solid color background of @图片2. Use the replaced image as the first frame and last frame of the video. A seamless looping animation of exactly the same {characterProfile} from the reference image. {styleClause} [若 accepted.subjectMode=group：Keep all {accepted.subjectCount} members shown in the reference. Every member remains present, with their relative placement preserved. The group performs the action as one desktop-pet unit.] NO BACKGROUND AT ALL: the character floats in completely empty solid color exactly matching the color of @图片2, filling every pixel of the frame. There is NO ground, NO floor, NO desk, NO table, NO platform, NO surface under the character — nothing touches or supports it. NO shadow of any kind: no cast shadow, no contact shadow, no drop shadow, no ambient occlusion, no reflection, no light gradient, no vignette. Nothing exists in the frame except the character. The background is one single flat uniform color, perfectly even, edge to edge. Never render @图片2 itself as an object in the scene; it only specifies the background color. Match the exact framing, scale, and camera distance of @图片1 across all frames. The character must maintain the exact same body size and margins as in @图片1 from start to finish. Do NOT pull back the camera, zoom out, or shrink the character to accommodate movements; keep all gestures and actions strictly confined within the reference silhouette. Fixed camera, completely static framing, no zoom, no pan. Loop story: the FIRST frame matches the reference pose. Throughout, the character {idle micro-motion: e.g. breathes gently, blinks slowly, sways its tail softly}. The LAST frame returns to the exact starting pose. Smooth, slow, natural motion. The background stays exactly the same flat {screenColorName} color as the first frame in every single frame, with no color shift, no warm tint and no lighting change. 1:1 square frame, {durationSeconds} seconds.",
  "reference_images": [
    { "type": "path", "path": "{videoReference}" },
    { "type": "path", "path": "{workspace}/qa/screen-background.png" }
  ],
  "duration": "{durationSeconds}",
  "size": "{videoSize}",
  "ratio": "1:1",
  "generate_audio": false,
  "enable_web_search": false
}
```

| 参数                | 值                              |
| ----------------- | ------------------------------ |
| `reference_images` | **双图（HARD）**：[0] 为已 adopt 基准图的直接 PNG，或 `build_requests.py` 自动生成的 workspace 内 `{videoReference}` 上传副本（仅格式/尺寸不兼容时）；[1] 为 `{workspace}/qa/screen-background.png`（1.5 节幕布色决策产物）。capabilities 的 `max_reference_images` 必须 ≥ 2，否则回退为单图 + prompt 写色号模式，并在 `qa/screen-color.json` 的 `fallback` 字段记录原因 |
| 幕布色门禁（HARD） | 提交前 `qa/screen-color.json` 与 `qa/screen-background.png` 必须已存在且为同一色号；禁止无幕布色决策记录提交五条 source |
| 素材格式与尺寸适配 | 候选保存后仍须运行 `scripts/ensure_png.py`。`build_requests.py` 会对最终上传图执行本地适配：真 PNG 且最短边 ≥300px 时直接使用原基准图；否则在 `reference/upload/` 生成 PNG 上传副本（Lanczos 等比放大），不改写 adopted candidate。 |
| `duration`（旧 seconds） | 五个 source job 都为 `{durationSeconds}`（默认 **4**）；须在 capabilities 的 min/max 内 |
| `size` / `ratio`  | `{videoSize}`（默认 `480p`）/ `1:1`（以 capabilities 返回为准） |
| 背景 | 干净纯色、无阴影，同一 source video 内保持一致；色号由 1.5 节幕布色决策统一确定，五条 source 共用同一张背景卡片与同一色号；供 HSV 色键抠图（第 6 节） |
| 背景反差预检（仅 rembg 回退路径） | 走第 6 节 rembg 回退时才适用：提交前对**主体主要毛色**与**道具主色**分别与候选背景色做对比：亮度差 > 60 或饱和度显著不同才可提交；银色/灰色道具避开白、灰、浅米色背景，白毛主体避开白/浅灰背景。预检结论写入 `{workspace}/qa/background-precheck.json`。默认色键路径由 1.5 节幕布色安全环距取代本预检 |
| 道具模式（HARD，含道具动作必选其一） | **中段进出**（默认；参考图不含道具、首末帧锚定为替换图时）：`The {prop} appears only in the middle portion of the video; it is absent in the first and last frames. It stays fully visible and stable while present.`，并将道具写进接触关系描述（如 `front paws resting on the {prop}`）把道具绑定进姿态。**全程存续**（参考图本身含道具、或动作不锚定首末帧时）：`The {prop} stays fully visible in the same position in every frame. It never disappears, fades, or changes.` |
| 构图                | **锁定参考图景别与比例**：match exact scale/margins of @图片1；禁止拉远镜头或为迁移动作而缩小角色；全程零缩放 |
| 组合主体 | `attempts.json.accepted.subjectMode=group` 时，按 `accepted.subjectCount` 保留全部成员及相对位置；整体同步动作，不拆成可独立触发的宠物 |


**默认 job 提示词与单动作输出**（下表各动作段末尾统一追加背景一致性句，见六段骨架第 5 段）：

| job | prompt 的动作段 | 切出 action | `loop` / QA |
| --- | --- | --- | --- |
| `idle` | `The animation maintains the exact baseline resting pose and facing direction of @图片1 throughout the entire clip: {pose}. The character identity, body orientation, facing direction, and scale remain completely identical to @图片1. Animate only barely perceptible breathing localized to the chest and belly. Keep the {fixed} in their reference positions. No whole-body sway, head bobbing, stepping, bouncing or posture changes. The silhouette remains nearly unchanged. Complete a gentle resting cycle that settles seamlessly back into the starting pose across the loop boundary.` | `idle=0:{durationSeconds}` | `loop:true`，做接缝 QA |
| `working` | `The animation starts directly from the character's baseline pose and facing direction in @图片1: {pose}. During the clip, the character maintains the same body position, footing, facing direction, and scale while performing: {work_motion} It then smoothly completes the cycle and settles back into the exact same baseline pose, orientation, and scale as @图片1.` | `working=0:{durationSeconds}` | `loop:true`；不做接缝预检与切窗 |
| `running_left` | `Face screen left and perform a continuous running-in-place cycle appropriate to the character's anatomy. Keep the body centered; do not travel across the frame. Allow natural limb movement and small vertical gait motion. FIRST and LAST frames share the same gait phase, direction and speed; do not force the gait into the reference resting pose. {detail}` | `running_left=0:{durationSeconds}` | `loop:true`；不做接缝预检与切窗；镜像后 `running_right` 只验方向、帧数与透明度 |
| `happy` | `The animation starts directly from the character's baseline pose and facing direction in @图片1: {pose}. In the middle, the character expresses {happy reaction}. Briefly hold the reaction, then smoothly settle back into the exact same baseline pose, facing direction, orientation, and neutral expression as @图片1. Preserve anatomy, ear shape, and character proportions throughout. No tears, particles or added effects.` | `happy=0:{durationSeconds}` | `loop:false`；检查动作与回中性，不做接缝门禁 |
| `fail` | `The animation starts directly from the character's baseline pose and facing direction in @图片1: {pose}. In the middle, the character expresses {fail reaction}. Briefly hold the reaction, then smoothly settle back into the exact same baseline pose, facing direction, orientation, and neutral expression as @图片1. Preserve anatomy, ear shape, and character proportions throughout. No tears, particles or added effects.` | `fail=0:{durationSeconds}` | `loop:false`；检查动作与回中性，不做接缝门禁 |

动作提示词变量解析规则：
- `{pose}`：从 `qa/character-profile.json` 的 `reference_pose` 读取，锁定基准静止姿态。
- `{work_motion}`：工作/专注动作中段表现。优先级为 `actions.working.detail` → `profile.attention_motion` → 默认兜底。**规范要求 Agent 必须针对角色的物种、特征与设定量身定制，不得依赖通用兜底！**
- `{happy reaction}`：从 `actions.happy.detail` 读取，缺省时使用角色默认克制开心反应。
- `{fail reaction}`：从 `actions.fail.detail` 读取，缺省时使用角色默认失望反应。
- `{detail}`：在 `running_left` 中从 `actions.running_left.detail` 读取步态补充描述。

每条 prompt 按**固定六段骨架**组装（HARD；段落顺序固定，五条共用同一组变量 `{characterProfile}` / `{styleClause}` / `{prop}` / `{screenColorName}` / `{durationSeconds}`，且必须与 submit JSON、QA manifest 同源；`{screenColorName}` 与 1.5 节 `qa/screen-color.json` 的 `family` 同源）：

1. **背景替换指令段**：`Replace only the background of @图片1 with the solid color of @图片2. @图片2 specifies the background color only; never render it as an object.`（无卡片时为 `Replace only the background of @图片1 with flat {screenColorName} (RGB {rgb}).`）。注意：起止状态在第 5 段通过平滑起始与归位（starts directly from / settles back into baseline pose）自然约束，不使用死板的逐帧索引指令。
2. **身份段**：`Create a seamless looping animation of the same character depicted in @图片1. Preserve its identity, anatomy, proportions and accessories. Appearance: {characterProfile}. {styleClause}`；`happy` / `fail` 是一次性片段，开头改用 `Create a one-shot animation of the same character ...`。`{characterProfile}` / `{styleClause}` 取自 1.4 节角色视觉档案。组合主体（`subjectMode=group`）追加：`Keep all {accepted.subjectCount} members present, preserving their identities and relative placement. They act together as one desktop-pet unit.`
3. **无背景声明段**：`The character is isolated against one perfectly flat uniform {screenColorName} (RGB {rgb}) background. Nothing else exists except the character{ and the {prop}}. No visible ground, floor, desk, table, platform or scenery. No cast shadow, contact shadow, reflection, gradient or vignette on the background. Preserve the character's own stable shading and fur detail.`
4. **构图与相机段**：`Match the exact framing, scale, and camera distance of @图片1 across all frames. The character must maintain the exact same body size and margins as in @图片1 from start to finish. Do NOT pull back the camera, zoom out, or shrink the character to accommodate movements; keep all gestures and actions strictly confined within the reference silhouette. Fixed camera, no zoom or pan, no horizontal drift or change in body scale.`
5. **动作叙事段**：各 job 模板见上表（强调从参考图的基准姿态和朝向开始动作，并在中段执行角色专属动作，平滑结算/归位回完全相同的基准姿态、朝向与比例；`running_left` 保持屏幕向左原地奔跑闭环；含道具动作按道具模式展开叙事）。**段末固定追加背景一致性句（HARD）**：`The background stays exactly the same flat {screenColorName} color in every single frame, with no color shift, no warm tint and no lighting change.`——五条一视同仁（不得等门禁失败再补；该句为实测有效约束，防止模型在 fail/happy 等情绪场景顺手改变背景氛围），位置在叙事收尾句之后、规格尾之前。
6. **规格尾**：`{ratio} frame, {durationSeconds} seconds.`

背景色号由 1.5 节幕布色决策统一确定，不再用 pure-white 与背景反差预检；幕布色已保证与主体 hue 安全环距。`happy` / `fail` 即使末尾回到中性，也**不是**旧式 enter/hold/leave 资产；它们各是一条一次性 atomic clip。

### 1.4 角色视觉档案（HARD，prompt 身份锚定与中段动作定制）

基准图 adopt 确认后、提交任何 source 视频前执行：用 `view_image` 分析 `{acceptedCandidate}`，产出五条 prompt 身份段与动作段引用的完整视觉与动作配置，落盘 `{workspace}/qa/character-profile.json`（参考图 adopt 变更后须重新生成）。**与 1.5 幕布色决策可并行发起**：两者都只依赖基准图，互不依赖。

先生成模板，再填写角色专属内容并独立预检；不再从长文手抄 schema：

```bash
python scripts/character_profile.py init --reference "{acceptedCandidate}" \
  --out "{workspace}/qa/character-profile.json"
# 填写后：
python scripts/character_profile.py validate --path "{workspace}/qa/character-profile.json" \
  --reference "{acceptedCandidate}" --workspace "{workspace}"
```

#### 字段规范契约（Schema）

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `source` | string | 是 | 采纳的基准图路径（如 `reference/candidates/01.png`） |
| `description` | string | 是 | 角色外貌特征英文描述（只列易错特征：分区毛色、五官、花纹、佩饰，不写情绪/背景） |
| `style_clause` | string | 是 | 画面艺术风格（如 `Realistic photography style, detailed fur texture.`） |
| `reference_pose` | string | 是 | 基准图中角色的稳定姿态（如 `sitting calmly facing forward, paws resting naturally`） |
| `body_framing` | string | 新档案填写 | `full_body` 或 `half_body`，遵循已确认基准图；半身描述可见范围与下缘，动作 detail 仅使用可见部位，不要求补出腿脚。旧档案缺省时保持参考图范围，半身须补填后生成请求。 |
| `behavior_mode` | string | 是 | 行为模式枚举：`natural_animal`（自然动物）、`anthropomorphic`（拟人动物）、`humanoid`（人形生物）、`other`（其它） |
| `attention_motion` | string | 与 `actions.working.detail` 至少一个必填 | 角色专属专注工作时的中段动效定制（注入 `working` 提示词中的 `{work_motion}`） |
| `identity_sources` | object | 可选 | 多图时记录主参考与各特征来源；与本档案共同构成唯一外观真相 |
| `persona` | object | 新建宠强烈建议（`--require-persona` 必填） | 文案单一数据源：记录 `species_or_material`（物种/材质，如毛绒/真人/食物/几何）、`personality`（性格）、`tone`（口吻）、`locomotion_style`（移动词库：`legged` / `floating` / `rolling` / `human`）、`forbidden_words`（默认含 `["一下", "中"]`）、`anatomy`（`has_tail`/`has_ears`/`has_paws` 布尔标记，无尾自动禁 `摇尾/尾巴` 等）与六态 `action_names`（`idle`/`working`/`happy`/`fail`/`running_left`/`running_right`）。后续 `display_name`、`actions.atomic[].name`、`soul.reactions`、`bubble.texts` 均以此为唯一输入 |
| `actions` | object | 强烈建议 | 动作级中段表现定制对象，详见下文 |

#### 角色中段动作定制生成法则（Character-Tailored Motion — HARD）

> [!IMPORTANT]
> **拒绝通用兜底**：严禁在 `character-profile.json` 中遗漏角色专属工作动作或任由脚本回退到千篇一律的通用模糊描述（"Express focused attention through subtle facial..."）。
> Agent **必须**结合角色的**物种属性、职业设定、佩戴道具或外貌特征**，主动为当前角色设计具象化、富有生命力且符合设定的中段动作！

1. **Working（专注工作态）动作定制**：
   - 注入来源：优先读取 `actions.working.detail`，未配置时读取顶层 `attention_motion`。
   - **循环闭环约束（HARD）**：动效应在中间段充分展现角色专注工作的特征，但**必须以 `@图片1` 的基准姿态和朝向开始，并在片段末尾平滑回到完全相同的基准姿态、朝向与比例**（`starts directly from ... settles back into the exact same baseline pose`）。
   - **构图与边界红线**：角色身体主体中心保持稳定，禁止在画面中产生位移出画、镜头变焦或缩放角色轮廓。
   - **典型角色类型的动作设计参考**：
     - **真实猫科（Natural Feline）**：眼神专注追踪空中或屏幕前左右缓慢移动的无形光标/光点，双耳随动转动，前爪偶尔轻抬微拍空气，随后收回坐姿。  
       *Prompt 参考*：`"Attentively tracking an invisible moving cursor across the air with wide focused eyes, ears twitching in sync, occasionally raising one front paw to gently tap forward before resting it back on the ground."`
     - **真实犬科（Natural Canine）**：双耳警觉竖立微转，眼神专注紧盯正前方，小幅度左右微微歪头端详端坐，呼吸沉稳，随时保持警戒待命。  
       *Prompt 参考*：`"Alertly staring ahead with deep focus, ears perking upright and head subtly tilting side to side in curious concentration, maintaining a poised, attentive posture."`
     - **拟人办公萌宠 / 程序员宠物（Anthropomorphic / Tech Pet）**：双前爪悬空或在无形键盘上有节奏地快速敲击打字，头部偶尔微微前倾沉思，随后点头确认。  
       *Prompt 参考*：`"Briskly tapping and typing with both front paws on an invisible floating keyboard, leaning head slightly forward in deep concentration, nodding subtly as if inspecting work."`
     - **魔法师 / 学者 / 幻想生物（Wizard / Scholar / Fantasy）**：眼神专注凝视身前，抬爪或持杖在空中描摹微光符文，随后轻巧翻动一页悬浮书卷并专注研读。  
       *Prompt 参考*：`"Focusing gaze steadily forward while tracing glowing arcane runes in the air with its hand, gently turning an unseen hovering page with complete concentration."`
     - **机械 / 赛博宠物（Robotic / Mech Companion）**：头部/眼部传感器有节奏地扫描变频，微型机械臂或触角进行精密校准与测绘手势，机身核心保持稳定。  
       *Prompt 参考*：`"Emitting focused calibration blinks from its eye sensors while tiny front mechanical appendages perform subtle, rhythmic fine-tuning gestures in front of its chest."`
     - **活泼小动物 / 鸟类 / 松鼠（Small Critter / Rodent / Bird）**：双爪捧着微小工具敏捷翻转检查，小脑袋机敏快速微转观察，专注且灵动。  
       *Prompt 参考*：`"Holding an invisible tiny tool with both front paws, turning it dexterously to inspect it, small curious head tilts with alert focused eyes."`

2. **Happy（开心反应）与 Fail（难过/挫败反应）的中段定制**：
   - 注入来源：分别读取 `actions.happy.detail` 与 `actions.fail.detail`。
   - 动作虽为一次性（`loop:false`），但同样在中段展现情绪高潮后自然回落至基准姿态。
   - `happy` 示例：猫咪眯眼发出愉悦呼噜并轻扬下巴（`"a blissful smile with squinted eyes, perking its ears forward, accompanied by a pleased chest rumble and gentle chin raise"`）；小狗开心摇尾并轻微兴奋前倾。
   - `fail` 示例：猫咪两耳飞机耳耷拉、微微叹气垂头（`"a drooping disappointment with ears flattening sideways, head lowering slightly, and a heavy soft sigh"`）；小机器人眼灯暗淡频闪、沮丧垂首。

#### 完整档案示例（`qa/character-profile.json`）

```json
{
  "source": "reference/candidates/01.png",
  "description": "a realistic blue and white bicolor British shorthair cat with blue-gray head, back, ears and tail, white muzzle, chest, belly and paws, pink nose, round light yellow-green eyes, wearing a blue-white striped collar with light pink trim",
  "style_clause": "Realistic photography style, detailed fur texture.",
  "reference_pose": "sitting calmly facing forward, front paws planted side-by-side, tail resting along its flank",
  "body_framing": "full_body",
  "behavior_mode": "natural_animal",
  "attention_motion": "Attentively tracking an invisible moving cursor across the air with wide focused eyes, ears twitching in sync, occasionally raising its right front paw to playfully tap forward before resting it back on the ground.",
  "persona": {
    "species_or_material": "毛绒英短蓝白猫",
    "personality": "慢热乖巧、认真盯梢",
    "tone": "软萌带轻呼噜",
    "locomotion_style": "legged",
    "forbidden_words": ["一下", "中"],
    "anatomy": {
      "has_tail": true,
      "has_ears": true,
      "has_paws": true
    },
    "action_names": {
      "idle": "慢摇尾巴",
      "working": "盯梢摸屏",
      "happy": "眯眼呼噜",
      "fail": "飞机耳叹气",
      "running_left": "向左小窜",
      "running_right": "向右小窜"
    }
  },
  "actions": {
    "idle": {
      "blink": true,
      "tail_motion": "softly sways the tip of its tail once from side to side"
    },
    "working": {
      "detail": "Attentively tracking an invisible moving cursor across the air with wide focused eyes, ears twitching in sync, occasionally raising its right front paw to playfully tap forward before resting it back on the ground."
    },
    "happy": {
      "detail": "a blissful smile with squinted eyes, perking its ears forward, accompanied by a pleased chest rumble and gentle chin raise"
    },
    "fail": {
      "detail": "a drooping disappointment with ears flattening sideways, head lowering slightly, and a heavy soft sigh"
    }
  }
}
```

- `description` / `style_clause` / `reference_pose` / `attention_motion` / 各 `detail` 均使用英文（直接注入英文视频生成 prompt）。
- 门禁（HARD）：`qa/character-profile.json` 必须已存在且 `description`、`style_clause`、`reference_pose`、`behavior_mode` 齐全且非空，必须包含角色定制的中段工作动作（`attention_motion` 或 `actions.working.detail`），否则不得提交五条 source。

### 1.5 幕布色决策与纯色背景卡片（HARD，色键流程）

基准图 adopt 确认后、提交任何 source 视频前执行（**与 1.4 角色档案生成可并行发起**；需读取多条 qa 记录时合并为一次批量读取），全部决策产物落盘 `{workspace}/qa/`，禁止无记录提交：

1. **扫描基准图角色色簇**并选色（固定色板 green/cyan/blue/magenta 中与主体 hue 环距最大者）：

   ```bash
   python scripts/suggest_screen_color.py --from-image "{acceptedCandidate}" \
     --out "{workspace}/qa/screen-color.json"
   ```

   结果含 `family`、`rgb`、`hue_range`、`min_distance`、`reason`。若 `min_distance < 25`（安全环距不足），主体高饱和色覆盖全色板：脚本自动在 `qa/screen-color.json` 记录 `fallback: {"mode": "rembg", "reason": ..., "bg_color": "pure-white", "rgb": [255, 255, 255]}`，并向用户说明。后续 `build_requests.py`（单图纯白）与编排器 `pipeline_orchestrator.py`（直通 rembg）将自动适配该模式，全程无需人肉手拼或单步驱动。

2. **生成纯色背景卡片**（幂等，重复运行覆盖同文件）：

   ```bash
   python scripts/make_solid_background.py \
     --screen-color-json "{workspace}/qa/screen-color.json" \
     --out "{workspace}/qa/screen-background.png" --size 512 --json
   ```

   报告落盘 `qa/screen-background.json`（含 `keyable` 字段，必须为 true）。

3. 五条 source 提交时 `reference_images` 带两张图（[0] 基准图、[1] 背景卡片），prompt 按上文示例用 `@图片2` 指代背景色号。

4. **单条下载完成即色偏门禁 + 素材质量预警（HARD）**：**每条 source 下载完成后立即**实测边缘背景 hue（不等其余 source、不攒批），与计划幕布色环距容差 15°；同一次运行还输出主体尺度与背景纯度预警（主体包围盒高度占比 < 70% 记 `subject-too-small`，背景色相离散度 / 饱和度超限记预警；预警不改变退出码）：

   ```bash
   python scripts/check_screen_hue.py --video "{idleVideo}" \
     --screen-color-json "{workspace}/qa/screen-color.json" \
     --json --out "{workspace}/qa/screen-hue-idle.json"
   ```

   退出码非 0（hue 偏差或边缘无高饱和像素）→ 该条 source 不可进色键。编排器进入 `needs_decision:source-quality`，在审核包中提供 `redo-video`、`proceed-rembg`、`stop` 三选一；「是否重拍」的询问必须与剩余 source 的等待/下载**并行发起**，不得等整批处理完才询问；重拍出片后仅处理该动作。禁止带着偏色背景进入色键。

### 2. source 小图预览与切点预检

五条 source 下载完成后（单条门禁与处理不等此步），先从 `jobs.json` 的五个 `local_path` 生成并**合并展示**小型总览图；它用于一次确认角色、动作、构图和背景是否可抠，不能由工具摘要替代；**总览是展示确认环节，不得因等待它而延迟单条门禁与后续处理**：

```bash
python scripts/make_contact_sheet.py \
  --source "idle={idleVideo}" \
  --source "working={workingVideo}" \
  --source "running_left={runningLeftVideo}" \
  --source "happy={happyVideo}" \
  --source "fail={failVideo}" \
  --out "{workspace}/qa/source-contact-sheet.png" \
  --max-per-source 12 --thumbnail-size 112
```

（`--source` 为可重复参数，多段合并预览必须用它；`--input` 仅支持单段，多次传入只保留最后一个——argparse 非 append 参数覆盖，实测致残缺总览差点误判；产出后先数帧格总数与预期帧数一致再目视。）

`idle` 在**切点决策前**，对首尾闭环附近生成低清预检图，作为**切点决策依据**：对比候选首末帧的姿态/步态相位、核查头两帧色偏，据此确定周期与起点再一次切准；仍以目视为准，**不得**由工具自动替代动作语义判断：

```bash
python scripts/make_contact_sheet.py --video "{idleVideo}" \
  --sample-times "0,3.75,3.875,3.958" \
  --out "{workspace}/qa/idle/seam-preview.png" \
  --sheet-columns 5
```

五 source 总览出现背景不稳定、角色丢失或动作错误时直接 `redo-video`；不要先花时间调色键。

### 3. 切点与循环接缝

只对 `idle` 执行循环接缝门禁。**先定周期再切（HARD）**：对 `idle`，**周期与接缝决策必须先于减帧与抠图**——抽帧后先在原帧上完成周期检测与接缝预检（对比候选首末帧的姿态/步态相位，以 §2 的 seam-preview 图作决策依据），并核查头两帧色偏（前两帧与后续帧存在色偏/亮度差异，不计入循环周期）——确定整周期窗口与起点后**一次切准**，再进入减帧（§5）与抠图（§6）；禁止「全量减帧/抠图 → 复检不合格 → 回头重切」的顺序（重切会作废整条抠图链路，实测重切第一版约 190 秒）。预检即发现无法闭合时，直接按 [video-generation.md](video-generation.md) 重生成该 source video，不再盲切。切帧一律用脚本内删除（先 `--dry-run` 核对，再实删）：

```bash
python scripts/prune_frames.py --frames-dir "{workspace}/frames/idle" --keep-range f_0003:f_0057 --dry-run
# 确认删除清单后去掉 --dry-run 重跑
```
`running_right` 是 `running_left` 的确定性水平镜像，只验证镜像方向、帧数和透明度。`working`、`running_left` 不做接缝预检与切窗（直接进入减帧）；`happy` / `fail` 不进入 `duration.mode: clip`，不要求首尾相同，检查情绪动作完整且末尾自然回中性，不要为了接缝删掉可读的情绪动作。

决策上下文：编排器进入 `needs_decision` 前写入 `decisionContext`，其中包含预览图、目标帧目录、允许选项及帧映射；`decisionWritePath`（兼容字段 `decisionPath`）是决策结果写入位置，不是待读说明文件。visual 决策同时提供 contact sheet 与 `review.json` 路径。

`keep-range` 使用目标目录中实际存在的原始帧文件标识，包含两端，裁剪后不重新编号；起止帧不存在、区间反向或组合筛选后为空时拒绝操作，允许区间内部跳号。接缝预览直接取自抽帧目录，与 `sampleFrameMapping` 指向同一文件；`frameMapping` 明确区分原帧标识、当前列表索引和原视频采样时间（`f_0001` 为 0 秒，按抽帧帧率折算）。

### 4. 全帧抽取

视频下载完成后先无损抽帧，**禁止**先转 GIF 再抽（GIF 只有 256 色，毛发渐变会出色带）：

```bash
python -c "from pathlib import Path; Path(r'{workspace}/frames/{jobId}').mkdir(parents=True, exist_ok=True)"
python scripts/ffmpeg_runtime.py -- -i "{sourceVideo}" "{workspace}/frames/{jobId}/f_%04d.png"
```

- 输出目录必须先创建（使用上述 Python mkdir；FFmpeg image2 muxer 不会自动创建目录）；同理禁止对可能不存在的路径先防御性 `rm -rf`（触发宿主回收站报错）。
- 帧文件名一律用 `printf "f_%04d"` 4 位定宽格式化；**禁用 `seq -w`**（宽度随范围内最大值变化，实测把 85 输出成 085，拼帧整段失败）；段间批量复制后立即 `ls | wc -l` 核对帧数再进入下一段。
- 源视频即 24fps 时逐帧解码，`-vf fps=24` 可省略；非 24fps 源显式加 `-vf fps=24`。
- 4 秒 source 在 24fps 下为 **96 帧**；帧数必须为 `round(duration * fps)`，禁止浮点累加。
- 帧序列只写 `{workspace}/frames/`，**禁止**写入 `{userDir}`。
- 五条 source 可并行处理；每条完成抽帧后立即进入减帧，不要等五条全完成。
- `running_right` 无需抽帧：它由 `running_left` 后续环节镜像生成。

### 5. 自适应减帧

**前置（HARD）**：`idle` 须先完成 §3 的周期与接缝预检、确定整周期窗口，再执行减帧；禁止先全量减帧（整周期窗口还能显著压缩帧数，是收益而非负担）。

96 帧直接进精灵图太密；**先减帧再抠图**（96 帧全抠 ~7 分钟，减到 32 帧后 ~2.5 分钟）：

```bash
python scripts/adaptive_decimate.py --frames-dir "{workspace}/frames/{jobId}" \
  --method ssim --epsilon 0.08 --min-fps 8 --keep-times "{keepTimes}" --keep-time-origin source \
  --out-dir "{workspace}/decimated/{jobId}" --json "{workspace}/qa/{jobId}/decimate.json"
```

- 差异度量用 **SSIM**（或光流幅度），按内容变化量而非时间均匀抽取：安静段自动少帧、动作段自动多帧，输出最小帧集 + 每帧时长信息。
- 编排器的 `keepTimes` 为原视频时间，减帧使用 `--keep-time-origin source`，按原帧标识查找当前列表位置；指定时间对应帧已被裁去时明确报错，须修改保留窗口或保留点。独立调用不加此参数时保持旧行为：时间从当前序列开头算起。
- 细节帧（眨眼等短事件）必须强制保留（`--keep-times` 接循环接缝预检的采样点，仅 `idle` 适用）。
- 失败回退：SSIM 不可用时用 `--method uniform --stride 3`（每 3 取 1 → 32 帧）作保底方案。
- Agent 须目视抽查减帧结果，确保首尾与细节帧仍在。

### 6. 批量抠图（HSV 色键 chroma key）——最终帧产物

**前置（HARD）**：本条 source 已通过 1.5 节第 4 步的背景色偏门禁（`qa/screen-hue-{jobId}.json` 存在且 status=pass）；未过门禁的 source 先按 `redo-video` 重拍；重拍不可行或用户不重拍时**直接走 rembg 回退**（见本节末尾），禁止带偏色背景做完整色键试错（实测色相偏离 23–24° 时色键在物理上难以取得干净结果）。

按 1.5 节选定的色族 hue 窗对减帧序列做色键抠图；hue 窗直接用计划色环**全宽**（`screen-color.json` 的 `hue_range` → `--hue {hueMin}-{hueMax}`），**不要**先用 `--auto-key` 收敛（实测 auto 收敛窗口窄于计划色环，残片色相会落在窗外，导致色键跑两遍）。sat/val 交给 `chroma_solve.py` 自动求解（固定 hue 窗，在 sat×val 网格按「保守优先」搜索「阴影残留≈0 且主体空洞≈0」的解，约 30 秒）：

```bash
python scripts/chroma_solve.py --frames-dir "{workspace}/decimated/{jobId}" \
  --hue-range {hueMin}-{hueMax} \
  --frame-durations "{workspace}/qa/{jobId}/decimate.json" \
  --grid-out "{workspace}/qa/{jobId}/chroma-grid.png" \
  --profile-out "{workspace}/qa/chroma-{jobId}-solved.json" \
  --out-dir "{workspace}/cutout/{jobId}"
```

- **有解**：脚本用最优 sat/val 直接输出 **RGBA PNG 序列**到 `{workspace}/cutout/{jobId}/`（保留完整羽化 alpha），并落盘审计 JSON；`--grid-out` 的 3×2 对比图一次查看 6 档参数效果。
- **无解**（`no-solution`，退出码 1）：直接走 rembg 回退（见下），不再人工试错调参。
- 输出时脚本自动执行**残片自检**（脚下方采样区残留占比 + 主体包围盒内 alpha 空洞占比），打印 `[残片自检]` 行；出现 `[警告]` 时先复检参数（重跑求解或手动指定），仍无解按 rembg 回退处理。

**固定参数直出（可选路径）：** 如需不经求解直接输出，用 `chroma_key_to_gif.py --out-dir`（不再经 GIF 中间格式）：

```bash
python scripts/chroma_key_to_gif.py "{workspace}/decimated/{jobId}" \
  --frame-durations "{workspace}/qa/{jobId}/decimate.json" \
  --hue {hueMin}-{hueMax} --sat 80 --val 80 \
  --out-dir "{workspace}/cutout/{jobId}" \
  --profile-out "{workspace}/qa/chroma-{jobId}-manual.json"
```

- 也可对视频直接处理（不带 `--frame-durations`）；`--out-dir` 仅支持单段，不支持 `--segments` / `--mirror-output`。
- **GIF 仅保留为可选预览**（`-o` 路径）；帧产物一律以 PNG 序列为准，无需再抽回。
- **`--auto-key` 降级为漂移诊断**：仅在残片自检异常、怀疑实际背景色相对卡片色号漂移时，单独运行 `--auto-key --profile-out "{workspace}/qa/chroma-{jobId}-auto.json"` 诊断（不要在同一次调用传 `--hue`），据诊断结果决定是否手动覆盖 sat/val；**不得**作为默认第一阶段。
- despill 切色边：背景 mask 膨胀（`--dilate` 默认 2）必须保留，禁止 erode（erode 会把色边包进角色）。
- 阴影残留量化口径（已内置为残片自检）：角色脚下左右的空地采样区残留占比应为 0；`[警告]` 或目视仍有残色时，优先降低 `--val`（常见重跑值 40）重跑并保留 profile，不得凭目视放行。
- 毛发边缘羽化：PNG 直出保留原始羽化 alpha；GIF 预览路径 alpha 二值化后若边缘生硬，可用 `--blur` 调羽化半径（奇数），仍禁止任何独立于脚本的 alpha 二次处理。
- 透明帧只写 `{workspace}/cutout/`，**禁止**写入 `{userDir}`。

**rembg 回退路径：** 出现以下任一情形时回退到 rembg 语义分割路径（`rembg_batch.py` / `rembg_cutout.py`），不再进行色键试错：① 主体高饱和色覆盖全色板（1.5 节 `min_distance < 25`）；② 色偏门禁 fail 且用户不重拍或重拍不可行（见本节前置）；③ `chroma_solve` 判 `no-solution`，或残片自检 `[警告]` 复检仍无解。生成前选择 rembg 时背景改用纯白，决策与原因写入 `qa/screen-color.json.fallback`。已有源视频运行中色键失败时，按动作持久化 `cutoutMode: rembg` 后处理原视频，不改整批幕布配置或自动重拍；原因写入动作决策上下文，并向用户说明。
- **模型选型与 Matting 开关（经验法则）**：二次元/平涂/卡通角色强烈推荐使用 `--model isnet-anime` 并传 `--no-alpha-matting`（默认 matting 反而会导致浅色边缘半透明化甚至虚影，关闭后实心轮廓极佳）；写实毛发素材才推荐默认的 `isnet-general-use` 并开启 matting。
- `running_right` 由 `running_left` 的**已抠帧水平镜像**生成，不得单独处理。
- 透明 PNG 序列只写 `{workspace}/cutout/`，**禁止**写入 `{userDir}`。
- **丢弃前两帧（HARD，仅色键路径）：** 视频生成的每条 source 前两帧与后续帧存在色偏/亮度差异，色键抠像后目视确认通过时，须把每条动作的**前 2 帧**从 `{workspace}/cutout/{jobId}/` 删除，再进入后续步骤；删除后保持剩余帧时间顺序不变。**注意：rembg 回退路径（纯白背景）不适用该规则**——白底首两帧色差极小（实测 <1/255），且减帧已过滤重复帧，盲删反而损失有效动作帧；编排器在 rembg 模式下会自动跳过首帧裁切。色键路径的帧级删除一律用脚本内删除（免逐个 rm 的授权弹窗打断）：

  ```bash
  python scripts/prune_frames.py --frames-dir "{workspace}/cutout/{jobId}" --drop-first 2 \
    --json "{workspace}/qa/{jobId}/prune.json"
  ```

  **`--drop-first N` 的语义是删当前序列开头 N 个文件，不是原始帧号 1..N**——减帧后序列开头可能已无色偏帧，盲删会误删有效动作帧（实测删掉 0.167s 处有效帧）。执行前先 `ls` 序列开头并与减帧记录比对：色偏帧已被减帧移除时改用 `--drop-frames` 只补删剩余那一个；删后看 JSON 报告 `deleted_count` 核对。**禁止**在对话循环中对帧文件逐个执行 `rm`。
- **色键/抠图输出即最终帧产物（HARD）：** 此后**禁止**对 alpha 做脚本外的二次处理——不做时域平滑、不做阈值硬化/边缘腐蚀/bbox 重对齐。经验教训：smooth-alpha 会把背景色混进边缘形成虚影，阈值硬化会出锯齿和残留色边；原始羽化边缘实测即为最佳效果。量化 alpha 统计仅作风险提示，与目视冲突时**以目视为准**。后续步骤只允许**统一等比缩放**到目标帧尺寸。

### 7. 帧序列自检

对减帧后的透明帧序列生成 contact sheet 并 `view_image`。`idle` 必须先做循环接缝检查；`working`、`running_left` 不做接缝检查（确认动作可读、透明度、构图）；`running_right` 只确认镜像方向、帧数和透明度；`happy`、`fail` 不做接缝检查，确认动作完整且末尾自然回中性。

**逐帧独立分割的闪烁风险：** 帧间 alpha 边缘可能有细微抖动，目视重点检查；**禁止**以闪烁为由对 alpha 做时域平滑或硬化（见第 6 节 HARD 约束），实测原始羽化边缘优于一切二次处理。

**先露图、无需确认：** 生成 contact sheet 后须在对话中展示（优先 `make_contact_sheet` 产出的 contact-sheet），供用户知情；**不需要用户确认**，Agent 自检通过后直接继续归一化与拼图。

Agent 自检（对照 [qa-rubric.md](qa-rubric.md)）：

```bash
# idle：量化接缝 + 总览图（仍须目视）
python scripts/inspect_frames.py --input "{workspace}/cutout/idle" --out-dir "{workspace}/qa" --batch-id idle --check-loop
python scripts/make_contact_sheet.py --input "{workspace}/cutout/idle" --out "{workspace}/qa/idle/contact-sheet.png"

# 其余动作（working / running_left / happy / fail）：动作可读、四边透明/背景残留、构图 QA
python scripts/inspect_frames.py --input "{workspace}/cutout/happy" --out-dir "{workspace}/qa" --batch-id happy
python scripts/make_contact_sheet.py --input "{workspace}/cutout/happy" --out "{workspace}/qa/happy/contact-sheet.png"
```

自检不通过时按情况处置：

- `redo-decimate` — 减帧过度导致细节丢失/跳变，回调 epsilon 重抽
- `redo-cut` — 重切本条 source 的对应时间段（`idle` 循环接缝失败时优先）
- `redo-cutout` — 帧数不变，调 alpha matting 参数重新抠图
- `redo-video` — 无法切出闭合循环或动作不可读；按 [video-generation.md](video-generation.md) 的 `retry-as-new --confirmed` 保留失败 task 后重拍

**Agent 必须自检 `idle` 的首尾**，并确认 `running_right` 的镜像方向、帧数和透明度；不通过则自行 `redo-cut` / `redo-video`，禁止带着坏循环落盘。

### 8. 统一缩放（不做 alpha 处理）

色键原始抠像帧即为最终帧（见第 6 节 HARD 约束）。本步只做全体帧**统一等比缩放**到目标帧尺寸（默认 256×256；视频帧本身帧位一致，无需 bbox 重对齐），逐帧 Lanczos 缩放，禁止改动 alpha：

```bash
python scripts/resize_frames.py --frames-dir "{workspace}/cutout/{jobId}" \
  --out-dir "{workspace}/cutout256/{jobId}" --frame-size 256 \
  --json "{workspace}/qa/{jobId}/resize.json"
```

- 全体帧共用**同一缩放比例**（`resize_frames.py` 统一保证），禁止单帧独立缩放（会造成比例抖动）。
- 本步一律用 `resize_frames.py`；**禁止**用 `align_and_pack.py` 替代（其 bbox 逐帧平移与默认 alpha 平滑均属本步禁止的操作）。
- 缩放产物只写 `{workspace}/cutout256/`（或 `{workspace}/aligned/`），禁止写入 `{userDir}`。
- `running_right` 在此步调用 `mirror_frames.py --src "{workspace}/cutout256/running_left" --dst "{workspace}/cutout256/running_right"` 生成；脚本保持文件名并核对帧数与透明度。

### 9. 拼图与 webp 编码

```bash
# 编排器会自动读取 decimate.json 的 effective_fps；单步执行时须显式传入：
python scripts/spritesheet_from_frames.py --frames-dir "{workspace}/cutout256/{jobId}" \
  --max-frames-per-row 8 --fps {effectiveFps} \
  -o "{workspace}/_build/{jobId}.webp"
```

- **动作级 fps 契约（HARD）**：**动作级 fps 必须等于减帧序列的有效帧率（effective_fps）**。从 `qa/{jobId}/decimate.json` 读取 `effective_fps` 四舍五入后传给 `--fps`（`running_right` 继承 `running_left` 的有效帧率）。**严禁硬编码源 fps（24）**——若按 24fps 编码，经自适应减帧后仅剩 36 帧的 idle 会在 1.5 秒内播完（变成 2.67 倍速快进，原本设计的 4 秒呼吸节律被彻底破坏）。官方布丁 `pet.json` 的 `idle.fps = 5`（19 帧 ≈ 3.8s 实时）即证明引擎以该动作级 fps 作为真实播放帧率。编排器 `pipeline_orchestrator.py` 会自动读取并传递 `effective_fps`。
- 帧数多时折行成多行网格（同官方 `idle.webp` 的 4×8 规格）；`columns` 必须与实际行宽一致。
- 编码用 lossless webp（`cwebp -lossless` 或 PIL `lossless=True`），保留 alpha。
- 输出帧数、帧尺寸、行列数、`loop`（happy/fail 为 `false`）写入 `{workspace}/_build/{jobId}_spritesheet_manifest.json`，供 build_pet_json 使用。
- `running_right` 的图集由 `running_left` 对齐后帧的水平镜像重新拼图，只验方向、帧数与透明度。

**回退（HARD）：** 图集路径是本流水线的**主路径**；仅当 webp 编码器不可用或用户明确需要旧兼容时，才读取 [spritesheet-fallback.md](spritesheet-fallback.md) 与 [extended-action-video.md](extended-action-video.md) 的视频路径，禁止静默降级。

### 10. 写入 patch（仅 actions）

```bash
python scripts/build_pet_json.py \
  --manifest-dir "{workspace}/_build" \
  --out "{userDir}" \
  --pet-id my-cat \
  --display-name "我的猫" \
  --default-activity idle \
  --merge "{userDir}/pet.patch.json"
```

`--out` 指向 `{userDir}` 时脚本会把成品图集 `{id}.webp`（超限时 `.png`，可选 legacy `{id}.mov`）拷进 user；**仅允许留下媒体成品 + pet.patch.json**（及已有的 reference / soul）。

**顶层渲染字段（HARD，2026-09-17 修复）：** pet.json **顶层** `cellWidth=cellHeight=128`、`columns=1`、`displayWidth=displayHeight=128`，这是引擎窗口的渲染约定；**动作级**条目才携带图集真实几何（如 `cellWidth=256, columns=8`）。`build_pet_json.py` 已修复为顶层固定写 128/1；热生效后必须 diff 一个官方宠 `runtime/pet.json` 的顶层字段做对照，任何把动作真实几何写到顶层的 patch 都会导致引擎在 128 窗口里按大格取帧、只渲染左上角（表现为右侧/下半身被裁）。

**defaultActivity 回读核对（HARD）：** `--merge` 语义下本批动作 id 可能覆盖已有默认值，CLI 传参不保证最终结果（实测显式传 `--default-activity idle` 后 patch 里仍变成新动作 id）。merge 后必须读回 `{userDir}/pet.patch.json` 核对 `defaultActivity`，非 `idle`（或非预期值）时显式改回并重读确认；已有宠动作播完停在非 idle 姿势的故障多半源于此。

**manifest 契约：** `spritesheet_from_frames.py` 输出 canonical 的 `frame_width` / `frame_height` 下划线键，以及对象列表 `rows`。单动作即使物理网格折成多行，也只写一个 rows 对象（`id`、`row`、`frames`、`fps`、`loop`），`gridRows` 仅表示物理行数；`build_pet_json.py` 会校验几何/fps、拒绝重复 action id，并兼容旧的 `frameWidth` / `frameHeight` 与整数 `rows`。不要把物理行数整数当成动作 rows 列表，也不要把同一动作拆成多个同名 rows。
**禁止**把源 mp4、帧序列、`_build`、manifest、contactsheet、`*_partN.webp` 留在 `user/`。  
**禁止**对本步使用 `--auto-sequences`。

### 11. 热生效

新建 `user-only` 宠：每条 source job 完成后可以 QA、拼图并 merge actions，但**不得**在此时热生效；待五条 source job 都完成、六个 atomic 的 `action_readiness.py` 退出码为 0、enrich（以及未跳过时的 soul）检查通过后，才统一热生效一次。已有宠补充单个动作时，可在完整 patch 仍通过 readiness 的前提下按批热生效。完整规则见 [../scenarios/apply-hot-reload.md](../scenarios/apply-hot-reload.md) / [apply-changes.md](apply-changes.md)。

验收按 [qa-rubric.md](qa-rubric.md) 执行；运行时 `.mov` 播放验证只在发布或客户端排障时进行，不是每次创建宠的默认步骤。

## 重拍、停止与版本恢复

编排器将远端任务 id、重试次数、源视频 SHA-256、幕布配置及处理参数绑定为 `sourceVersion`。新视频或参数变化会归档对应动作的旧帧、图集和审核到 workspace 的 `.pipeline-history/`；重拍 `running_left` 同时使镜像 `running_right` 失效。旧版无指纹的缓存首次续跑会重新处理，避免误用旧审核。

`run --download-timeout 1800 --step-timeout 900` 分别限制等待下载与单个处理步骤，均以秒为单位。已下载素材可在后续继续处理，不会因审核耗时而被下载截止时间误杀。

```bash
python scripts/pipeline_orchestrator.py stop --jobs "{workspace}/jobs.json"
```

停止请求绑定当前 `runId`，在下载等待、审核等待或处理步骤结束/超时的边界生效；不是立即杀进程。用 `status` 确认 `stopped` 后可重新 `run`，旧停止请求不影响新运行。`needs_video` 时对源视频任务重拍；扩展动作的分段 id 不等于 source job id。

写入最终 user 素材与配置使用按宠物路径隔离的事务：在暂存目录完成构建和 JSON 验证，媒体先于引用配置发布。普通异常或提交失败会回滚已替换文件，报告的 `backupPath` 保留原文件；强制杀进程或断电不保证多文件原子性。不得把备份或暂存文件放进 user 媒体列表。
