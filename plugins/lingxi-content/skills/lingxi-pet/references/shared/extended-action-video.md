# 扩展动作视频

仅当用户要默认六态以外的动作（如睡觉、鼓掌、跳舞、演讲）时阅读。默认创建的 `idle`、`working`、`running_left`、`happy`、`fail` 仍按 [material-pipeline.md](material-pipeline.md) 执行。

扩展动作仍复用默认流程的基准图、视频能力判定、`jobs.json`、抠图、QA、编码、merge 和热生效门禁。

## 时长与段结构

先判断段结构，再按复杂度选时长；不要一律使用 8 秒。

| 段结构 | 适用情况 | 时长 | 产物 |
| --- | --- | --- | --- |
| 单段循环 | 姿态微调、持续循环、无进出场 | 4–6 秒 | 一个 atomic |
| 三段往返 | 从待机做动作再回待机 | 6–10 秒 | `idle_to_X` / `X` / `X_to_idle` |
| 双段/单向 | 只进场或只离场 | 4–6 秒 | transition，或 transition + atomic |
| 多拍叙事 | 用户明确至少四拍 | 8–12 秒 | 按切点拆多个动作 |

| 复杂度 | 三段往返 | 单段 | 例子 |
| --- | --- | --- | --- |
| 简 | 6 秒 | 4 秒 | 鼓掌、点头、挥手 |
| 中 | 8 秒 | 4–6 秒 | 睡觉、吃东西、简单舞 |
| 繁 | 10 秒 | 6 秒 | 演讲、复杂舞、连续道具交互 |

无明确说明时：“一下 / 从待机”默认三段中等；“循环待机 / 轻微动”默认单段 4 秒；“走路 / 移动”默认单段 4–6 秒。默认上限 10 秒；只有用户明确需要多拍叙事才到 12 秒，并说明成本。

扩展动作仅在确实需要可见进出态时使用三段往返；不得把默认 `working` 的循环或 `happy` / `fail` 的一次性语义重新改成旧三段资产。只 merge actions 后仍须运行 `enrich_pet_patch.py`，再热生效。

## 可执行时间轴计划

非默认动作先将计划保存为 `{workspace}/action-plans.json`，顶层键为 source job id。例如 4 秒三段睡眠：

```json
{
  "sleep_source": {
    "name": "睡觉",
    "motion": "Gently fall asleep, rest peacefully, then wake up and return to the baseline pose.",
    "segments": [
      {"id": "idle_to_sleep", "start": 0, "end": 1, "loop": false, "kind": "transition"},
      {"id": "sleep", "start": 1, "end": 3, "loop": true, "kind": "atomic"},
      {"id": "sleep_to_idle", "start": 3, "end": 4, "loop": false, "kind": "transition"}
    ]
  }
}
```

时长按 capabilities 与动作复杂度调整，此例只示范协议。切点须连续、完整覆盖视频，id 不得冲突；transition 禁止循环。单段动作同样显式声明一个 segment。计划中的 motion 和各段 description 使用英文。

```bash
python scripts/prepare_pet_run.py --workspace "{workspace}" --pet-id "{petId}" \
  --mode gap --batches sleep_source --duration 4 --size 480p --plan-json "{workspace}/action-plans.json"
python scripts/build_requests.py --jobs "{workspace}/jobs.json"
python scripts/video_jobs.py validate --jobs "{workspace}/jobs.json"
python scripts/video_jobs.py submit --jobs "{workspace}/jobs.json"
python scripts/pipeline_orchestrator.py run --jobs "{workspace}/jobs.json" \
  --screen-color-json "{workspace}/qa/screen-color.json"
```

其余基准图、角色档案、能力快照、幕布和审核按主流程准备。编排器按计划切分每段，保留 atomic/transition 与 loop 语义，逐段审核；输出后仍需写入 patch、编排 sequence、注册面板并热生效。若扩展 atomic 的 `--check-loop` 仅因首尾接缝失败、其余 QA 均通过，审核会提供 `adopt-as-once`：人工确认后持久化 `loopOverride:false`，以一次性动作编码；也可选 `redo-cutout` 或 `redo-video`。计划变更会使请求预检失败，须重新构建；有已提交任务时先按确认重拍流程处理，不能直接覆盖请求。
