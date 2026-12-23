# 执行指南

本文件供执行技能的 Agent 使用。先识别用户场景，再只读取对应场景及其直接引用的细则；优先执行已有脚本。开始时用一句简短中文说明正在使用桌宠定制技能，不向用户展示内部命令、目录或字段，除非排错或用户明确需要。

场景选择遵循 [SKILL.md](../../SKILL.md) 的路由表；以下说明用于执行，不需要完整展示给用户。

平台约定：不依赖 Windows 的 `py -3`、macOS 的裸 `python3` 或 PATH 别名。预检后将报告的 `python` 一次性设为 `LINGXI_PET_PYTHON`；Windows 的 `scripts/video.cmd` 与 macOS 的 `scripts/video.sh` 都只使用该值。Windows 不直接执行 Bash 的 `mkdir -p`、`&`、`wait`；使用 Python 创建目录与 subprocess 并行管理进程，保留相同门禁。

任务开始解析账号与写入目录，再按场景选择依赖；配置任务无需安装素材工具：

```bash
python scripts/paths.py --pet-id <id> --ensure-user --print
python scripts/check_deps.py --profile config --host --phase prepare
```

| 场景 | profile | 所需依赖 |
| --- | --- | --- |
| 修改人设、复用现有动作编排组合、热重载 | `config` | Python 标准库 |
| 导入帧/GIF/合图、图片分析 | `image` | Pillow、NumPy、packaging |
| 从零创建、补拍动作、处理源视频 | `video` | image 依赖 + requests、opencv-python-headless（cv2）、imageio-ffmpeg（FFmpeg） |
| 色键失败后智能抠图 | `rembg` | image 依赖 + rembg[cpu]、ONNX Runtime；只在回退时准备模型 |
| 直接用 chroma_key_to_gif 读取视频的旧接口 | `legacy` | video 依赖 + MoviePy |

进入对应流程前运行 `check_deps.py --profile <profile> --json`；创建/补拍再加 `--host --phase prepare`，并用 `video_cli.py capabilities` 验证服务能力。素材预检会自动选择已有技能环境，不因新开会话而重新准备环境。报告的 `python` 是实际检查的解释器，后续所有脚本都用它；检查通过后直接执行，不再调用 bootstrap 或申请环境目录写入权限。仅 `install_required: true` 时运行 `bootstrap.py --profile <profile>`，并改用其返回的 `python`。

**解释器固化约定（HARD）**：预检通过后，将报告中 `python` 的绝对路径设置一次为 `LINGXI_PET_PYTHON`，后续包装入口自动复用它；不要裸用 `python3`、`py -3` 或宿主默认解释器。若遇到 `submit_failed: dependency_preflight_failed`，先核对该变量是否仍是预检返回的托管解释器。

宿主身份、桌宠接口或模型缓存失败须按对应检查项处理，不能统称为缺包并重复安装。`prepare` 阶段未运行桌宠只产生提示，不阻断素材制作；热生效前改用 `--host --phase apply` 复检并作为硬门禁。不得因为无关场景依赖缺失阻断当前任务，也不要向用户全局 Python 安装包。

## 权限与写入分段

把生成、抽帧、抠图和 QA 中间产物全部留在 workspace。首次准备或确需补装素材组件时才写 `%LOCALAPPDATA%/lingxi-pet/envs/`（macOS 为 `~/.cache/lingxi-pet/envs/`）；已有健康环境的预检与复用不写环境记录。最终交付时再集中写当前账号的 `accounts/<accountId>/pets/<petId>/user/` 并热生效。受限宿主确实拦截所需操作时，按对应明确目录申请授权；不要仅因路径在 workspace 外就主动申请写权限，也不能保证宿主授权会跨会话保存。仅在宿主支持时使用其授权参数，不在命令中硬编码某一种沙箱策略。不要把多个中间步骤拆成反复写账号目录的操作。

## 事务与受限宿主

主流程遵循“提交优先、清理延后”：原子写成功后不再清理已被替换的临时文件；事务暂存目录和下载残片清理失败不影响已提交的动作、人设或 patch。事务结果的 `transactionCleanup.pending` 表示留下了可检查的暂存目录。

需要从 `user/` 移除旧成品时，技能把它移动到事务备份的 `retired/`，不直接删除。`pet_transaction.py prune` 也只将旧历史移入 `retired-history/`。宿主应提供一个允许技能创建、移动和维护自有临时文件的目录，并通过 `LINGXI_PET_TRANSACTION_DIR` 明确传入；未提供时使用技能默认事务目录。不要使用 `runpy` 垫片或 monkeypatch 绕过宿主删除策略。

OpenCV 是当前视频/色键主流程依赖，不是单纯的加速项。`video_cli.py submit` 会在创建远端任务前自动检查 video 依赖；查询和下载已有任务不因本地图像处理组件缺失而被阻断。

新设备、网络/证书故障、rembg 回退时读取 [dependency-setup.md](dependency-setup.md)。素材环境需要 Python 3.11+；宿主已经提供解释器时优先复用。技能不能自行提供宿主登录、生图/视频权限或桌宠程序。

## 全局约束

- 先解析当前账号，只写允许的 `user/` 文件；不手写 `official/` 或 `runtime/`，中间素材留在 workspace。见 [paths.md](paths.md)。
- 按场景执行对应文档与已有脚本，不绕过素材审核、质量检查和字段契约；具体步骤由场景文档定义。
- 新建宠须有完整六态媒体并通过 readiness；官方叠加宠按官方底座与用户 patch 的合并视角验证。见 [create-custom](../scenarios/create-custom.md) 和 [apply-hot-reload](../scenarios/apply-hot-reload.md)。
- 热生效后复核运行时结果，确认新增动作及面板注册实际生效，才可汇报完成。见 [apply-hot-reload](../scenarios/apply-hot-reload.md)。

## 参考文档的唯一职责

| 文档 | 唯一职责 |
| --- | --- |
| [paths.md](paths.md) | `user/` 白名单与账号隔离路径 |
| [reference-image.md](reference-image.md) | 基准图生成、诊断、确认与主体契约 |
| [material-pipeline.md](material-pipeline.md) | 默认五视频到 actions 的素材流程 |
| [video-generation.md](video-generation.md) | 视频 CLI、`jobs.json` 状态与重试 |
| [qa-rubric.md](qa-rubric.md) | 验收清单，不定义新的执行步骤 |
| [schema.md](schema.md) | pet / sequence / soul 字段契约 |
| [character-config.md](../scenarios/character-config.md) | enrich、soul、信箱的配置入口 |
| [scripts-index.md](scripts-index.md) | 全部脚本一览（用途/参数速查） |
| [delivery-contract.md](delivery-contract.md) | 技能包交付契约（产出物、写入位置、宿主消费） |

需要默认外动作时读取 [extended-action-video.md](extended-action-video.md)；只有编码器不可用或用户明确需要旧兼容时读取 [spritesheet-fallback.md](spritesheet-fallback.md)。

## Windows 编排器进程排查

Windows venv 的 `Scripts/python.exe` 可能是启动器，读取 `pyvenv.cfg` 的 `home` 后派生基础 Python，再等待子进程。两个父子 PID、相同脚本参数、同秒启动，不能证明双实例或 PATH 漂移；检查运行中的 `sys.prefix`、模块路径、父子关系及实际写者后再处置。基础可执行文件路径不等于依赖环境路径。同 workspace 独立 `run` 由操作系统文件锁互斥，退出后自动释放；锁文件保留，不能删除来绕过活跃进程。
