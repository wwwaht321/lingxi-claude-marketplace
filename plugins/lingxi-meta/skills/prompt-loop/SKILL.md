---
name: prompt-loop
description: 提示词优化回流：用户在灵犀输入框输入以「优化：」「先优化」「提示词优化」开头的一句话后，先把其中目标提示词送去 Prompt Optimizer（MCP 连接器 + 桌面源 + Agnes 3.0 Flash）做一轮优化，再把优化后的提示词粘贴回灵犀聊天输入框，用户审阅后按回车发送即由 Agent 直接执行。触发词：优化：、先优化、提示词优化、优化提示词、回流优化。
---

# 提示词优化回流（prompt-loop）

## 用途
用户在灵犀输入框输入带触发前缀的消息后，先把其中的"糙提示词"送去 Prompt Optimizer（MCP 连接器 + 桌面数据源 + Agnes 3.0 Flash）做一轮优化，再把优化后的提示词**键入灵犀聊天输入框**，用户审阅后按回车发送、由 Agent 直接执行。实现"输入框内一键优化回流"，无需用户离开对话。

## 触发条件（必须同时满足，防死循环）
- 用户消息以以下前缀之一开头：`优化：` `优化:` `先优化` `提示词优化`
- 且消息中该前缀之后仍有实质内容（待优化的目标提示词）
- 不带前缀的消息**绝不**自动进入本流程（回流进来的优化后提示词不带前缀，天然不会二次优化）

## 工作流
1. **提取目标**：去掉触发前缀，剩余部分即 targetPrompt。若目标本身已是结构化长提示词（含明确角色/任务/约束/格式段落），跳过优化直接执行，并向用户说明。
2. **打开桌面数据源**（connector_exec → id=`prompt-optimizer`）：
   - `po_sources_open`，sourceId=`desktop-1cb1f4d4ee3fe0c6182f8aad16ec5352cf6b6add45ac0c8f5e47c47a45e4c6c3`，access=`write`
   - 若返回 CONNECTION_CLOSED/SOURCE_NOT_READY，重开一次；仍失败则提示用户启动 /Applications/PromptOptimizer.app 后重试
3. **跑优化**：
   - `po_runs_start`：kind=`optimize`，request=`{"modelKey":"agnes-3.0-flash-custom","optimizationMode":"user","targetPrompt":"<第1步提取的文本>"}`，requestKey 用新 UUID，expectedRevision 用上次返回的 revision（首轮可先 `po_query` models/getEnabledModels 取 revision）
   - `po_runs_get` 轮询（间隔 3-5 秒）直至 status 为 succeeded/failed
   - 取 `output` 字段为优化后提示词
4. **贴回输入框**（connector_exec → id=`macos-mcp`，已实测验证 2026-12-04）：
   - **窗口状态预检（必须，防最小化/后台）**：`Snapshot`；若灵犀窗口不是 Focused Window 或在 Dock（被最小化），先 `App` mode=`switch` name=`WPS 灵犀` 唤回前台并重新 `Snapshot`。`App switch` 对最小化窗口可直接恢复，无需让用户手动操作
   - **动态定位输入框（禁止硬编码坐标）**：从 `Snapshot` 里找 `AXButton agnes-3.0-flash`（模型选择器）坐标 (X,Y)，输入框键入点 ≈ [X-190, Y-30]；找不到时退而用 `AXButton 语音输入` (VX,VY)，键入点 ≈ [VX-225, VY-30]。历史实测：模型选择器 [843,883]→键入 [650,855]✅；窗口被用户移动后 [1584,886]→键入 [1394,856]（偏移量稳定）
   - 检查输入框现状：**若已有用户草稿文字，停止并询问用户是否覆盖**（用 ask_user_question）
   - `Type` 工具键入（先点击目标坐标再键入，生成中也可用）：`loc=<动态算出的键入点>`、`text=<优化后提示词>`
   - 严禁点按 `AXButton 停止生成`/`发送` 坐标（≈模型选择器 X+120, Y+3）；**绝不用 press_enter**
   - 可选：`Snapshot`（use_vision=true）核验输入框内容
5. **收尾**：`po_sources_close`；回复用户："优化完成，已贴入输入框，请审阅后按回车发送"。附 1-2 句说明优化要点（新增了什么约束/结构）。

## 安全与边界
- 绝不对回流消息自动按回车（不用 press_enter）——发送权永远在用户手里
- 优化调用失败（模型不可用/超时）时不粘贴，直接把原始目标执行掉或告知用户
- 每次会话首次使用本流程前确认桌面源可用；desktop sourceId 若变化（重装应用），先 `po_sources_list` 重取
- 用户随时可能最小化/移动灵犀窗口，因此每次贴回前必走"窗口预检 + 动态定位"，不得复用上一轮的坐标
- 剪贴板会被本流程占用一次，属正常现象，无需提醒

## 快速命令序列（复制即用）
```
po_sources_open → po_runs_start(optimize) → po_runs_get×N → App switch + 动态定位 → Type(键入点, text=优化结果) → po_sources_close
```

## 已验证事实（2026-12-04）
- 灵犀生成中输入框仍可键入；输入框有内容时右下角按钮由"停止生成"变为"发送"
- 输入框 webview 的 AX 树不暴露文本域，但 macos-mcp `Type`（点击+键入）可直达，无需剪贴板
- macos-mcp `App switch` 可把被最小化到 Dock 的灵犀窗口唤回前台（实测：窗口恢复为 Active 且元素坐标齐全）
- 窗口坐标会随用户移动/布局变化，键入点必须每次动态计算：`agnes-3.0-flash` 选择器 (X,Y) → [X-190, Y-30]；偏移量在同一版本 UI 内稳定，但换版本后需重新校准
