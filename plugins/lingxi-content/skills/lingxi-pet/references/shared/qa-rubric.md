# QA 验收量规（lingxi-pet）

合图 / 导入 / 缺口补拍落盘前，按本清单验收。动作素材或配置项任一 HARD FAIL → 禁止 merge 进 `user/` 或宣称完成。基准图按本文件的 `pass` / `warning` / `block` 规则处理，不把可见构图风险伪装成自动否决。

配套脚本：

- `scripts/inspect_frames.py --batch-id <batch>` → `qa/<batch>/review.json`
- `scripts/make_contact_sheet.py` → `qa/<batch>/contact-sheet.png`
- 配置门禁仍用 `scripts/action_readiness.py`

---

## 目录

- [1. 落盘与路径](#1-落盘与路径)
- [1.1 上传素材安全门禁（HARD）](#11-上传素材安全门禁hard)
- [2. 基准图](#2-基准图)
- [3. 透明 GIF / 合图几何](#3-透明-gif-合图几何)
- [4. idle 循环接缝（HARD：以目视为准）](#4-idle-循环接缝hard以目视为准)
- [5. 角色一致性](#5-角色一致性)
- [6. 组合编排（compose-sequence）](#6-组合编排compose-sequence)
- [7. 角色配置（character-config）](#7-角色配置character-config)
- [8. 修复策略（从小到大）](#8-修复策略从小到大)
- [Agent 用法](#agent-用法)

## 1. 落盘与路径

| 检查项 | 通过标准 |
|--------|----------|
| 写入根 | 仅 `accounts/{accountId}/pets/{petId}/user/` |
| 白名单 | 仅基准图、动作 webp/png、`pet.patch.json`、`soul.json` |
| 中间产物 | 视频 / GIF / `_build` / `_preview` 不在 `user/` |
| action id | 未编造 runtime/patch 中不存在的 id（本批将写入的除外） |
| seq id | 未覆盖已有 sequence id |
| 多行合图 | 共用同一 `spritesheet` + `row`；未默认拆成多 webp；`cell*` 为原格尺寸 |
| 跨批次合图文件名 | 各批次 `*.webp` 文件名互不冲突（如 `idle.webp` / `happy.webp`）；**禁止**多批都落成 `sprite.webp` 互相覆盖 |
| 导入收尾 | 若声称导入完成：`sequences` 非空或已明确告知「仅素材、组合未编」；有组合则 `baseModes` 已挂；**且** `write_soul_patch.py --check` 通过，或用户已明确跳过人设 |
| 人设完备 | `soul.json` 含契约必填字段（非仅 `name`/`personality`/`appearance`）；脚本缺字段会拒绝写入 |

## 1.1 上传素材安全门禁（HARD）

| 检查项 | 通过标准 |
|--------|----------|
| 预检 | 用户 ZIP / 素材目录已用 `preflight_asset_bundle.py` 安全解包到 workspace；未直接从 ZIP 写入 `user/` |
| 权威元数据 | `review-manifest.json.metadataStatus == "pass"`；尺寸、动画帧数、网格验证来自脚本读文件，非 `view_image` 口头结论 |
| 视觉审核 | 对 `assets[*].reviewPaths` 的每一张已调用 `view_image`，且每张与顶层 `review.decision` 均为 `pass`；每个路径必须是 staged 中的原始上传文件本身，禁止使用缩略图、转码副本、抽帧或 contact sheet |
| 拒答失败关闭 | `view_image` 返回拒答、无关文本、错误、空结果、未呈现图片或无法判断时，清单必须为 `reject`；禁止执行 `--approve` |
| 完整性 | 导入前哈希复核仍与清单一致；变化则重新预检和审核 |

未满足任意一项，`import_frames.py` / `import_atlas_sheet.py` 必须拒绝写入最终 `pet.patch.json` 或素材文件。

## 2. 基准图

完整操作与重试规则只在 [reference-image.md](reference-image.md) 定义；本节只验收结果。

| 检查项 | 通过标准 |
| --- | --- |
| 视觉 | 角色身份、成员数、预期构图内的可见结构、文字/水印和轮廓已目视确认；半身未展示腿脚不算残缺，预期下缘不算意外裁切；背景可分离。非 1:1、边距或背景轻微不稳是用户可见 warning，不是自动否决。 |
| 主体契约 | `attempts.json` 有首次 `requestedSubject` 与 adopt 后 `accepted.subjectMode` / `accepted.subjectCount`；群组视频保留相同成员及相对位置。 |
| 诊断与确认 | `analyze_reference.py` 已执行；`block` 未 adopt；候选已在对话中展示，用户明确 adopt 后才可提交视频。 |
| 证据 | 候选、诊断 JSON 和 `attempts.json` 都保留在 workspace。 |

## 3. 透明 GIF / 合图几何

透明帧先用 `make_contact_sheet.py` 生成不透明 RGB 预览后再目视；默认棋盘格，`--background light/dark` 可检查不同底色上的残边。预览合成不修改原始 RGBA 素材。四边/角落 alpha 只能证明采样区透明，不能替代主体完整性和内部残留审核。


| 检查项 | 通过标准 |
|--------|----------|
| 四边透明（HARD） | 每帧外沿 4% 区域应尽量 ≥70%；`inspect_frames.py` 的基础失败门槛为 65%，低于即失败，避免整张未抠像背景混入 |
| 背景残留（HARD） | 若低透明四边呈单一主色块，`background_residue_on_opaque_edge` 必须为 0；查看同批 profile 后人工调参或重拍 |
| 阴影残留（HARD） | 以 `chroma_key_to_gif.py --out-dir` 的内置残片自检为准（脚下方采样区残留占比 + 主体包围盒空洞占比）；`[警告]` 即按失败处理：先复检参数（重跑 `chroma_solve.py` 或降 `--val` 重抠并写 `--profile-out`）；仍无解则回退 `rembg_batch.py` / `rembg_cutout.py`，在 `qa/screen-color.json.fallback` 记录原因 |
| 色键参数证据 | 主路径要求同 source 的求解审计 `qa/chroma-{jobId}-solved.json`（`verdict=solved`，含搜索网格与最优 sat/val）或固定参数直出的显式 `--profile-out`（`mode=manual`，记录 hue/sat/val、输入输出和处理参数）；`--auto-key` 仅作漂移诊断时保留其 profile。禁止无记录调参 |
| 帧非空 | 无整帧全透明或近空 |
| 尺寸稳定 | 同批帧主体尺度无明显跳动（preview 无 size pop） |
| 合图引用 | `spritesheet` / `frames` / `columns` / `row` 与文件一致 |
| video frames（HARD） | 有 `video` 时 `frames ≥ 2`；`frames/fps` 与 WebM 观感时长大致匹配（误差建议 <15%）。**禁止** `frames=1`（多为 ffprobe 缺失占位，会导致序列调度约 42ms） |
| 量化 alpha vs 目视 | 量化半透明率统计仅作风险提示（采样框易混入背景而误报）；与目视冲突时**以目视为准** |

## 4. 循环接缝（HARD：以目视为准）

默认创建仅对 `idle` 执行接缝预检、切窗与检查；扩展计划中显式 `loop:true` 的 atomic 也执行检查，但不做 `idle` 的切窗：

| 检查项 | 通过标准 |
|--------|----------|
| seamless loop | action 首帧与尾帧姿态接近，可无缝循环（**目视**） |
| prompt | 生成时已要求对应片段 loop |
| 失败处理 | `idle` 目视接缝差 → `redo-cut` 或 `redo-video`，禁止带着坏循环 merge；扩展 atomic 仅因接缝失败且其余 QA 通过时，可人工选 `adopt-as-once`，写为 `loop:false` |

`working`、`running_left`、`happy`、`fail` 不做接缝门禁：`working` / `running_left` 检查动作可读、透明度、构图；`happy` / `fail`（`loop:false` 的一次性 atomic）另查末尾回中性。扩展计划以其显式 `loop` 字段为准。

`inspect_frames.py --batch-id <batch> --check-loop` 量化仅辅助（默认偏松，**不照搬 hatch-pet 阈值**）：

每次检查必须带稳定的 `--batch-id`。`review.json` 会记录批次、源文件绝对路径与 SHA-256（文件输入）、检查时间；复盘或宣称通过时只能引用与该素材相同批次、相同指纹的报告，禁止拿后续批次覆盖后的结果替代。

| `loop.status` | 默认分数带 | 退出码影响 |
|---------------|------------|------------|
| `ok` | `< 0.15` | 不挡 |
| `warn` | `0.15 ≤ score < 0.28` | **不挡** `ok`；须目视后再 adopt |
| `fail` | `≥ 0.28` | 失败；仍可目视后 `adopt-anyway`，但默认应 redo |

可用 `--loop-warn` / `--loop-error` 覆盖阈值。**最终以 contact sheet / 首尾目视为准。**

## 5. 角色一致性

| 检查项 | 通过标准 |
|--------|----------|
| 身份 | 与基准图同一角色（配色、剪影、五官语言） |
| 风格 | 同批动作风格一致，无串戏道具/新角色 |
| 可读 | 桌宠缩放后姿态可辨，无过细碎装饰抢戏 |

## 6. 组合编排（compose-sequence）

| 检查项 | 通过标准 |
|--------|----------|
| 引用存在 | hold/enter/leave 的 action 均存在 |
| 近义替代 | 替代项语义接近；不确定已向用户确认 |
| 缺口 | 无可替代时走 fill-action-gap，未硬编 |
| hold 时长 | 短庆祝优先 `once`；无 leave 的长 `clip` 已自觉风险 |
| 热生效 | 默认不 `--play-sequence`；汇报不说「正在表演」 |

## 7. 角色配置（character-config）

| 检查项 | 通过标准 |
|--------|----------|
| enrich | `working_play` 为 `clip`；`happy_play` / `fail_play` 为 `once` 且回 idle；behaviors 已写；`enrich_pet_patch.py --check` 通过；**未**用 generate_sequences 顶替 |
| baseModes | 三态可不挂（走 behaviors）；自定义 sequence 才挂面板 |
| soul | 已写或用户明确跳过人设 |
| bubble | 需要时已 `fill_base_mode_bubbles` |

## 8. 修复策略（从小到大）

1. 单帧 / 切点重切（`redo-cut`）
2. 单批重生成视频（`redo-video`）
3. 重做基准图后再全量（仅基准错误时）

---

## Agent 用法

```text
每批 GIF 自检（不需要用户确认）：
  source video 先用 make_contact_sheet.py --source 合并展示；idle 切点可用 --video --sample-times 做低清预检
  inspect_frames.py --batch-id <batch> → 读 qa/<batch>/review.json
  make_contact_sheet.py → 展示 qa/<batch>/contact-sheet.png
  对照本量规勾选 → 通过再 encode_action_webm / merge
```

创建宠六态门禁：`action_readiness.py` 退出码 0 + 本量规视觉项通过，方可进 character-config。

**官方叠加宠例外（HARD）**：改用合并视角验证 `action_readiness.py --pet {userDir}/pet.patch.json --overlay "{petHome}/official/pet.json" --media-root {userDir}`（底座动作齐 + user 增量媒体存在即通过），**不按标准六态检查**——官方底座动作集各异（如金小萌以 walk 系代替 running 系），硬查六态必误报，实测浪费两轮排查。

### 视觉查看工具不可用时的降级验收路径

当会话中视觉工具（如 `view_image`）调用返回图片丢失或不可用时：
1. 先按 [reference-image.md](reference-image.md) 允许的规则对候选图重试一次调用；
2. 仍不可用时，将 contact sheet / 候选图按系统提示词里的 `<delivery_format>` 规则交付，请用户协助人工核验；
3. 在 `qa/` 落盘量化自检证据（如 `analyze_reference.py`、`inspect_frames.py`、接缝得分），并如实标注「视觉查看工具不可用，以量化数据与用户确认替代」；
4. **禁止**在未实际查验图像且未由用户确认的情况下宣称目视门禁通过。
