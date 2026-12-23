# U 盘安装盘制作（恢复镜像 + board-id）

> 源自 wwwljxw/hackintosh-efi-builder SKILL.md §5.1（2026-11-24 摘录）。
> 核心立场：**U 盘是安装专用介质，装好后按模块②迁移 EFI 到内置硬盘 ESP。**

## 一、双要素规则（缺一不可）

能安装 macOS 的启动 U 盘必须同时有：

1. `EFI\`（OpenCore 引导）
2. `com.apple.recovery.boot\`（目标 macOS 版本的官方恢复镜像：
   `BaseSystem.dmg` + `BaseSystem.chunklist`，或 `RecoveryImage.dmg` + `.chunklist`）

**先定目标 macOS 版本，且与 EFI 的 kext/补丁适配范围一致**——恢复镜像版本 ≠ 目标版本
会导致装出别的系统或安装失败。

## 二、board-id 与 macOS 版本对应（builder 原文；执行前以 Dortania 当期文档核对）

| macOS | board-id |
|---|---|
| Ventura 13 | `Mac-B4831CEBD52A0C4C` |
| Sonoma 14 | `Mac-827FAC58A8FDFA22` |
| Sequoia 15 | `Mac-7BA5B2D9E42DDD94` |
| 通用写法 | `-m 00000000000000000` |
| Tahoe 16 (macOS 26) | 【待补】源仓库未覆盖，以官方/Dortania 为准 |

## 三、下载工具（macOS 侧直接跑，不依赖 Windows）

- 用 OpenCore 官方 release 里的 `Utilities/macrecovery`（需 Python 3 + 联网）：
  ```bash
  python3 <OpenCore-Pkg>/Utilities/macrecovery/macrecovery.py \
    -b <board-id> -o ./recovery
  ```
- builder 仓库的 `download-recovery.ps1` 是 Windows 侧封装，仅 Win/Mac 双机场景用
  （见 `resources/windows/`）。

## 四、U 盘与 config.plist 硬性要求

- 分区：GPT；文件系统 FAT32（大 U 盘需用工具格式化出 FAT32）。
- 根目录放 `EFI` 与 `com.apple.recovery.boot` 两个目录。
- `Misc→Security→DmgLoading = Signed`（设 `Disabled` 会导致安装器/恢复镜像无法加载）；
  `SecureBootModel = Disabled`；`UEFI→Drivers` 必须含 `HfsPlus.efi`。

## 五、校验与交付

1. 下载后 `.dmg` 与 `.chunklist` 大小非 0；记录目标版本、board-id、下载时间、
   文件大小/SHA256 到 `reports/sources.md`。
2. 启动 OpenCore 后菜单应出现 `macOS Base System (External)`（或 `Install macOS ...`）项。
3. 首次进恢复环境后，先在「磁盘工具」把目标盘抹成 APFS（GUID），再安装。
4. BIOS 选该 U 盘的 UEFI 项启动（Legacy 不行）。

## 六、ESP 迁移（装完后的收尾，模块②）

- macOS 侧：`diskutil list | grep "EFI"` 找 ESP（绝不硬编码盘号）→ 整份备份 `ESP/EFI`
  → 只写 `EFI/OC` 与 `EFI/BOOT/BOOTx64.efi`，不碰其他厂商目录（双机不碰 `EFI/Microsoft`）
  → 改机型/音频/RTC 相关项后 Reset NVRAM。
- `Misc→Boot→LauncherOption = Full`：OpenCore 自行向固件注册第一启动项，
  防 Reset NVRAM 后启动项丢失；配 `ResetNvramEntry.efi` 的 `--preserve-boot`。
- Windows 双机：`bcdedit` 先删旧同名 `OpenCore` 条目再新建（BCD 缓存可能残留假条目，
  只查「名字存在」会误判），路径 `\EFI\OC\OpenCore.efi`，`displayorder ... /addfirst`。
  若重启直接进了 Windows：多半是 NVRAM 被重置、固件回退 → 重跑部署脚本，
  并确认 `LauncherOption=Full`。
