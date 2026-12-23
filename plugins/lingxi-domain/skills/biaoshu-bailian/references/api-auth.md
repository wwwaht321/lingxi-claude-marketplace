# 鉴权、任务与可用字数接口

只在处理 Api Key、账户权益、任务轮询、结果下载、错误处理时读取本文件。

## 鉴权

- Base URL：`https://biaoshu.zhiliaobiaoxun.com/api/open/v1`
- Header：`X-App-Key: <Api Key>`
- 可选 Header：`Idempotency-Key: <UUID>`，同一操作重试复用原标识，按平台保留期返回原 `job_id`，避免重复提交。
- 开放 API 受平台总开关控制；关闭时整层 404。

打开 [平台接入](https://biaoshu.zhiliaobiaoxun.com/skill-access?ch=s666) 获取本人 API Key，按当前渠道的操作手册验证。

## `GET /me`

查询当前 Api Key 所属用户的权益与限制。

```json
{
  "available_words": 1397084,
  "wallet_balance": 1397084,
  "limits": {"rate_per_min": 60, "max_concurrent_jobs": 3, "running_jobs": 0}
}
```

- `available_words` 是当前可用字数。
- `wallet_balance` 仅为兼容旧客户端，展示给用户时统一说“可用字数”。

## `GET /me/entitlements`

查询可用、会员周期、永久、到期、冻结及来源批次。实际扣减读取 `GET /jobs/{job_id}` 的 `billing`，按 `source_summary` 说明来源，无明细不推算。

## 任务状态

### `GET /jobs/{job_id}`

返回任务状态、进度、错误信息。

```json
{
  "job_id": "...",
  "service": "interpretation|bid_document|compliance|bid_duplicate",
  "status": "queued|running|succeeded|failed|canceled",
  "progress": {
    "percent": 47,
    "stage": "content",
    "stage_label": "生成内容",
    "message": "正在写正文 32/80 节",
    "current_step": 32,
    "total_steps": 80,
    "current_step_label": "项目实施方案",
    "elapsed_seconds": 360,
    "estimated_remaining_seconds": null,
    "stage_remaining_seconds": 120
  },
  "error": null
}
```

长任务必须把 `percent/stage_label/message/current_step_label/elapsed_seconds` 转述给用户，避免看起来卡住。制作与续写时，`stage_remaining_seconds` 只表示当前阶段预计剩余时间，缺少可靠估算时只报已用时间。制式模板的 `processing_step` 是正在处理的序号，不能当作已完成数。

### `GET /jobs/{job_id}/result`

- 智能解读、废标项检查、标书查重返回 JSON。
- 标书制作返回 `.docx` 二进制流。

### `GET /jobs/{job_id}/download-url`

仅标书制作任务成功后可用，返回短时下载链接。

```json
{
  "filename": "某项目投标文件.docx",
  "download_url": "https://biaoshu.zhiliaobiaoxun.com/api/open/v1/jobs/job_xxx/download?token=短时token",
  "expires_in": 86400,
  "size_bytes": 3980000
}
```

短时 token 绑定 `job_id/user_id/export_id/过期时间`，不包含 Api Key。用户看到的就是 `filename/download_url/expires_in/size_bytes`；标书半成品还会返回 `partial/continue_available/outline_id/completion`。

## 计费与 402

- 智能解读免费，可用字数为 0 也能发起。
- 标书制作、废标项检查、标书查重按平台规则消耗可用字数。
- 废标项检查、标书查重要求至少 10,000 可用字数，不足返回 402 `insufficient_balance`。
- 标书生成会按页数做提交前预估，默认 `500` 字/页，再乘以安全系数；预估仅供参考，实际消耗以平台最终结算为准；生成前不根据余额做字数不足示警，不阻止提交。
- 仅平台明确提示字数不足时说明如何补充。已有半成品时先交付 Word 附件和下载链接。用户确认且平台允许续写后，按原目录补齐未完成的正文、制式模板或附件说明。
- 不要把平台返回的 `recharge_url` / `bind_url` 原样转发给用户，因为可能包含 `bind_key`。只给官网普通地址：`https://biaoshu.zhiliaobiaoxun.com/recharge?ch=s666`。
