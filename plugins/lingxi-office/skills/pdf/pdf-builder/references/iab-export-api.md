# IAB export_to_pdf 接口

本技能仅使用 IAB，复用宿主 Browser Skill 提供的 PDF 导出能力。

## 已确认的导出 API

`skills/browser/scripts/core.py` 的 `Browser.export_to_pdf()` 调用 **`Page.printToPDF`**，请求和响应沿用现有 CDP 通道，不使用 `Page.exportToPDF`。

异步入口（在 Browser scripts 可导入的环境）：

```python
import api

result = await api.export_to_pdf(
    target_id="13",
    options={"printBackground": True, "preferCSSPageSize": True},
)
# result = {"targetId": "13", "data": <已解码 PDF bytes>}
with open("new-report.pdf", "xb") as output:
    output.write(result["data"])
```

CLI 入口：

```bash
python scripts/cli.py export_to_pdf --target-id 13 --output new-report.pdf --print-background --prefer-css-page-size
```

CLI 只导出已有页面，不创建或关闭页面；不能替代 PDF Skill 的完整质量验收。

PDF Skill 的 `iab_backend.py` 是同步审计接口的薄适配层：持有当前目标的 Browser 实例，直接复用同一个 `core.Browser.export_to_pdf(options)` 导出实现。它没有另写 Base64 解码或 HTTP 客户端。页面创建、attach、导航、Runtime/DOM/CSS 调用和关闭使用 Browser Skill 的既有 CDP 能力。

## 前端需支持的请求和响应

发送到 `POST http://127.0.0.1:<BROWSER_IN_APP_PORT>/cdp`；Session 来自宿主注入，target 是建页响应 `result.targetId` 对应的逻辑 Tab ID，不是 WebContentsId。

```json
{
  "session_id": "host-injected-session",
  "method": "Page.printToPDF",
  "target": {"tabId": 13},
  "params": {
    "printBackground": true,
    "preferCSSPageSize": true,
    "paperWidth": 8.267716535433072,
    "paperHeight": 11.692913385826772,
    "marginTop": 0,
    "marginBottom": 0,
    "marginLeft": 0,
    "marginRight": 0,
    "transferMode": "ReturnAsBase64"
  }
}
```

尺寸为 CDP 使用的英寸；CSS 纸张优先，A4 尺寸作为默认值。不能把 Electron 的 `pageSize` 参数直接放进这个协议。宿主提供 GROUP_ID 时，现有传输层也会携带 `group_id`。

```json
{"result": {"data": "<PDF Base64>"}}
```

仅需内联 Base64，不要求 `byteLength` 或 IO stream。错误沿用现有 `{"error":{"code":-32601,"message":"..."}}` 信封；命令不存在时后端明确失败，不尝试其他方法或独立浏览器。前端内部实现由前端决定；Main 必须沿用既有目标授权约束。

IAB 连接成功也不证明导出能力已通过，实际 build 后仍需完整质量门禁与发布核验。
