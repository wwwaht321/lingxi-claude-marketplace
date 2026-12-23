# 症状速查表（symptom → 原因 → 单变量动作）

> 源自 wwwljxw/hackintosh-efi-builder references/troubleshooting.md（MIT，2026-11-24 摘录），
> 按 macOS 侧适配微调。定位路由仍按「三路诊断法」（黑屏/卡死/panic）记忆页，
> 本表是症状级速查；**动作一次只做一项**，改前必备份。

## 一、15 条症状速查

| # | 症状 | 常见原因 | 单变量动作 |
|---|---|---|---|
| 1 | OC 菜单都不出现，直接进别的系统 | 固件启动项丢失（Reset NVRAM / BIOS 更新 / 换盘） | 重建固件启动项（见 usb-boot-media §6）；确认 `LauncherOption=Full`；BIOS 里把 OpenCore/磁盘设首位 |
| 2 | 卡 `EXITBS:START` | Booter quirks 不匹配 | 依次试：`SetupVirtualMap` → `DevirtualiseMmio` → `RebuildAppleMemoryMap`/`EnableWriteUnprotector`（二选一不要同开）→ `ProvideCustomSlide` |
| 3 | 卡 `PCI configuration begin` | ReBAR / 大 BAR / `ResizeAppleGpuBars` | `ResizeAppleGpuBars=0`；BIOS 关 Above 4G / ReBAR 对比测试 |
| 4 | 卡 `AppleACPICPU` / ACPI 阶段重启 | CPU 补丁/核心数不对（AMD） | 核对 `cpuid_cores_per_package` 与实际核数；`ProvideCurrentCpuInfo=true`（见 amd-vanilla.md） |
| 5 | 卡 `[EB\|...]` / `Waiting for root device` | 磁盘/NVMe 驱动、USB 映射 | 加 NVMeFix；换到 SATA/其他 NVMe 测试；检查 USB 映射 |
| 6 | 卡 `AssertMacros: consoleUsersPropertyObject ... Users() -> 0x0` | 无帧缓冲：屏蔽了 `IONDRVSupport` 但第三方显卡驱动未生效 | 关掉 `Kernel→Block` 中 `com.apple.iokit.IONDRVSupport`，用原生 UEFI GOP 进系统后再装/修驱动（N 卡两阶段法见 nvidia-gpu.md §四） |
| 7 | `Kernel trap type = 13 (general protection)` / `14 (page fault)`、nested panic，刚加了 SMC 相关 kext | 可能（未逐一证实）：AMD 上加了 Intel 专用 `SMCProcessor`；`SMCSuperIO` 与 VirtualSMC 版本不一致；`SMCSuperIO` 对该主板芯片访问异常 | 移除新加的 SMC 插件只留 `VirtualSMC` 本体复测；恢复后再按「版本一致」逐个单独加入 |
| 8 | panic backtrace 指向某 kext | 该 kext 冲突/版本不匹配 | 日志确认其注入；`Enabled=false` 二分定位 |
| 9 | 安装器/恢复镜像打不开、`Failed to load image` | `DmgLoading=Disabled` | 设 `Signed` |
| 10 | 键盘灯不亮 / USB 无响应 | USB 映射缺失或端口超限 | USBToolBox 重新映射；`XhciPortLimit` 仅 macOS 11.3 以下有效 |
| 11 | 进系统后无硬件加速 / 分辨率低 | 独显无驱动 | 回兼容性判定：确认原生支持或第三方驱动是否已装并启用 |
| 12 | iServices 登录失败 | SMBIOS 无效/重复 | 本地重新生成序列号/MLB/UUID/ROM（macserial/GenSMBIOS），确保 en0 内建 |
| 13 | Wi-Fi / 蓝牙不工作 | kext 版本与 macOS 不匹配 | 对照 kext 支持矩阵；AirportItlwm 与 itlwm 二选一 |
| 14 | 睡眠后黑屏 / 掉卡 | USB / 显卡驱动限制 | 先 `pmset -a sleep 0 hibernatemode 0` 禁睡眠保稳定 |
| 15 | 重启直接进 Windows（双机） | NVRAM 被重置、固件回退 | 重跑 ESP 部署脚本；确认 `LauncherOption=Full` |

## 二、取证清单（让用户提供，拿到前只写推断）

1. 屏幕照片（完整 panic 或 verbose 最后 20 行）；
2. ESP 根目录 `opencore-*.txt`（需 `Misc→Debug→Target` 开启文件日志，如 `67`）；
3. 最近一次改了什么（kext / 配置 / 驱动安装）；
4. 对比「最后一次成功日志」与「失败日志」差异（kext 列表、补丁、Block）。

## 三、日志判读小抄

- `Prelinked injection X.kext () - Success`：X **真的被注入了**；没出现 = 没加载；
- `Should boot from N. <名称>`：用户选了哪个菜单项（`Reset NVRAM` 会清固件变量）；
- `Deleting ...:BootOrder... OK`：固件启动顺序被清空；
- 日志末行是 `EXITBS:START`：OpenCore 已交棒内核，后续问题在 macOS 内核/kext 阶段
  （转模块③ panic 分支 / 本表 6/7/8 条）。

## 四、排障循环（每轮固定四步）

拿证据 → 定位（本表）→ **单点修改**（改前备份）→ `ocvalidate` 必须 `No issues found`
→ 部署 → 重启验证。不凭记忆编造 kext 版本、哈希、序列号。
