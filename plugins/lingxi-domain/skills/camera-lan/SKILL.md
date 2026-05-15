---
name: camera-lan
description: 局域网摄像头发现、管理与 RTSP 拉流技能。适用于：(1) 发现局域网中的网络摄像头（通过 ARP/MAC OUI/端口扫描/mDNS 等方式）；(2) 识别摄像头品牌和型号（萤石 EZVIZ、海康威视 Hikvision、大华等）；(3) 通过 ONVIF 协议探测设备信息和流地址；(4) 获取 RTSP 直播地址（萤石开放平台 API 或本地直连）；(5) 用 VLC/IINA 等播放器预览 RTSP 流；(6) 摄像头本地 USB 拍照（通过 Photo Booth 或 OpenCV）。触发场景：用户提到"摄像头""camera""RTSP""监控""局域网摄像头""发现摄像头""找摄像头""拍照片"等关键词。
---

# 局域网摄像头管理

## 发现摄像头

### 1. 确定本机网段

```python
import subprocess, re
result = subprocess.run(["ifconfig"], capture_output=True, text=True)
# 从 en0 提取 IP（找 inet + broadcast 的接口）
```

### 2. Ping 扫描存活主机

```python
# 并发 ping 扫描，64 线程
with concurrent.futures.ThreadPoolExecutor(max_workers=64) as executor:
    # ping -c 1 -W 1, 收集 TTL 响应的 IP
```

### 3. 通过 MAC OUI 识别摄像头品牌

常见摄像头厂商 OUI 前缀：

| 品牌 | OUI 前缀 |
|------|----------|
| 萤石 EZVIZ | 8C:A6:DF, A0:BD:1D, 4C:11:BF, 60:F8:1D, 8C:89:A5 |
| 海康威视 | 90:02:A9, C0:6C:AC, 3C:EF:8C, E0:50:8B, 40:2C:76, BC:46:1B |
| 大华 | 3C:EF:8C, A0:BD:1D, E0:50:8B |
| TP-Link | 7C:8B:CA, B0:95:75 |
| 小米 | 78:11:DC, 9C:99:A0 |

获取 ARP 表：
```python
subprocess.run(["arp", "-an"], capture_output=True, text=True)
```

### 4. 端口扫描确认

摄像头常见端口：80, 443, 554(RTSP), 8080, 8443, 37777, 34567, 8000, 5000

## 萤石摄像头 RTSP 获取

### 方法一：萤石开放平台 API（需要账号）

1. **获取 AccessToken**（POST）：
   ```
   POST https://open.ys7.com/api/lapp/token/get
   appKey=<appKey>&appSecret=<appSecret>
   ```

2. **获取设备列表**（POST）：
   ```
   POST https://open.ys7.com/api/lapp/device/list
   accessToken=<token>&pageStart=0&pageSize=50
   ```

3. **获取 HLS 直播地址**（POST）：
   ```
   POST https://open.ys7.com/api/lapp/live/address/get
   accessToken=<token>&source=<序列号>:1
   ```
   返回 hls / hlsHd / rtmp / rtmpHd / flvAddress / hdFlvAddress

   注意：个人版有直播路数限制，超出会报错 9048。

### 方法二：本地 RTSP 直连（需要开启 RTSP）

**开启方式**：萤石云 APP → 我的 → 工具 → 局域网设备预览 → 扫描设备 → 设置 → 更多设置 → 本地服务开关 → 开启 RTSP

**RTSP 地址格式**：
```
rtsp://<ip>:554/h264/ch1/main/av_stream   (主码流/高清)
rtsp://<ip>:554/h264/ch1/sub/av_stream    (子码流/流畅)
```

验证码即摄像头底部标签上的 6 位验证码，用于部分认证场景。

**测试 RTSP 连接**：用 VLC 播放或 socket 探测 554 端口。

### ONVIF 探测

```python
from onvif import ONVIFCamera
cam = ONVIFCamera(ip, 80, "admin", "password")
device_info = cam.devicemgmt.GetDeviceInformation()
# 获取 RTSP URI
media = cam.create_media_service()
profiles = media.GetProfiles()
stream_uri = media.GetStreamUri({
    'StreamSetup': {'Stream': 'RTP-Unicast', 'Transport': {'Protocol': 'RTSP'}},
    'ProfileToken': profile.token
})
```

## USB 摄像头拍照

优先使用系统自带应用（macOS TCC 权限要求 Apple 签名应用）：

### 方法一：Photo Booth（推荐）

```python
import sys, os
sys.path.insert(0, os.path.join(os.getenv("SKILL_PATH"), "desktop-control", "scripts"))
import desktop_control as dc

dc.open_app("Photo Booth")
dc.wait(2)
# 激活窗口（注意多显示器环境）
# 点击拍照按钮（底部中间红色按钮）
# 照片保存位置：~/Pictures/Photo Booth图库/Pictures/
```

### 方法二：OpenCV（需要摄像头权限）

```python
import cv2
cap = cv2.VideoCapture(0)  # USB 摄像头索引
ret, frame = cap.read()
cv2.imwrite("photo.jpg", frame)
cap.release()
```

需要授权：系统设置 → 隐私与安全性 → 摄像头 → 勾选终端

## 播放预览

```python
# VLC 播放 RTSP
subprocess.Popen(["/Applications/VLC.app/Contents/MacOS/VLC", "--rtsp-tcp", rtsp_url])

# 创建预览页面
# 可生成包含 VLC/IINA 一键播放按钮的 HTML 页面
```

## 注意事项

- 萤石家用摄像头（C2/C6/H6c 系列）默认不开放局域网 Web 端口，全端口扫描可能无结果
- 设备重置后 MAC 地址会变更（萤石 OUI 有多个前缀）
- 萤石开放平台 API 文档偶尔会变更路径，遇到 404 时用 browser 技能访问 https://open.ys7.com/help/1419 获取最新接口


## USB 摄像头转网络 RTSP 流

将本机 USB 摄像头转为 RTSP 网络流，供局域网设备访问。

### 架构

```
USB Camera → ffmpeg(编码H264) → mediamtx(RTSP服务器) → VLC/浏览器(播放)
```

### 依赖

1. **ffmpeg**：采集摄像头并编码推流
   - 安装：`pip install imageio-ffmpeg`
   - 路径：`imageio_ffmpeg.get_ffmpeg_exe()`
2. **mediamtx**：轻量 RTSP/RTMP/HLS 服务器
   - 下载：https://github.com/bluenviron/mediamtx/releases
   - macOS 选择 `mediamtx_darwin_amd64` 或 `_arm64` 版本

### 操作步骤

1. **查看 USB 摄像头支持的分辨率**：
   ```bash
   ffmpeg -f avfoundation -list_devices true -i ""
   ```

2. **编写 mediamtx 配置** (mediamtx.yml)：
   ```yaml
   logLevel: info
   logDestinations: [stdout]
   rtspAddress: :8554
   rtmpDisable: yes
   hlsDisable: yes
   webrtcDisable: yes
   paths:
     usb_camera:
       source: publisher
       sourceProtocol: tcp
   ```

3. **启动 mediamtx**：
   ```bash
   ./mediamtx mediamtx.yml
   ```

4. **ffmpeg 推流**（根据摄像头实际分辨率调整）：
   ```bash
   ffmpeg -f avfoundation -framerate 30 -video_size 640x480 -i 0 \
     -c:v libx264 -preset ultrafast -tune zerolatency \
     -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:8554/usb_camera
   ```

5. **VLC 客户端播放**：
   ```python
   subprocess.Popen(["open", "-a", "VLC", "rtsp://127.0.0.1:8554/usb_camera"])
   ```

### 注意事项

- macOS 下 ffmpeg 通过 `avfoundation` 采集设备，设备索引从 0 开始
- 低端 USB 摄像头可能最高只支持 640x480@30fps，需先用 `-list_devices` 查询
- mediamtx v1.x 配置不兼容 `rtspReadTimeout`、`protocols` 等旧字段（会报 `json: unknown field`）
- macOS 自带的 VLC 不含 RTSP 服务端模块（`no suitable sout access module for rtsp`），需用 mediamtx 替代
- 局域网其他设备可通过 `rtsp://<macOS_IP>:8554/usb_camera` 访问
