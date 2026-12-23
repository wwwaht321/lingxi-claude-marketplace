# 按需准备依赖

配置/组合/热重载仅需 Python 3.9+ 标准库；图片及素材环境需 Python 3.11+。优先使用宿主提供的 Python，不假设新设备有 `python` 命令或 pip。宿主未提供且设备未安装时，先明确缺少运行时，不能通过安装 Python 包补齐。

## 独立环境

在技能根目录运行（宿主应把 `python` 替换为实际解释器路径）：

```bash
python scripts/check_deps.py --profile config --host --phase prepare
python scripts/check_deps.py --profile image --json
python scripts/check_deps.py --profile video --host --phase prepare --json
```

素材预检会自动选择当前平台、架构和 Python 主次版本对应的已有技能环境，或宿主通过 `LINGXI_PET_ENV_DIR` 指定的目录；不安装、不下载、不更新环境记录。`python` 字段返回实际检查的解释器，后续命令中的 `python` 均替换为该路径。检查通过就直接复用，不要每次新会话都运行 bootstrap 或申请环境写入授权。显式目录未准备时明确报错，不退回宿主环境。

只有报告 `install_required: true` 时才运行 `python scripts/bootstrap.py --profile <profile>`，然后改用 bootstrap 返回的 `python` 路径。`ok: false` 不一定是缺包：登录身份、桌宠接口、模型缓存等检查失败应分别处理。示例中使用已通过预检的解释器：

```bash
python scripts/check_deps.py --profile video --host --phase prepare --json
python scripts/video_cli.py capabilities
python scripts/ffmpeg_runtime.py -- -i source.mp4 frames/f_%04d.png
```

bootstrap 的 `--run scripts/<脚本>.py ...` 仍可用于准备环境后直接执行；已有环境检查通过时跳过 pip、版本记录写入及字节码缓存。bootstrap 内部使用 `check_deps.py --current-python` 固定验证选中的环境；普通会话预检不加此参数。

抽帧前创建输出目录。配置场景直接复用当前解释器，不创建虚拟环境。其他 profile 的包安装在 macOS 的 `~/.cache/lingxi-pet/envs/<平台-架构-Python版本>/` 或 Windows 的 `%LOCALAPPDATA%/lingxi-pet/envs/<平台-架构-Python版本>/`；宿主可用 `LINGXI_PET_ENV_DIR` 或 `--env-dir` 指定专用位置。不得指向用户全局环境。失败可重复执行；pip 缓存和已安装组件保留。Python 环境安装不需要 Homebrew 或编译器，也不需要管理员权限；Windows 补装系统运行库可能需要管理员权限；只安装 wheel，目标平台没有 wheel 时明确失败，避免隐式源码编译。

`config` 无第三方包；`image` 使用 Pillow、NumPy 和版本检查所需的 packaging；`video` 追加 requests、opencv-python-headless、imageio-ffmpeg。OpenCV 使用无 GUI 版本，专用环境内不要同时安装 opencv-python。FFmpeg 优先复用环境变量指定路径、PATH 或 imageio-ffmpeg 内置二进制；所有默认抽帧通过 ffmpeg_runtime 入口。默认视频预览也使用 OpenCV，MoviePy 只在 `legacy` profile 内。

## 先检查宿主，再提交视频

`check_deps.py --profile video --host --phase prepare` 检查 SESSION_ID、TMP_LX_UUID，不输出凭证；桌宠 MCP 未运行只记提示，不影响素材生成。热生效前使用 `--phase apply`，此时 MCP 端口/鉴权文件未就绪才是硬错误。文件就绪不等于服务可达；账号仍由 `paths.py` 验证，视频服务权限与网络仍需 `video_cli.py capabilities` 实测。生图能力由宿主工具确认。准备阶段的必需项失败须在提交付费/耗时生成任务前处理。

## 智能抠图回退

主色键失败且决定采用 rembg 时，才执行：

```bash
python scripts/bootstrap.py --profile rembg --prepare-model
python scripts/check_deps.py --profile rembg --load-model --json
```

默认模型统一为 `isnet-general-use`。缓存遵循 rembg 的 `U2NET_HOME`，默认 `~/.u2net`；不再使用 `~/.rembg/models` 或把 u2net 的大小当作默认模型大小。下载前说明将安装 CPU 推理组件与模型，体积依实际模型/平台而定；后续复用缓存。`bootstrap.py --profile rembg` 默认准备 Python 依赖，模型文件在首次使用时由 rembg/pooch 自动懒加载下载；若需提前下载并验证可加载，使用 `--prepare-model`。`check_deps.py` 在未传 `--load-model` 时只做信息提示，不阻断环境就绪状态。

**模型选型与 Alpha Matting 指引（经验法则）**：
- **二次元 / 平涂 / 卡通风格**：强烈推荐使用 `--model isnet-anime` 并显式关闭 alpha matting（`--no-alpha-matting`）。实测表明二次元浅色角色在默认 matting 算法下容易大面积半透明化（甚至腿部/身体残缺），关闭 matting 后实心二次元轮廓表现极佳。
- **写实 / 真实毛发风格**：推荐使用默认模型 `isnet-general-use`，并保持开启 alpha matting 进行毛发边缘平滑过渡。
- 准备、预检与 cutout 必须使用同一模型名与 matting 参数。

## 网络、版本与宿主交付

保持 HTTPS 证书验证。企业代理环境可按需 `bootstrap.py --profile video --system-trust` 安装 truststore，或配置受信任的 REQUESTS_CA_BUNDLE/SSL_CERT_FILE；不要用关闭验证或 trusted-host 绕过证书。pip 下载使用宿主配置的受信任索引，不在技能内硬编码未经维护的镜像。

版本范围有检查，但它们不是多平台经过测试的精确锁文件。bootstrap 仅在实际创建、安装或准备模型后把版本记录到环境内的 `installed.txt`，并写 `last-check.json`；复用时不更新这些文件。记录用于诊断，不等同于跨平台兼容承诺。宿主后续要提供可直接运行的解释器、按 OS/架构/Python 版本验证的 wheel 离线包及可信下载源；这些不能仅靠 skill 实现。离线索引可由宿主通过 PIP_NO_INDEX、PIP_FIND_LINKS 注入，仍使用同一安装入口。

可用 `--lock-file <精确版本文件>` 固定安装组合。发布准备可用 `--export-wheelhouse <目录>` 导出当前专用环境的 wheel、requirements.lock.txt 和 SHA-256 清单；应使用干净的目标平台环境并先运行回归测试，再导出。离线重放设置 PIP_NO_INDEX=1、PIP_FIND_LINKS=<目录>，并传 `--lock-file <目录>/requirements.lock.txt`。wheel 包仅覆盖 Python 依赖及 imageio 内置 FFmpeg，不包含 Python 解释器、rembg 模型或宿主程序。复用含其他 profile 的环境会把这些已安装包也包含在导出中。

仓库内 `requirements/locks/video-macos-arm64-py312.txt` 是本次已实测的视频主流程组合，适用于 macOS 14+ / arm64 / Python 3.12。Windows、Intel Mac、其他 Python 版本不自动套用此文件。

## Windows 原生库加载失败

OpenCV / ONNX Runtime / rembg 导入出现 DLL load failed、WinError 126/193 等错误时，预检返回 windows_native_dependency，提示检查 Python/依赖的 x64 或 ARM64 架构，并安装或修复匹配架构的 Microsoft Visual C++ 运行库。该提示是排查方向，不代表已确定唯一缺失 DLL；不要通过反复 pip 安装或下载来历不明的 DLL 处理。OpenCV 在 Windows N/KN 或 Server 上还需要检查媒体组件。

参考：[Microsoft 运行库](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)、[OpenCV Windows 导入说明](https://pypi.org/project/opencv-python-headless/)、[ONNX Runtime 安装要求](https://onnxruntime.ai/docs/install/)。Windows 真机验收仍需验证安装、导入、抽帧、色键、模型推理和热重载，模拟错误分类测试不替代真机测试。

video_cli.py submit 自动进行 video 依赖预检，失败在调用远端 API 前返回单个 JSON，包含 preflight 检查报告。缺少 requests 时入口仍能返回结构化错误。query/recent/capabilities 只需要视频接口本身可用，不要求本地 OpenCV 等素材组件，避免阻断已提交任务的查询与恢复。

Windows 使用 64 位 Python 3.11/3.12；已核对 x64 / 3.12 发行包，未承诺 32 位或原生 ARM64 素材环境。中文路径及输出采用 UTF-8。包装入口支持 LINGXI_PET_PYTHON（宿主解释器）及 LINGXI_PET_ENV_DIR（独立环境目录）；跨平台复用通过 video_entry.py，不会静默安装组件或切换到用户全局环境。
