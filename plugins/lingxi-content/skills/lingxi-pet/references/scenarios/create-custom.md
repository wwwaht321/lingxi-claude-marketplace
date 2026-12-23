# 场景：创建自定义宠

**何时进入：** 新建宠、无 official、设置页创建入口。已有宠加组合应进入 [compose-sequence.md](compose-sequence.md)。

## 默认流程

1. 解析或生成 `petId`（`^[a-zA-Z0-9_-]{1,64}$`），运行：

   ```bash
   python scripts/paths.py --pet-id <id> --ensure-user --print
   ```

2. 完成 [reference-image.md](../shared/reference-image.md) 的主体契约、用户可见候选和 adopt。用户未 adopt 前，禁止生成视频。
2.5. **产出单一角色档案**（`{workspace}/qa/character-profile.json`）：在基准图 adopt 后、动作生成前，由 `character_profile.py init` 生成模板并补齐视觉特征与 `persona` 文案设定（物种/材质、性格、口吻、移动词库、禁词、解剖标志及六态拟人动作名 `idle`/`working`/`happy`/`fail`/`running_left`/`running_right`），通过 `character_profile.py validate --require-persona` 校验。后续 `display_name`、`actions.atomic[].name`、`soul.reactions`、`bubble.texts` 均以该档案为唯一输入，消除多处各自编词导致的出戏。
3. 执行 [video-generation.md](../shared/video-generation.md) 的 capability 判定；CLI 可用时，按 [material-pipeline.md](../shared/material-pipeline.md) 的**快速路径卡**执行：`prepare_pet_run.py` 准备脚手架后，直接运行 `build_requests.py --jobs "{workspace}/jobs.json"` 机械渲染 5 条请求，经 `video_jobs.py validate` 本地预检后 `submit`。
4. 提交五条 source 后运行内置编排器并使用 `status --wait` 阻塞等待：

   ```bash
   python scripts/pipeline_orchestrator.py run \
     --jobs "{workspace}/jobs.json" \
     --screen-color-json "{workspace}/qa/screen-color.json"
   ```

   配合 `python scripts/pipeline_orchestrator.py status --jobs "{workspace}/jobs.json" --wait` 精确等待决策时刻。输出默认是摘要；快照被拒绝时用 `pending --jobs "{workspace}/jobs.json"` 仅刷新待审核列表，不重复拉取完整状态。`running_right` 由编排器自动镜像生成。视频等待期间，若 prepare 预检提示桌宠未启动，应提醒用户在灵犀设置页启动桌宠，避免完成素材后才被热重载门禁阻断。
5. 编排器完成后，以 `{workspace}/qa/character-profile.json` 为唯一输入，按已验收素材为 `_build` 内对应 manifest 的**全部六态动作**（`idle` / `working` / `happy` / `fail` / `running_left` / `running_right`）填写拟人中文 `display_name`（保留稳定 `id` 和素材字段），例如「发会儿呆」「埋头赶稿」「开心蹦跶」「委屈耷拉」「向左溜达」「向右溜达」。名称须贴合角色设定与实际动作，保留用户指定名称；**禁止**命中裸状态词（工作/开心/失败/待机/向左跑/向右跑）、**禁止**包含「一下」或以「中」结尾、**禁止**出现与角色冲突的器官词（如无尾角色禁止「摇尾」）。其中 `idle` 仅写入 `actions.atomic.idle.name` 与文案/门禁体系，交互面板默认组合保持 5 项（`working_play` / `happy_play` / `fail_play` / `run_left_play` / `run_right_play`，不生成 `idle_play`）。随后使用**唯一默认交付入口** `finalize_pet.py`。它自动加载 `qa/character-profile.json`，一次完成六态落盘、readiness、拟人回退与六态命名硬门禁、人设、气泡、宿主预检和热重载；失败时返回精确恢复步骤：

   ```bash
   python scripts/finalize_pet.py --pet-id "{petId}" --manifest-dir "{workspace}/_build" \
     --display-name "{displayName}" --python "{preflightPython}"
   ```

   用户明确要求跳过人设时才加 `--skip-soul`。细粒度的 build/readiness/enrich/soul/apply 命令仅用于排障，见 [material-pipeline.md](../shared/material-pipeline.md)。

## 分支

| 情况 | 行为 |
| --- | --- |
| CLI 不可用，且用户已有通过审核的真实动作素材 | 进入 [import-assets.md](import-assets.md)。 |
| CLI 不可用，且只有基准图或无动作素材 | 停止创建；仅保留已生成的基准图作参考，不写任何 actions / patch / 热生效。 |
| `official-overlay` 且用户只要已有官方动作 | 跳过素材生成，直接进入角色配置。 |
| 用户要求默认六态以外的动作 | 读取 [extended-action-video.md](../shared/extended-action-video.md)。 |
| 用户明确要求信箱表现 | 在角色配置完成后才读取 [mailbox-presentation.md](../shared/mailbox-presentation.md)。 |

## 交互档位

| 档位 | 行为 |
| --- | --- |
| `guided`（默认） | 基准图首次候选向用户展示并确认；动作帧序列由 Agent 自检，不需要用户确认。 |
| `quick` | 基准图只允许一次明确 `block` 自动重试；动作仍须完成 Agent QA，落盘前门禁不变。 |
