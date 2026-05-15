---
name: desktop-control
description: macOS 桌面自动化控制。通过 Python API 操作鼠标、键盘、剪贴板、窗口和应用，截取屏幕截图。适用于需要在 macOS 桌面环境中执行 GUI 自动化任务，如操作本地应用、填写表单、读取界面信息、截图分析等场景。当用户要求操作桌面、点击某个位置、打开/关闭应用、输入文字、截屏、获取窗口列表、读取或写入剪贴板时，使用本技能。仅限 macOS。
---

# Desktop Control

macOS 桌面自动化控制模块，提供截图、鼠标、键盘、剪贴板、窗口和应用管理能力。

## 前置条件

**依赖**（macOS 通常已内置，缺什么装什么）：
- `pyautogui` - 鼠标键盘控制
- `mss` - 高性能截图
- `Pillow` - 图像处理
- `pyobjc`（Framework）- AppKit / Quartz 系统调用

```bash
pip install pyautogui mss Pillow
# pyobjc 通常随 macOS Python 预装，如缺失：
pip install pyobjc-framework-AppKit pyobjc-framework-Quartz
```

**权限**（首次使用需在系统设置中授权）：
- **辅助功能**（Accessibility）：系统设置 -> 隐私与安全性 -> 辅助功能 -> 勾选终端/Python
- **屏幕录制**（Screen Recording）：系统设置 -> 隐私与安全性 -> 屏幕录制 -> 勾选终端/Python

权限状态检查：
```python
dc.check_permissions()
# {"accessibility": True, "screenRecording": True}
```

## 加载方式

```python
import sys, os
sys.path.insert(0, os.path.join(os.getenv("SKILL_PATH"), "desktop-control", "scripts"))
import desktop_control as dc
```

## API 速查

### 截图

```python
dc.screenshot()           # base64 JPEG
dc.screenshot_image()     # PIL Image
dc.screenshot_save(path)  # 保存到文件，返回绝对路径
dc.capture_region(x, y, w, h)  # 区域截图
```

### 鼠标

```python
dc.left_click(x, y)
dc.right_click(x, y)
dc.double_click(x, y)
dc.triple_click(x, y)
dc.click(x, y, button="left", clicks=1, modifiers=["cmd"])
dc.drag(x1, y1, x2, y2)
dc.move_mouse(x, y)
dc.scroll_up(n)
dc.scroll_down(n)
dc.cursor_position()  # {"x": ..., "y": ...}
```

### 键盘

```python
dc.paste_text("文字")     # 剪贴板粘贴（推荐中文场景）
dc.type_text("text")      # 逐字符输入（英文）
dc.press_key("enter")
dc.hotkey("cmd", "s")
dc.hold_keys(["shift"], 500)  # 按住 500ms
```

### 剪贴板

```python
dc.get_clipboard()
dc.set_clipboard("text")
```

### 窗口与应用

```python
dc.list_windows()         # 所有可见窗口
dc.list_running_apps()    # 正在运行的应用
dc.frontmost_app()        # 当前前台应用
dc.activate_app("Safari") # 切换到前台
dc.open_app("Safari")     # 打开应用
dc.quit_app("Safari")     # 退出应用
dc.app_under_point(x, y)  # 坐标处所属的应用
```

### 显示器

```python
dc.list_displays()  # 所有显示器信息
```

## 工作流模式

### 截图 -> 分析 -> 操作

1. `dc.screenshot_save()` 截图
2. 用 `view_image` 分析截图内容
3. 根据分析结果执行 `dc.click()` / `dc.type_text()` 等操作
4. 再次截图验证结果

### 中文输入

macOS 的 pyautogui 逐字符输入不支持中文。使用 `dc.paste_text()` 通过剪贴板粘贴输入中文：

```python
dc.paste_text("你好世界")
```

### 应用操作

```python
# 打开并激活应用
dc.open_app("Finder")
dc.wait(1)

# 点击菜单栏
dc.click(200, 15)  # 菜单栏通常在屏幕顶部

# 快捷键
dc.hotkey("cmd", "n")  # 新建窗口
dc.hotkey("cmd", "w")  # 关闭窗口
dc.hotkey("cmd", "q")  # 退出应用
```

## 注意事项

- 坐标系原点在主显示器左上角，x 向右增大，y 向下增大
- 多显示器环境下，副显示器坐标可能有偏移，用 `dc.list_displays()` 查看
- 操作前先 `dc.screenshot_save()` 截图确认当前状态，避免盲操作
- `dc.paste_text()` 会覆盖系统剪贴板内容，如需保留原内容请先 `dc.get_clipboard()` 保存
