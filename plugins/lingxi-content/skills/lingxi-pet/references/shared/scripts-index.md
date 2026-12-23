# 脚本索引（优先执行，勿手写等价逻辑）

在 skill 根目录下执行（或把路径换成绝对路径）。


| 脚本 | 用途 |
|------|------|
| `scripts/paths.py` | 解析 petRoot / accountId / official / user / runtime / patch / soul |
| `scripts/check_deps.py` | **按场景只读预检**：`--profile config/image/video/rembg/legacy --json`，素材场景自动复用已有环境，返回 `python` 和 `install_required`；检查版本、导入、FFmpeg/模型缓存；`--host --phase prepare` 不因桌宠未运行阻断素材生成，热生效前用 `--phase apply` 硬检查重载接口；不安装、不下载、不更新环境记录 |
| `scripts/bootstrap.py` | 按 profile 准备专用虚拟环境，返回解释器；`--run` 使用该环境执行脚本；`--prepare-model` 仅在 rembg 回退时下载并验证模型 |
| `scripts/ffmpeg_runtime.py` | 统一解析已有或环境内 FFmpeg；`--print-path` 查询，`-- -i ...` 转发抽帧参数；不安装全局组件 |
| `scripts/download_asset.py` | 生图产物落盘：支持本地路径、HTTP(S) 与 data URL；使用 requests 下载、限制大小、原子发布并可校验 SHA-256；输出只允许在 workspace 内 |
| `scripts/build_requests.py` | **视频请求模板渲染（默认主路径）**：基于 `character-profile.json`、`screen-color.json` 和 `jobs.json` 机械生成五条标准 source 视频请求，彻底消除人肉拼写 prompt 与转义错误；支持动作道具设定并防范违禁词 |
| `scripts/character_profile.py` | 角色档案单一来源：`init` 创建待填写模板（含 `persona` 物种/性格/口吻/禁词/六态动作名），`validate`（可选 `--require-persona`）独立校验身份、姿态、风格、专属 working 动作与六态拟人命名 |
| `scripts/request_validation.py` | **请求与素材离线预检**：本地校验 JSON 格式、UTF-8、brief/prompt 及引用素材路径的存在性；核验 sha256 防输入漂移 |
| `scripts/action_plan.py` | 扩展 source 时间轴校验；连续切分、atomic/transition 与 loop 契约 |
| `scripts/pet_transaction.py` | 按账号宠物目录加锁、暂存、备份、提交失败回滚；提交后保留暂存并以 `transactionCleanup.pending` 返回，旧文件/历史仅移至可恢复归档；宿主可用 `LINGXI_PET_TRANSACTION_DIR` 指定允许维护的事务目录；`list/restore/prune --pet-id` 可管理事务历史 |
| `scripts/pipeline_lock.py` | 同 workspace 编排器生命周期文件锁（Windows/POSIX），拒绝重复 run，退出后自动释放 |
| `scripts/pipeline_orchestrator.py` | 默认五 source 可恢复并行编排；`status --wait` 默认返回行动摘要，`pending` 轻量刷新快照，`--verbose` 才输出完整状态；`review` 生成单一审核包；seam/visual/source-quality 决策均有上下文 |
| `scripts/mirror_frames.py` | `cutout256/running_left` → `cutout256/running_right` 的 RGBA PNG 水平镜像；保持文件名并核对帧数、透明度 |
| `scripts/merge_patch.py` | 安全合并写入 `user/pet.patch.json`；**校验/规范 behaviors 为 string 映射** |
| `scripts/enrich_pet_patch.py` | **创建宠六态拟人回退 + 5 项默认组合主路径**：支持 `--character-profile` 补齐六态拟人动作名（`idle` 仅进 `actions.atomic` 文案体系），生成 5 项面板组合（`working_play`/`fail_play`/`happy_play`/`run_left_play`/`run_right_play`）+ behaviors + `wander` baseMode，显式关闭自动离家；`--check --strict-action-names` 收尾硬门禁 |
| `scripts/locomotion_config.py` | 左右跑素材 → `run_left_play`/`run_right_play` + directional `baseModes.wander`（由 enrich 调用） |
| `scripts/behaviors_format.py` | behaviors 契约：coerce `{actions:[…]}`→string、补 `walking`/`dragging_*` |
| `scripts/write_soul_patch.py` | 写入 `user/soul.json`；`--soul-json <file>` 读文件，`--stdin-json` 读 stdin，`--from-pet`（支持 `--character-profile`）补全模板，`--check` 收尾门禁；缺契约字段拒绝落盘 |
| `scripts/fill_base_mode_bubbles.py` | 按人设/语义补齐 `baseModes.*.bubble`；仅 `--with-mailbox-unread` 时追加 `{mailboxUnread}` |
| `scripts/import_frames.py` | 上传帧/GIF/单行条 → webp + merge actions |
| `scripts/import_atlas_sheet.py` | 多行合图：单文件 + `row` 写入 patch（禁止默认拆行） |
| `scripts/preflight_asset_bundle.py` | 上传 ZIP/目录安全解包、真实元数据、原始上传文件的 `view_image` 审核清单（不生成审核预览） |
| `scripts/chroma_key_to_gif.py` | 绿幕视频或 PNG/WebP 帧目录 → **RGBA PNG 序列直出**（`--out-dir`，保留完整羽化 alpha，推荐主路径）或 480px 透明 GIF 预览（`-o`）；帧目录可用 `--frame-durations <decimate.json>` 保留可变时长；PNG 直出内置**残片自检**；`--auto-key` 降级为漂移诊断；`--mirror-output` 仅适用于 GIF，PNG 主路径使用 `mirror_frames.py` |
| `scripts/chroma_solve.py` | **色键参数自动求解（默认主路径）**：固定计划 hue 窗，在 sat×val 网格按保守优先搜索「残留≈0 且空洞≈0」的解（约 30 秒）；有解直出 PNG 序列 + 审计 JSON（`--profile-out`）+ 3×2 对比图（`--grid-out`）；`no-solution` 退出码 1 → 直接 rembg 回退 |
| `scripts/chroma_quality.py` | 色键质量量化（残留背景色 + 主体空洞），供 `chroma_solve.py` 与残片自检共用 |
| `scripts/encode_action_webm.py` | **已抠像** GIF → **默认** stacked-alpha `.mov`（`videoHevc`）；`--once` 写 atomic `loop:false`；可选 `--also-webm` 产 VP9+alpha `.webm`；`--webm-only` 仅 WebM；**manifest 写真实 frames+fps**；透明/matte 校验；`--ensure-only` |
| `scripts/reference_attempts.py` | **基准图确认 HARD**：记录首次、自动与用户发起的基准图生成；首次强制写入 `subjectMode` / `subjectCount`，群组人数明确；强制 guided=0、quick=每轮最多 1 次明确 block 自动重试；主体变更采用须显式用户确认 |
| `scripts/ensure_png.py` | **基准图保存候选后必跑**：校验候选图为真 PNG（魔数与扩展名一致）；生图后端返回 JPEG 存成 `.png` 时自动原地重编码（幂等，返回 `ok`/`reencoded` 可继续，`fail` 丢弃重生成）；video 提交的服务端文件头校验依赖此预检 |
| `scripts/select_official_reference.py` | 官方宠自动采用：优先 `official/reference.*`，其次 `official/baseline.*`；二者缺失时才从 `idle.webp` / `idle.mov` 提首帧，统一输出 workspace 候选 PNG，不改写官方素材 |
| `scripts/prepare_reference_upload.py` | 视频提交前的基准图适配：PNG 且最短边 ≥300px 时直接返回原图；否则在 `reference/upload/` 生成 PNG 上传副本并等比放大，原始 adopted candidate 保持不变 |
| `scripts/analyze_reference.py` | **基准图确认必跑**：输出 `pass` / `warning` / `block`；只阻断不可读/过小、无可用主体或无法分离前景背景。多个大前景组件仅作目视人数确认提示，不自动阻断 |
| `scripts/suggest_screen_color.py` | **幕布色决策第 1 步（HARD）**：基准图 adopt 后 `--from-image --out qa/screen-color.json` 扫描角色 hue 簇，在绿/青/蓝/品红色板中选安全幕布色；`--out` 自动启用 JSON 并落盘；`min_distance < 25` 时触发 rembg 回退 |
| `scripts/adaptive_decimate.py` | 自适应减帧（SSIM / NumPy 平均绝对差回退）；`--keep-indices` 按帧号保留，`--keep-times` 按秒按 `source-fps` 换算；输出选中帧与每帧时长 JSON |
| `scripts/screen_palette.py` | 视频色键色板常量 + 环距 / 冲突检测（供 `suggest_screen_color.py` 等调用） |
| `scripts/make_solid_background.py` | **幕布色决策第 2 步（HARD）**：读 `qa/screen-color.json` 生成 1:1 纯色背景卡片 `qa/screen-background.png`（作为 `reference_images[1]`，prompt 中 @图片2）；报告含 `keyable` 字段（S/V≥80），必须 true；幂等 |
| `scripts/check_screen_hue.py` | **色偏门禁（HARD）+ 素材质量预警**：视频下载后抽样帧边缘实测背景 hue，与计划幕布色环距容差 15°，非 0 退出码 → redo-video，禁止带偏色背景进色键；同次输出主体包围盒高度占比（< 70% 记 `subject-too-small`）与背景色相离散度/饱和度预警（`warnings` 字段，不改变退出码，须向用户展示） |
| `scripts/rembg_batch.py` | **多视频 rembg 并行调度（默认）**：jobs JSON 驱动，按可用内存自动选并行度（>6GB→5 路、3-6GB→3、1.5-3GB→2、更低串行），`--max-parallel` 可强制；每 job 一个进程各载一份模型（约 350MB RSS/路），汇总 JSON 报告各 job 退出码与耗时 |
| `scripts/rembg_cutout.py` | 单视频 rembg 抠图；`--workers N` 帧级线程（共享模型，内存不涨）；退出段 `os._exit` 规避 ORT teardown 崩溃；并行/串行输出逐字节一致 |
| `scripts/prune_frames.py` | **帧级删除唯一入口（HARD）**：默认移到 `.prune-trash/`；支持纯数字或 f_NNNN 格式的 `--keep-range START:END`（区间存在性校验），`--drop-first N`（丢前 2 帧）、`--drop-frames`；JSON 报告移动映射可审计 |
| `scripts/resize_frames.py` | **统一缩放（§8）**：全体帧同一比例 Lanczos 等比缩放到目标帧尺寸（默认 256×256），RGBA 直通不改 alpha；非正方形输入居中补透明边；输出同名 PNG 到 `cutout256/`；`--json` 报告帧数/输入输出尺寸/缩放比例 |
| `scripts/make_spritesheet.py` | GIF → lossless webp 合图（仅 ffmpeg 安装失败或用户明确回退）；未传 `--prefix` 时用 `-o` 目录名 |
| `scripts/build_pet_json.py` | manifest / `.mov` / `.webm` → actions 写入 patch；拷贝 mov/webm/webp/png |
| `scripts/finalize_pet.py` | 成品图集 → 基准图持久化、构建、readiness、enrich（自动加载 `qa/character-profile.json`）、六态命名硬门禁、soul、气泡、宿主预检、热重载的一次性收尾入口；自动从 workspace 的 adopt 记录解析基准图，也可显式传 `--reference` / `--character-profile`；输出失败恢复命令 |
| `scripts/persist_reference.py` | 将已 adopt 的 workspace 基准图转为事务化的 `user/reference.png`；不同已有基准图拒绝静默覆盖，供 finalize 自动调用 |
| `scripts/action_readiness.py` | actions 配置门禁 |
| `scripts/inspect_frames.py` | 帧/GIF 视觉门禁；必须 `--out-dir <qa> --batch-id <batch>`，`--json-out` 若传入必须位于 `<qa>/<batch>/`；`idle` 与扩展计划的 `loop:true` atomic 传 `--check-loop`；四边透明率和不透明背景残留均为失败条件 |
| `scripts/make_contact_sheet.py` | GIF/帧/图集或 source video 总览；重复 `--source id=path` 合并五条 source 小图，`--video --sample-times` 生成低清接缝预检 |
| `scripts/prepare_pet_run.py` | 会话工作区 source-job 脚手架 + `jobs.json`：按 capabilities 获准的 `--duration` / `--size` / `--ratio` 生成五条独立 source video 计划、request 路径、source/接缝预览和色键 profile 路径及可恢复状态字段；默认每条 4 秒 / 480p，派生 `running_right` 后得到 6 个 atomic 动作 |
| `scripts/video_jobs.py` | 异步视频状态执行器：支持 `validate` 子命令进行离线预检；submit 前自动预检 JSON 及素材路径；原子回写 `task_id`，poll 记录远端状态及唯一可信 `local_path`；watch 循环守候 |
| `scripts/generate_sequences.py` | **仅 P2** 随机追加 sequences；不可代替 enrich；未 enrich 时默认拒绝 |
| `scripts/apply_user_changes.py` | 落盘后 MCP 热重载 |
| `scripts/video_entry.py` | Win/Mac 视频包装入口共用的解释器选择器，优先复用技能环境，显式环境缺失时返回 JSON 错误 |
| `scripts/video.sh` | 视频生成异步任务入口（capabilities / submit / query / recent，替代已移除的 generate_video 工具；query 支持 `--redownload` 强制重下）；调用同目录 `video_cli.py`，规则见 [video-generation.md](video-generation.md) |

信箱两层填写（未读气泡 / 离家 `mailboxPresentation`；enrich 默认显式关闭自动离家，且不写 `mailboxImage`）→ [mailbox-presentation.md](mailbox-presentation.md)（文档约定，无专用脚本）。

验收量规：[qa-rubric.md](qa-rubric.md) · 交付契约：[delivery-contract.md](delivery-contract.md)

依赖按场景准备，版本范围见 `requirements/*.txt`；完整主流程入口 `requirements.txt` 不包含 MoviePy 与 rembg。安装、证书、模型缓存与宿主检查见 [dependency-setup.md](dependency-setup.md)。
透明视频属于旧兼容产物，编码器优先复用统一 FFmpeg；新建宠主产物仍是 WebP 图集。
