---
name: vision
description: 视觉识别与分析增强技能。适用于：(1) 图片内容识别与描述（物体、场景、文字、图表）；(2) 截图分析与操作指导；(3) OCR 文字识别（从图片中提取文字、表格）；(4) 图片格式转换、缩放、裁剪等处理；(5) 图片对比与差异检测；(6) YOLO 目标检测（本地 CPU 推理 + 远程 API）；(7) MediaPipe 人体姿态/人脸关键点检测；(8) 文档扫描件/截图的信息提取；(9) OpenCV 图像处理（边缘检测、轮廓、特征匹配、ArUco 标记等）；(10) 用户提到"看图""识别图片""YOLO""目标检测""OCR""截图分析""图片对比""OpenCV""mediapipe""人体姿态"等关键词。不适用于：桌面 GUI 自动化操作（使用 mano-cua）、生成图片（使用 generate_image）、浏览器截图（使用 browser skill）。
---

# 视觉识别与分析

## 核心能力矩阵

| 能力 | 实现方式 | 适用场景 |
|------|----------|----------|
| 图片内容理解 | `view_image` 工具 | 识别物体、场景、布局、UI 元素 |
| 多图对比分析 | `view_image` 批量（最多 5 张） | 对比前后变化、差异检测 |
| OCR 文字识别 | `view_image` + 提问式 OCR | 截图文字、扫描件、照片文字 |
| 表格识别 | `view_image` + 结构化提问 | 图片中的表格数据 |
| **YOLO 目标检测（本地）** | `ultralytics` + PyTorch | 物体检测、实例分割、姿态估计（CPU 推理） |
| **YOLO 目标检测（远程）** | HTTP API → 192.168.0.68:8501 | 远程服务检测，不占本地资源 |
| **MediaPipe** | `mediapipe` Python API | 人脸网格、人体姿态、手部关键点 |
| **OpenCV 图像处理** | `cv2` | 边缘检测、轮廓、特征匹配、ArUco、模板匹配 |
| **ONNX Runtime** | `onnxruntime` | 运行 ONNX 格式的 AI 模型 |
| 图片元信息 | `vision_tools.py info` | EXIF、分辨率、格式、文件大小 |
| 图片对比 | `vision_tools.py compare` | 像素级差异检测 |
| 格式转换 | `vision_tools.py convert` | PNG/JPG/WebP/BMP/TIFF 互转 |
| 屏幕截图 | `vision_tools.py screenshot` | macOS screencapture 封装 |

## 环境依赖

**重要**：numpy 降级到 1.26.4（mediapipe 兼容性要求），导致 torch.from_numpy 在同一内核会话中可能报 ABI 错误。**解决方案**：需要使用 YOLO/PyTorch 的任务，请在**新会话**中执行，或使用远程 API 方式绕过此限制。

已安装的 CV 相关库：

| 库 | 版本 | 用途 |
|----|------|------|
| opencv-python | 4.11.0 | 图像处理、视频分析、DNN 推理 |
| opencv-contrib-python | 4.11.0 | SIFT/ArUco 等扩展模块 |
| ultralytics | 8.4.38 | YOLOv8/v11 目标检测/分割/姿态估计 |
| torch | 2.2.2 | PyTorch 深度学习框架（CPU） |
| torchvision | 0.17.2 | 图像预处理/变换 |
| onnxruntime | 1.23.2 | ONNX 模型推理 |
| mediapipe | 0.10.21 | 人脸/人体/手部关键点 |
| scikit-image | 0.26.0 | 高级图像处理算法 |
| imageio | 2.37.3 | 视频/图像读写 |
| tesseract | 5.5.2 | OCR 引擎（含中文语言包） |
| pillow | 11.2.1 | 图片 I/O |

## view_image 使用指南

`view_image` 是灵犀内置的视觉分析工具，支持本地文件路径和 URL。

### 单图分析

```
view_image(type="path", paths=["/path/to/image.png"], question="描述这张图片的内容")
```

### 多图对比（最多 5 张）

```
view_image(type="path", paths=["/path/img1.png", "/path/img2.png"], question="对比这两张图的差异")
```

### URL 图片分析

```
view_image(type="url", urls=["https://example.com/image.png"], question="这张图展示了什么数据？")
```

### OCR 最佳实践

```
question="请完整提取图片中的所有文字内容，保持原始排版格式"
question="提取图片中的表格数据，以 Markdown 表格格式输出"
question="识别图片中的中文文字，逐行输出"
question="提取截图中的错误信息文字"
```

### UI/截图分析最佳实践

```
question="分析这个软件界面的布局，列出所有可见的按钮、菜单和输入框"
question="这个界面出现了什么错误？应该如何操作？"
question="截图中显示了哪些数据指标？"
question="描述这个设置页面的所有选项和当前值"
```

## YOLO 目标检测

### 方式一：远程 API（推荐，不占本地资源）

部署在 192.168.0.68:8501，服务名称 `yolo-api`。

```python
import requests

def yolo_detect_remote(image_path, api_url="http://192.168.0.68:8501/detect"):
    """通过远程 API 进行目标检测"""
    with open(image_path, "rb") as f:
        files = {"file": (image_path, f, "image/jpeg")}
        resp = requests.post(api_url, files=files, timeout=30)
    return resp.json()

# 返回格式
# {"detections": [{"class": "person", "confidence": 0.92, "bbox": [x1, y1, x2, y2]}], "count": 3, "inference_ms": 580.0}

# 健康检查
requests.get("http://192.168.0.68:8501/health").json()
# {"status": "ok", "model": "yolov8n"}
```

远程服务详情：
- 服务器：192.168.0.68（fnOS）
- 端口：8501
- 模型：YOLOv8n（nano）
- 推理设备：CPU（约 500-600ms/张）
- compose 目录：~/yolo-service
- Docker 镜像：ultralytics/ultralytics:latest

### 方式二：本地推理（需新会话）

```python
from ultralytics import YOLO

# 加载模型（首次自动下载）
model = YOLO("yolov8n.pt")  # 目标检测
# model = YOLO("yolov8n-seg.pt")  # 实例分割
# model = YOLO("yolov8n-pose.pt")  # 姿态估计

# 检测
results = model("image.jpg")

# 获取结果
for r in results:
    for box in r.boxes:
        cls = model.names[int(box.cls)]  # 类别名
        conf = float(box.conf)           # 置信度
        x1, y1, x2, y2 = box.xyxy[0].tolist()  # 边界框

# 保存标注图片
results[0].save("detected.jpg")
```

可用模型：

| 模型 | 任务 | 大小 | 速度 (CPU) | 精度 |
|------|------|------|------------|------|
| yolov8n.pt | 目标检测 | 6.3MB | 快 | 基础 |
| yolov8s.pt | 目标检测 | 22.5MB | 中 | 中等 |
| yolov8m.pt | 目标检测 | 52.0MB | 慢 | 较高 |
| yolov8n-seg.pt | 实例分割 | 7.0MB | 快 | 基础 |
| yolov8n-pose.pt | 姿态估计 | 7.1MB | 快 | 基础 |
| yolov11n.pt | 目标检测 (v11) | 5.4MB | 快 | 更新 |

导出为 ONNX（用于 cv2.dnn 推理或部署）：

```python
model = YOLO("yolov8n.pt")
model.export(format="onnx")  # 导出为 yolov8n.onnx
```

## MediaPipe

### 人脸检测与网格

```python
import mediapipe as mp
import cv2

mp_face_detection = mp.solutions.face_detection
mp_face_mesh = mp.solutions.face_mesh

with mp_face_detection.FaceDetection(min_detection_confidence=0.5) as detector:
    results = detector.process(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    for detection in results.detections:
        bbox = detection.location_data.relative_bounding_box

with mp_face_mesh.FaceMesh(static_image_mode=True) as mesh:
    results = mesh.process(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    # 468 个面部关键点
    for landmark in results.multi_face_landmarks[0].landmark:
        x, y = landmark.x, landmark.y
```

### 人体姿态估计

```python
mp_pose = mp.solutions.pose

with mp_pose.Pose(static_image_mode=True) as pose:
    results = pose.process(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    if results.pose_landmarks:
        for idx, lm in enumerate(results.pose_landmarks.landmark):
            name = mp_pose.PoseLandmark(idx).name  # nose, left_eye, ...
```

### 手部关键点

```python
mp_hands = mp.solutions.hands

with mp_hands.Hands(static_image_mode=True) as hands:
    results = hands.process(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    if results.multi_hand_landmarks:
        for hand in results.multi_hand_landmarks:
            for lm in hand.landmark:
                x, y, z = lm.x, lm.y, lm.z
```

## OpenCV 核心能力

### 已验证可用的算法

| 算法 | 示例 |
|------|------|
| Canny 边缘检测 | `cv2.Canny(img, 50, 150)` |
| 轮廓检测 | `cv2.findContours(gray, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)` |
| 模板匹配 | `cv2.matchTemplate(img, template, cv2.TM_CCOEFF_NORMED)` |
| 霍夫圆检测 | `cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1, 20)` |
| SIFT 特征 | `cv2.SIFT_create(); sift.detectAndCompute(img, None)` |
| ORB 特征 | `cv2.ORB_create(); orb.detectAndCompute(img, None)` |
| Haar 人脸检测 | `cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')` |
| ArUco 标记 | `cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)` |
| DNN 推理 | `cv2.dnn.readNetFromONNX/Darknet/Caffe/Tensorflow` |

### DNN 推理 ONNX 模型

```python
import cv2

net = cv2.dnn.readNetFromONNX("model.onnx")
net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
blob = cv2.dnn.blobFromImage(img, 1.0/255.0, (640, 640), swapRB=True)
net.setInput(blob)
output = net.forward()
```

## vision_tools.py 辅助脚本

路径: `scripts/vision_tools.py`

```bash
python vision_tools.py info photo.jpg         # 图片元信息
python vision_tools.py analyze photo.jpg      # 综合分析
python vision_tools.py convert in.png out.webp  # 格式转换
python vision_tools.py resize in.jpg out.jpg 800x600  # 缩放
python vision_tools.py compare a.png b.png    # 对比差异
python vision_tools.py screenshot output.png  # 屏幕截图
```

## 常见工作流

### 1. 从图片中检测并统计物体

```python
# 方案A：远程 API
result = yolo_detect_remote("photo.jpg")
for det in result["detections"]:
    print(f"{det['class']}: {det['confidence']:.1%} at {det['bbox']}")

# 方案B：本地 YOLO（新会话）
from ultralytics import YOLO
model = YOLO("yolov8n.pt")
results = model("photo.jpg")
results[0].show()
results[0].save("result.jpg")
```

### 2. 截图故障排查

用户发来截图 → `view_image` 分析 → 提取错误信息 → 搜索解决方案 → 给出步骤。

### 3. 文档扫描件 OCR

提取页面为图片 → `view_image` OCR → 整理为结构化文档。

### 4. 人体姿态/手势分析

```python
# 本地 MediaPipe（不依赖 torch/numpy 新版本）
import mediapipe as mp
import cv2

mp_pose = mp.solutions.pose
pose = mp_pose.Pose(static_image_mode=True)
img = cv2.imread("person.jpg")
results = pose.process(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
```

### 5. 图像处理流水线

OpenCV 基础操作（不需要 numpy 1.26 兼容性）→ 旋转/缩放/滤波 → 轮廓检测 → 结果可视化。

## 局限性

- **numpy 1.26.4 vs torch 2.2.2 ABI 冲突**：同一内核会话中 import numpy 后 import torch 会报错，需新会话或用远程 API
- `view_image` 对极小文字或模糊图片识别率有限
- OCR 对手写体、艺术字效果不佳
- 不支持视频内容分析（可提取帧后分析）
- `view_image` 每次最多 5 张图片
- 远程 YOLO API 纯 CPU 推理（~500ms/张）

## 启动流程

1. **先读取本 SKILL.md** — 确认可用的分析方法和环境限制
2. 涉及 YOLO/PyTorch → 判断用远程 API 还是本地推理
3. 涉及 OpenCV/MediaPipe → 可直接使用（不依赖 torch）

## 信息持久化

- 新部署的 CV 服务 → 写入 USER 记忆（IP、端口、模型）
- 检测/分析的重要结果 → 根据场景保存到文件或数据库
- 远程服务配置变更 → 写入 USER 记忆