# 视频生成 CLI 与任务状态

本文件只定义视频 CLI 的 capability、请求封装和 `jobs.json` 状态机。默认五条 source job 的动作语义、提示词和抠图见 [material-pipeline.md](material-pipeline.md)。不要调用已经移除的 `generate_video` 工具，也不要用 curl 直连服务。

## 1. 能力判定

在 skill 根目录执行：

```bash
python scripts/video_entry.py capabilities --out "{workspace}/qa/video-capabilities.json"
```

`--out` 原子保存 UTF-8 JSON，同时保留 stdout JSON；该快照供请求构建器离线读取。

CLI 缺失、缺 `SESSION_ID` / `TMP_LX_UUID`、脚本报错或 capability 失败，都视为无视频能力。新建宠只可转入已审核的真实上传动作素材；不得空等、伪造 action 或写空 patch。

以本次返回的 `min_duration`、`max_duration`、`supported_sizes`、`supported_ratios`、`max_reference_images` 为准。默认 4 秒、480p、1:1 超出范围时，选择获准值并同步传给 `prepare_pet_run.py --duration/--size`；五个默认 source 都使用同一个获准时长，不拆分动作。

## 2. 请求文件契约

`prepare_pet_run.py` 只创建 `{workspace}/requests/` 与 `jobs.json`；Agent 按默认或扩展动作流程写入每个 `jobs[].paths.request`。每个请求只使用以下字段：

| 字段 | 规则 |
| --- | --- |
| `brief` | 有语义、最多 30 字符。 |
| `prompt` | 使用对应素材流程的完整 prompt；用 `@图片1` 指代基准图。 |
| `reference_images` | 以已 adopt 的 `attempts.json.accepted.candidate` 为原始依据；`build_requests.py` 在 PNG 且最短边 ≥300px 时直接使用它，否则自动生成 workspace 内 PNG 上传副本。不要使用 `user/reference.png`。 |
| `duration` / `size` / `ratio` | capability 已获准的值。 |
| `generate_audio` / `enable_web_search` | 均为 `false`。 |

固定必填：`brief`、`prompt`、`size`、`duration`、`ratio`。禁止未知字段。

## 3. 异步状态机

创建宠通过 `video_jobs.py` 操作状态；它仍调用原有 `video_cli.py`，并不直连服务。

```bash
# 逐条提交，但每次拿到 task_id 立即原子写回 jobs.json；远端任务并发生成
python scripts/video_jobs.py submit --jobs "{workspace}/jobs.json"

# 首选：后台守候（推荐主路径）——循环 poll 直到全部离开可轮询状态或超时
python scripts/video_jobs.py watch --jobs "{workspace}/jobs.json" &
# watch 每 15 秒轮询一轮（--interval），全部完成或失败终态即退出，超时 --timeout 默认 1800s；
# 进度写 stderr、最终报告写 stdout JSON。守候期间用 status 查看进度，不再手动 poll。

# 单次查询（未用 watch 时）：至少 15 秒后统一查询；submitted/running 不是错误
python scripts/video_jobs.py poll --jobs "{workspace}/jobs.json"
# poll 默认并行 query/下载（--parallel 4；1=串行）。内存开销仅数 MB/路；
# jobs.json 状态回写仍串行原子，无需额外处理。

# 随时查看 task_id、状态、唯一可信落地路径与 local_bytes/local_mtime（供下载核对）
python scripts/video_jobs.py status --jobs "{workspace}/jobs.json"
```

- 仅状态为 `downloaded` 且有唯一 `local_path` 的 job 可交给抠图；不得猜测其它文件名或目录。
- **重拍后核对（HARD）**：重拍产生的 `downloaded` 须核对 `local_path` 的 `local_mtime`/`local_bytes` 已更新（status 输出含这两个字段）；若 poll 报告出现 `warning`（事件 `download_stale`：文件 mtime 早于本次轮询，疑似被同名文件幂等跳过），按 §4 的 `query --redownload` 强制重下后再继续。
- `download_failed` 直接再次 `poll`，复用同一远端 task 下载。
- `download_ambiguous` 必须让用户选择返回的视频，禁止自动挑选。
- 已有 `task_id` 的 job 被 `submit` 跳过，避免中断后重复提交。

**轮询纪律（HARD）：** 提交后优先用后台 `watch` 守候全程；处理已下载素材期间轮询不得中断，禁止出现“处理完一批才回头查询”的断档。不用 `watch` 时以“穿插”方式推进：每个后处理步骤之间跑一次 `poll`——内置 15 秒节流，未到期 `skipped: not_due` 秒回（实测单次 35ms、零网络成本），到期即真实查询。**下载失败自动快速重试**：`download_failed` 的 job 在 5 秒节流窗口内最多连续重试 2 次（无需人工干预），之后回正常节流。**禁止用 sleep 大间隔等待**；轮询持续到全部 `downloaded`，或出现需用户决策的终态（`remote_failed` / `download_ambiguous` / `submit_failed`）。

## 4. 失败与重拍

- `submit_failed` 分为两类：
  1. **本地预检/环境失败**（`dependency_preflight_failed`、`local_preflight_failed`）：发生在任何网络调用之前，服务端必然未创建任务。核对并使用托管解释器（或修正本地请求）后，Agent 可直接执行 `submit --retry-submit-failed`，**无需打扰用户确认**。
  2. **服务端拒绝或网络中断**：须在用户确认服务端未创建任务、且已修正 request 后，才执行 `submit --retry-submit-failed`。
- 服务端报「文件内容与扩展名不匹配或文件头无效」：本地素材的字节流与扩展名不符（生图后端可能返回 JPEG 数据被存成 `.png`）。对 request 里所有本地图片运行 `scripts/ensure_png.py --path <文件>` 修复后重提；不要改 prompt 或其他参数。
- 源视频时长微小超差（如请求 4s 实得 4.042s / 97 帧）：服务端异步视频生成可能稍带尾部缓冲，`idle` 依靠接缝预检/切窗（`idle_seam`）裁为整周期，非 idle 动作由自适应减帧自然处理，不盲目报错。
- `remote_failed`，或已下载视频经 QA 被用户/Agent拒绝：不得改 prompt 后原地重提。先向用户说明原因并确认重拍，修正对应 request JSON，再执行：

  ```bash
  # 归档旧视频文件并重置为新的 pending；不会提交远端任务
  python scripts/video_jobs.py retry-as-new \
    --jobs "{workspace}/jobs.json" --job <id> --confirmed

  # 随后才创建新的远端 task
  python scripts/video_jobs.py submit \
    --jobs "{workspace}/jobs.json" --job <id>
  ```

  旧 `task_id`、远端状态和错误保留在 job history；新 task 不会覆盖历史证据。**retry-as-new 会自动把已下载的旧视频文件改名归档**（`{id}_attempt{N}_old.mp4`，含 `_last_frame.png`，路径记入 job 的 `archived_videos`）——下载器对已存在的同名文件会静默跳过（幂等保护），归档让旧文件让位，确保重拍的新视频被真实下载；归档失败会中止重拍。
- **状态可疑时强制重下**：`downloaded` 状态与实际文件不符（如复检数值与旧版完全相同）时，用 `query --redownload` 跳过幂等保护重新下载：

  ```bash
  python scripts/video_cli.py query --task-id <task-id> \
    --output-dir "{workspace}/video" --basename <job-id> --redownload
  ```

  注意：`poll --force` 对 `downloaded` 状态的 job 返回 `skipped: not_pollable`（该状态不参与轮询），不要用它排查。
- 旧工作区没有 `task_id` 时才用底层 `recent` 人工找回；找回后先写回 `jobs.json`，禁止盲目重提。

跨平台执行：上述命令使用准备好的 Python。Windows 用 video.cmd、macOS 用 video.sh，或直接执行 video_entry.py；入口优先复用技能独立环境。文档中的后台 `&` 仅适用于 Bash；原生 Windows 使用宿主后台执行能力或 Python subprocess.Popen 管理 watch，不使用 CMD 的 `&` 充当后台执行。
