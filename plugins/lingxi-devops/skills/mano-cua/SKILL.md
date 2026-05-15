---
name: mano-cua
description: 桌面 GUI 自动化技能，基于 Mano-P 视觉语言动作（VLA）模型，通过自然语言驱动跨平台图形界面操作。适用于：(1) 用户要求 AI 代为操作桌面软件、点击按钮、填写表单等 GUI 自动化任务；(2) 用户描述的任务需要视觉屏幕交互且无法通过纯文本/CLI 完成；(3) 需要跨应用、跨系统的数据整合与操作自动化；(4) 用户提到"Mano-P""mano-cua""GUI 自动化""屏幕操作""帮我操作电脑""帮我点开"等关键词。不适用于：纯文本/代码生成任务、浏览器自动化（使用 browser 技能）、Office 文档操作（使用对应 docx/xlsx/pptx 技能）。注意：运行时会将屏幕截图发送到 mano.mininglamp.com 云端进行视觉推理，存在隐私风险，不宜用于含敏感信息的场景。
---

# Mano-CUA

桌面 GUI 自动化工具，通过自然语言驱动屏幕点击、输入、滚动、拖拽等操作。

## 前置条件

- 系统已安装 mano-cua CLI v1.0.7（通过 Homebrew: `brew install HanningWang/tap/mano-cua`）
- macOS / Windows / Linux 图形桌面环境
- 已配置权限：屏幕录制、辅助功能、摄像头（TCC 数据库已注入）

## 使用方式

### CLI 方式（推荐）

```bash
# 执行任务
/usr/local/bin/mano-cua run "任务描述"

# 停止当前任务
/usr/local/bin/mano-cua stop
```

### App 方式（GUI 面板）

```bash
# 通过 open 启动（TCC 权限绑定到 app bundle）
open -a "Mano-CUA" --args run "任务描述"
```

### 示例

```bash
mano-cua run "打开微信，找到某人的聊天窗口，告诉他会议推迟到明天"
mano-cua run "在小红书搜索 AI 新闻并展示第一条帖子"
mano-cua run "打开计算器并计算 123 * 456"
```

## 工作原理

每一步捕获当前屏幕截图，发送至云端混合视觉模型（mano.mininglamp.com）决定下一步操作：

- **Mano 模型** — 处理轻量级、直接性任务，响应快速
- **Claude CUA 模型** — 处理需要深度推理的复杂任务
- 系统根据任务复杂度自动选择模型

## 支持的操作类型

点击、输入文字、快捷键、滚动、拖拽、鼠标移动、截图、等待、启动应用、打开 URL

## 重要约束

- 运行期间**不要使用鼠标或键盘**，否则可能导致不可预期行为
- 每台设备同时只能运行**一个任务**，需先 `mano-cua stop` 再启动新任务
- 仅支持**主显示器**（多屏环境下操作限制在主屏）

## 权限配置

mano-cua 需要以下系统权限（TCC）：

| 权限 | TCC Service | 状态 |
|------|-------------|------|
| 屏幕录制 | kTCCServiceScreenCapture | 已注入用户级+系统级 |
| 辅助功能 | kTCCServiceAccessibility | 已注入用户级+系统级 |
| 摄像头 | kTCCServiceCamera | 已注入用户级+系统级 |

- 权限绑定到 app bundle: `/Applications/mano-cua.app`（Bundle ID: `ai.mininglamp.mano-cua`）
- 通过原生 C wrapper 编译的 Mach-O 可执行文件（非 shell 脚本），确保 code signing 正确绑定
- 用户级 TCC: `~/Library/Application Support/com.apple.TCC/TCC.db`
- 系统级 TCC: `/Library/Application Support/com.apple.TCC/TCC.db`
- TCC 数据库已备份（.bak 文件）

## App Wrapper 说明

`/Applications/mano-cua.app` 是为 TCC 权限管理创建的 app wrapper：
- `Contents/MacOS/run` — 原生 C 编译的 Mach-O 可执行文件，转发参数到 `/usr/local/bin/mano-cua`
- `Contents/Info.plist` — 包含 bundle ID 和权限描述
- Ad-hoc code signed，CDHash: `3f6b88cf5a27048b43a68a35c1c2e4539ddfe660`

## 隐私与安全

- **发送内容**：主显示器截图 + 任务描述（发送至 mano.mininglamp.com）
- **不发送内容**：本地文件、剪贴板、系统凭据
- **无需 API Key**：客户端通过本地生成的设备 ID（`~/.myapp_device_id`）标识身份
- **完全开源**：客户端源码可审计，Homebrew formula 从公开源码构建

## 参考资源

- 项目主页：https://github.com/Mininglamp-AI/Mano-P
- Skill 源码：https://github.com/HanningWang/mano-skill
- ClawHub：https://clawhub.ai/HanningWang/mano-cua
- 联系邮箱：model@mininglamp.com