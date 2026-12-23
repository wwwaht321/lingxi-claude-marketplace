# 场景：素材缺口处理（fill-action-gap）

**何时进入：**

1. 从 [compose-sequence.md](compose-sequence.md) 判定：所需动作不存在且无近义可替代；或
2. 用户明确要求「再拍新动作 / 加素材 / 绿幕」

**产品语义（HARD，勿改）：** 只有现成不够才补拍；有视频能力也不在「现成够用」时自动拍。

## 分支


| 判定                                     | 行为                                                   |
| -------------------------------------- | ---------------------------------------------------- |
| **有** 视频生成 CLI（[../shared/video-generation.md](../shared/video-generation.md)） | 补拍缺失 atomic/transition → 回到编排 → 热生效                  |
| **无** 视频生成 CLI                 | **停止编排**；告知现成不足；建议上传或换描述；**禁止空等**、**禁止编造 action id** |


## 有视频时的步骤

1. 基准图**自动取用，不打断用户**：自建宠直接读已有 `{userDir}/reference.png|webp` 或 `accepted` 记录；官方宠优先取 `{petHome}/official/` 的 `reference.*` / `baseline.*`，仅缺失时才从 idle 素材提取首帧并自动登记。仅当两者都拿不到时，才走人工基准图确认（[../shared/reference-image.md](../shared/reference-image.md) 第 0 节）
2. 默认五态缺口可按主流程只选缺失 job；非默认动作先按 [扩展动作视频](../shared/extended-action-video.md) 声明单段或多段时间轴，再用 `prepare_pet_run.py --mode gap --batches <sourceJob> --plan-json <计划文件>` 准备任务。
3. 按缺口动作跑素材流水线（视频 → 抠图 → 合图 → merge actions）→ 同 material-pipeline
  - 只拍**缺失**动作，不必默认五条 source job 全跑；补右跑时优先拍 `running_left` 再镜像
  - **时长决策**：三段过渡类动作（enter/hold/leave）若 hold 段预计 > 1.5s，优先提交 8s 单条（hold 段更长）或三条独立短视频，避免 6s 三段切分后 hold 段减帧有效帧率贴近 8fps 下限、主体节奏偏慢；hold ≤ 1s 时 6s 单条即可
  - 合图前：默认 `idle` 与扩展计划中 `loop:true` 的 atomic 均执行 `inspect_frames.py --batch-id <batch> --check-loop` + contact sheet；扩展动作仅因接缝失败、其余 QA 通过时，可人工选 `adopt-as-once` 改为 `loop:false`。其余动作不做接缝检查，结果保存在 `qa/<batch>/`，对照 [../shared/qa-rubric.md](../shared/qa-rubric.md)
4. `merge_patch` 写入新 actions（允许改 patch 的 actions；白名单见 [../shared/paths.md](../shared/paths.md)）；merge 后读回 patch 核对 `defaultActivity` 仍为 `idle`（不信任脚本参数，异常改回）
   - **readiness 门禁按底座类型分派**：官方叠加宠用 `action_readiness.py --pet {userDir}/pet.patch.json --overlay "{petHome}/official/pet.json" --media-root {userDir}`（合并视角验证：底座动作齐 + user 增量媒体存在），**不按新建宠标准六态检查**（官方底座动作集各异，如金小萌以 walk 系代替 running 系，硬查六态必误报）；自建 user-only 宠才跑完整六态门禁
5. 若补的是 **running / walk 左右跑** → `python scripts/enrich_pet_patch.py --pet-id <id>`（自动写 behaviors + `run_*_play` + `baseModes.wander`）
6. 其它缺口 → 回到 [compose-sequence.md](compose-sequence.md) 编 sequence（含 `categories.sequence.states` 注册，见该场景第 6-7 步）
7. [apply-hot-reload.md](apply-hot-reload.md)
  - 热生效后读 `{runtimePetJson}` 复核新 seq_id 已在 `categories.sequence.states`；若用户要的是「互动面板里能点播的新动作」，仅新增 atomic + sequences 而未注册 categories 即视为未完成，**禁止**汇报完成或用 `showInMenu` 代替注册

## 无视频时的话术

> 现有动作里没有可表达「XXX」的素材（已查过近义替代），当前环境也无法生成视频。请上传相关帧/GIF/webp，或换一个能用现有动作表达的描述。

上传路径 → [import-assets.md](import-assets.md)

## 汇报

- 已补拍：「已生成缺失动作并编入组合，请点播验证。」
- 未补拍：用上节话术；不要假装已写入 sequence
