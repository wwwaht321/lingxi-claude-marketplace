---
name: opencore
display_name: 黑苹果 OpenCore 全栈技能
description: 黑苹果 OpenCore 全栈技能（v4.1.0 四模块 + 五项方法增量）：①EFI 配置审计与 kext 版本核验；②安装部署、OpenCore 升级与 kext 版本对齐；③启动故障三路诊断（黑屏/卡死/panic）；④EFI 静态审计与三轴机型选型（核显代次+TDP+macOS 版本资格），含 opcore-simplify 产物复核、SSDT 精准化、电源四件套、NVIDIA/Xe 实验路线选型。触发词：黑苹果、opencore、oc、EFI、config.plist、kext、kext版本、降版、降版核验、panic、黑屏、进不去系统、自动重启、引导失败、ig-platform-id、framebuffer、UHD630、核显、独显、SMBIOS、机型、board-id、SSDT、DSDT、ACPI、pmset、CPUFriend、CFG-Lock、DVMT、OCAux、OCAuxiliaryTools、opcore-simplify、NVIDIA、NullMoth、WhateverXe、NootedGreen、ocvalidate、AMD_Vanilla、Ryzen、U盘安装盘、恢复镜像、SMC插件、Kernel trap、症状速查、两阶段。真苹果不适用；AMD 平台（Zen 1-5）参考 amd-vanilla.md 专项。
version: 4.1.0
---

# 黑苹果 OpenCore 全栈技能（v4.1.0）

> **v4.1.0 变更**（吸收 wwwljxw/hackintosh-efi-builder 方法论，MIT，仅取方法论、
> 其「不给用户做选择题」的沟通规则与用户协作偏好冲突，已弃用）：
> ① AMD 专项 `amd-vanilla.md`（AMD_Vanilla 内核补丁/cpuid 核数/PAT 版本选择）；
> ② U 盘安装盘 `usb-boot-media.md`（恢复镜像双要素 + board-id 对应 + DmgLoading=Signed）；
> ③ 症状速查 `symptom-quickref.md`（15 条 symptom→原因→单变量动作 + 日志判读小抄）；
> ④ nvidia-gpu.md 加「两阶段引导配置法」（GOP 先进安装界面，NVRMFB 批准后再 Block IONDRVSupport）；
> ⑤ desktop-validation.md 加「SMC 插件铁律」（Intel-only/版本一致/Kernel trap 回滚）。
> Windows 双机场景 .ps1 脚本在 `resources/windows/`（仅参考，macOS 侧不走 bcdedit/mountvol）。

四模块分工：

- **模块① 配置审计**：kext 版本核验、双目录对比、组件一致性。
- **模块② 安装部署 / OC 升级**：EFI 生成、kext 版本对齐、升级 SOP。
- **模块③ 启动故障三路诊断**：黑屏 / 卡死 / panic 分诊。
- **模块④ EFI 静态审计与机型选型**（v4.0.0 新增，吸收 hackintosh-efi-audit-tool）：
  config.plist 逐项 ✅/⚠️/❌ 审计、三轴 SMBIOS 选型、opcore-simplify 产物复核、
  SSDT 精准化、电源四件套、NVIDIA/Xe 实验路线选型判断。

## ★ 红线（强制）

1. **EFI 文件红线**：不得随意修改 EFI 内任何文件（config.plist、kext、OpenCore.efi、
   ACPI、Tools、UEFI 驱动），任何写/改/删须先征得用户明确授权；改前必备份
   （如 config.plist.bak）；默认只读诊断。
2. **安全纪律**（动 ESP 之前）：
   - 绝不硬编码盘号，按卷 UUID 或现查 `diskutil list | grep "EFI EFI"`；
   - 改前带时间戳备份（ESP 内 + 工作区各一份）；一次只改一项，报告逐条给依据；
   - 改完必须 `plutil -lint` 校验，**交付前必须过 ocvalidate**（比 plutil 严格得多，
     能抓 quirks/kext 引用/字段类型错误；本机 OpenCorePkg 未克隆时须明示提示，不静默跳过）；
   - 写完 `sync` → 卸载 → 重新挂载 → 复验 SHA（FAT 写缓存）；
   - 改机型/音频/RTC 相关项后必须 Reset NVRAM；
   - 移动/删除 kext 必须同步设 `Enabled=false` 或删条目；
   - **以目标机上真实运行过的 EFI 为准**：部署前先从 ESP/U 盘拉回当前版本与工作区
     diff，**严禁用工作区旧文件盲目覆盖**；
   - 驱动官方 App 会改 `config.plist` 时，运行前必备份，运行后 diff 看它改了什么；
   - 改 plist 优先用 `plutil`/`plistlib`，不要手写替换；解析 config.plist 用
     `plistlib`（`plutil -convert json` 遇 `<data>` 段会报 `invalid object`）。

## 模块① 配置审计

- `resources/kext_version_audit.py`：单目录 kext 版本清单 / 双目录对比（★标降版/缺失/新增）。
  用法：`python3 kext_version_audit.py <OC目录>` 或 `python3 kext_version_audit.py --compare 目录A 目录B`。
- 核验方法：核二进制（kext/Contents/MacOS 的 mtime + SHA256）+ Info.plist 的
  CFBundleShortVersionString，**不核 config 注释**；防升级工具（OCAux）静默降版。
- 已知实锤案例：1.0.8 OCAux 把 IntelBTPatcher/IntelBluetoothFirmware 从 2.5.0 降回 2.4.0
  → macOS 26 下 configd 初始化 Intel USB 蓝牙 DMA 失败 → `IOGMD: not wired for the
  IODMACommand` panic 自动重启。

## 模块② 安装部署 / OC 升级

- 升级 OpenCore 后必做：① 跑模块①双目录对比（拿升级前基线）② `plutil -lint` + ocvalidate
  ③ 核显 DeviceProperties 是否被清空（1.0.8 SimpleKaruzi 曾把 35 项 framebuffer 清成 `{}`
  → 黑屏风险）④ 蓝牙 kext 是否被降版（用户备注：「升级 1.08 注意蓝牙 kext 的降级会导致重启」）。
- EFI 健康套参考：`$HOME/EFI/EFI-510s/OC`（1.0.7，核显 35 项完整、蓝牙 2.5.0）。
- 新建/重装 EFI 走模块④选型。
- **U 盘安装盘**（v4.1.0，详见 `usb-boot-media.md`）：双要素（`EFI` + `com.apple.recovery.boot`，
  缺一不可）、board-id 与目标 macOS 版本匹配（Ventura/Sonoma/Sequoia 对应表，Tahoe【待补】）、
  `DmgLoading=Signed`（Disabled 会导致安装器加载失败）、GPT+FAT32；macOS 侧直接用 OpenCore
  release 的 `Utilities/macrecovery` 下载，Win 侧用 `resources/windows/download-recovery.ps1`。
- **ESP 迁移/启动项**：`LauncherOption=Full` + `ResetNvramEntry.efi --preserve-boot` 防
  Reset NVRAM 丢启动项；双机 bcdedit 先删旧同名条目再新建（BCD 假条目陷阱）。

## 模块③ 启动故障三路诊断

按症状三路分诊（详见记忆 wiki/concepts/黑苹果进不去三路诊断法）：

| 症状 | 查什么 | 典型肇事 |
|---|---|---|
| 黑屏 | 显卡 framebuffer（ig-platform-id 被清空/错误、核显 device-id 仿冒、DVMT） | WhateverGreen 缺失、framebuffer 属性被工具清空 |
| 卡死 | kext / NVMe / ACPI hang（boot-args 加 `-v` 看卡点） | NVMeFix、SSDT 路径错 |
| panic 自动重启 | 读系统卷 `/Library/Logs/DiagnosticReports/*.panic`，三段式 | 降版 kext（IOGMD/DMA） |

- `resources/panic_log_grab.py`：抓 .panic 三段式定位
  （① panic 字符串定子系统 ② Panicked task 定阶段 ③ backtrace 非 com.apple.* kext 定肇事）。
- 判定纪律：区分「推断」与「实锤」；拿到日志前只写推断，拿到后修正为实锤。
- 症状级速查（v4.1.0）：`symptom-quickref.md` 15 条 symptom→原因→单变量动作 +
  取证清单 + `opencore-*.txt` 日志判读小抄；路由仍按本模块三路，速查表负责「定位后
  先试哪一项」。

## 模块④ EFI 静态审计与机型选型（v4.0.0 新增）

来自 hackintosh-efi-audit-tool（RansonLion，v1.0.1），核心原则：

- **第一原则：机型选型 = 三轴匹配**：轴一 核显代次（必须 = 物理核显代次，虚高 →
  CoreML 挑错 kernel → gpuRestart 睡死）；轴二 TDP 档位（必须 = CPU 真实 TDP，过高风扇
  狂转/过低降频）；轴三 macOS 版本资格（Tahoe 只支持 16,1/16,2/16,4 + 台式机
  iMac20,1/20,2、MacPro7,1，其余机型止步 Sequoia）。
- **第二原则：工具结论默认待复核**。opcore-simplify 不做 macOS 版本资格过滤（轴三），
  也看不见 BIOS 状态与本机 DSDT；10 代起核显代次与 CPU 世代脱钩，凡「按 CPU 世代映射」
  的输出必须人工复核。
- 四条高频纠错：① 16,2=Ice Lake/Gen11/Tahoe✅ 与 16,3=CFL-U 15W/Gen9.5/Tahoe❌ 极易弄反；
  ② 不按 CPU 世代挑机型；③ 10 代 Comet Lake-U 在 Apple 产品线无真身（退回 CFL-U 族：
  15W→15,4/16,3，28W→15,2）；④ NVIDIA/Xe 实验路线 ≠ 稳定日常方案。

脚本（均在 resources/，仅标准库，只读，支持 `--json` 机器可读输出 exit 0/2）：

| 场景 | 命令 |
|---|---|
| 审计现有 config.plist | `python3 resources/efi_config_audit.py <config.plist>`（自动判平台，✅/⚠️/❌ 分级） |
| 复核 opcore-simplify 产物 | `python3 resources/audit_opcore_result.py <OpCore-Simplify目录>`（装机前可用，传 Results/ 与 SysReport/ 的父目录；或 `--config` + `--report` 直传） |
| 三轴选机型 | `python3 resources/recommend_smbios.py --cpu i7-10510U --igpu "UHD 620" --os ventura --platform laptop`（`--os tahoe` 做轴三过滤；机型库 `models.json`） |
| 跨平台硬件采集 | `python3 resources/collect_hw.py`（Windows/macOS/Linux 只读命令集） |

7 阶段引导流程：Phase 0 环境判定 → Phase 1 硬件采集（5 批、每轮 ≤4 问）→ Phase 2 三轴
选型 → Phase 3 SSDT 审计（逐项对照本机 DSDT）→ Phase 4 电源四件套（pmset/CPUFriend/
CFG-Lock/DVMT）→ Phase 5 外设验收 → Phase 6 回归巡检。每阶段结束落盘进度，支持跨会话
断点续做。

按需加载的 references（在 resources/references/，不要一次全读）：

- `smbios-selection.md` 三轴决策表（选型必读）
- `intake-questions.md` 分批提问模板 + 三平台采集命令
- `opcore-simplify-review.md` 工具输出复核清单 + 已知误判
- `ssdt-audit.md` 逐 SSDT 审计判据
- `power-management.md` pmset/CPUFriend/CFG-Lock/DVMT
- `peripheral-checklist.md` 外设验收清单
- `nvidia-gpu.md` NullMoth NVIDIA Turing+ 实验路线（仅 Sequoia，含 v4.1.0 两阶段引导配置法）
- `amd-vanilla.md` AMD Zen 1-5 内核补丁专项（AMD_Vanilla/cpuid/PAT 版本选择，v4.1.0 新增）
- `usb-boot-media.md` U 盘安装盘制作与 ESP 迁移（board-id/DmgLoading，v4.1.0 新增）
- `symptom-quickref.md` 症状速查 + 日志判读小抄（v4.1.0 新增）
- `gen12-xe.md` WhateverXe/NootedGreen 11/12 代 Xe 核显实验路线
- `desktop-validation.md` 台式机（iMac/Mac mini/Mac Pro）选型与审计
- `laptop-pitfalls.md` 按症状排障手册
- `case-dell-5498.md` 完整真实案例

配置级冲突检查：WhateverGreen 与 WhateverXe **不可同时启用**（项目明文互斥）；
识别到 NVIDIA Turing+ 或 11/12 代 Xe 核显时，脚本会提示对应实验路线检查项。

### 与独立技能 hackintosh-efi-audit-tool 的分工

opencore 侧重「故障域 + 升级域 + 静态审计」；hackintosh-efi-audit-tool 侧重「从零引导
装机 + 硬件采集 + 外设验收」。两者共享同一套脚本（本技能 resources 内已内嵌一份副本，
不依赖对方目录存在）。涉及「新装/选型/外设验收」优先读 audit-tool 技能；涉及
「进不去/panic/升级/降版/审计现有 EFI」用本技能。

## 配套 MCP 连接器

`28pihb`（opencore-mcp，stdio，$HOME/mcp-servers/opencore-mcp/，mcp 2.3.0 现代协议），
6 tools：oc_audit_config / oc_kext_audit / oc_grab_panic / oc_component_check /
oc_diff_config / oc_config_audit（模块④静态审计）。
宿主 lingxi-app-server 1.0.0 的 `tools/list` 会误报 EOF（非致命，call 可用）；
脚本亦可 CLI 直跑兜底。

## 参考文档

- SukkaW《黑苹果安装指南》：https://github.com/SukkaW/OpenCore-Document-zh_Hans
- 官方权威：https://github.com/acidanthera/OpenCorePkg（各 version 的 OpenCore 文档）
- 版本边界：SukkaW 文档主版本 0.9.4，1.0.x 语义以 OpenCorePkg 官方文档为准。
