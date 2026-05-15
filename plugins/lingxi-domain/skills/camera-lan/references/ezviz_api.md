# 萤石开放平台 API 参考

## 接口基础

所有接口均为 POST，Content-Type: application/x-www-form-urlencoded
Base URL: https://open.ys7.com/api/lapp/

## 1. 获取 AccessToken

**POST** `/lapp/token/get`

参数：
| 参数 | 类型 | 必选 | 说明 |
|------|------|------|------|
| appKey | String | Y | 应用密钥 |
| appSecret | String | Y | 应用密钥 |

返回：
```json
{
  "code": "200",
  "data": {
    "accessToken": "at.xxxx",
    "expireTime": 1779437866139
  }
}
```

## 2. 获取设备列表

**POST** `/lapp/device/list`

参数：
| 参数 | 类型 | 必选 | 说明 |
|------|------|------|------|
| accessToken | String | Y | 访问令牌 |
| pageStart | int | N | 起始页，从 0 开始，默认 0 |
| pageSize | int | N | 每页数量，默认 10，最大 50 |

返回字段：
| 字段 | 说明 |
|------|------|
| deviceSerial | 设备序列号 |
| deviceName | 设备名称 |
| deviceType | 设备型号 |
| status | 状态：1=在线，0=离线 |
| netAddress | 外网 IP |
| parentCategory | 设备类别：IPC=摄像机 |

## 3. 获取直播地址（HLS/RTMP/FLV）

**POST** `/lapp/live/address/get`

参数：
| 参数 | 类型 | 必选 | 说明 |
|------|------|------|------|
| accessToken | String | Y | 访问令牌 |
| source | String | Y | 直播源，格式: 序列号:通道号，多个用逗号分隔 |

返回字段：
| 字段 | 说明 |
|------|------|
| hls | HLS 流畅地址 |
| hlsHd | HLS 高清地址 |
| rtmp | RTMP 流畅地址 |
| rtmpHd | RTMP 高清地址 |
| flvAddress | FLV 流畅地址 |
| hdFlvAddress | FLV 高清地址 |
| status | 0=未使用, 1=使用中, -1=异常 |
| exception | 0=正常, 1=不在线, 2=视频加密, 3=删除, 5=未绑定, 6=流量超出 |

注意：个人版有同时观看路数限制（通常 1-4 路），超出报错 9048。

## 4. RTSP 本地直连

RTSP 需要手动开启，无法通过 API 远程开启。

开启路径：萤石云 APP → 我的 → 工具 → 局域网设备预览 → 开始扫描 → 选择设备 → 设置 → 更多设置 → 本地服务开关 → 开启 RTSP

RTSP 地址格式：
```
主码流: rtsp://<ip>:554/h264/ch1/main/av_stream
子码流: rtsp://<ip>:554/h264/ch1/sub/av_stream
```

## 5. 错误码

| 错误码 | 说明 |
|--------|------|
| 200 | 成功 |
| 10001 | 参数错误 |
| 10002 | accessToken 过期 |
| 10017 | appKey 不存在 |
| 20002 | 设备不存在 |
| 20007 | 设备不在线 |
| 60020 | 不支持该命令 |
| 60060 | 地址未绑定 |

## 官方文档

最新文档地址：https://open.ys7.com/help/1419
（遇到 404 时用 browser 技能访问获取最新接口路径）
