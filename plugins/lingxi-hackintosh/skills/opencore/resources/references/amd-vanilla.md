# AMD 平台专项（AMD_Vanilla 内核补丁路线）

> 适用：AMD Ryzen（Zen 1-5）黑苹果。本技能原 description 将「AMD 平台」列在排除项，
> v4.1.0 起 AMD 专项以本文件承接。内容源自 wwwljxw/hackintosh-efi-builder（MIT），
> 未经本机实测的部分按要求标注「未证实」。

## 一、内核补丁（AMD-OSX/AMD_Vanilla 对应分支）

| 项 | 要求 | 说明 |
|---|---|---|
| `cpuid_cores_per_package` | **四条按实际核数修改** | 核数填错 → 卡在 `AppleACPICPU`/ACPI 阶段重启（见 symptom-quickref.md 第 4 条） |
| `ProvideCurrentCpuInfo` | `true` | — |
| `DummyPowerManagement` | `true` | — |
| `AppleMCEReporterDisabler` | 加 | 防 MCE 报错重启 |
| 新平台（AM5 等） | `DevirtualiseMmio` / `SetupVirtualMap` / `AllowRelocationBlock` 组合 + IOPCIFamily `probeBusGated` 补丁 | **未逐一证实**：以 Dortania 当期指南与对应主板社区 EFI 为准，不确定处标注「未证实」 |
| PAT 补丁 | **N 卡选 Algrey/Zormeister 版**；Shaneee 版会让 NVIDIA 卡无法启动 | 走 NVIDIA 路线时 PAT 版本是关键变量，单独立项测试 |

## 二、与 Intel 路线的差异（必守）

- **SSDT**：Intel 加 `SSDT-PLUG`；**AMD 不要 SSDT-PLUG**（核心数由内核补丁 `cpuid_cores_per_package` 承担）。
- **SMC**：`SMCProcessor` **仅 Intel 可用，AMD 上不要加**；`AMDRyzenCPUPowerManagement` /
  `SMCAMDProcessor` 新平台不稳定，**默认不启用**；SMC 插件加入纪律见
  desktop-validation.md「SMC 插件铁律」。
- **网卡**：AMD 主板常见 Realtek RTL8125/8111 板载 → RealtekRTL8111；要 WiFi 换 Broadcom
  卡（FV-T919 / BCM94360CD）走原生，或 Intel 卡走 AirportItlwm（版本须匹配 macOS）。
- **声卡**：AMD 平台麦克风常不可用（codec 支持缺口），按 AppleALC layout 实测为准。
- **独显**：AMD Polaris/Navi 系免驱（WhateverGreen）；MacPro7,1 路线必须有 AMD 独显。

## 三、AM5 平台固件红线（与 nvidia-gpu.md 交叉）

- 走 NVIDIA 驱动路线的 AM5 机器：OpenRuntime 必须带 **`DisableVariableWrite`**
  （v1.14.3 起修复「macOS 可写主板固件致变砖」问题）。
- Ryzen 7000/8000/9000 升级驱动或 OC 前先确认此项在位。

## 四、排障单点归因顺序（AMD 常见）

1. 卡 `AppleACPICPU`/ACPI 重启 → 先查 `cpuid_cores_per_package` 四条与实际核数；
2. 再查 `ProvideCurrentCpuInfo` / `DummyPowerManagement`；
3. 新平台卡 `PCI configuration begin` → 查 DevirtualiseMmio/SetupVirtualMap 组合与 BIOS Above 4G/ReBAR；
4. panic backtrace 指向某 kext → 禁用该 kext 二分定位（纪律：一次一个变量）。

> 来源：wwwljxw/hackintosh-efi-builder SKILL.md §1/§2/§4「AMD 专项」（2026-11-24 摘录）。
