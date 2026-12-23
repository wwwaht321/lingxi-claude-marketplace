# 智能解读与标书制作 API

用于“解读招标文件 → 抽包 → 选页数 → 生成成品标书”的完整流程。智能解读和标书制作强相关，放在同一分册。

## 流程

已授权完整制作时使用 `interpret "<文件>" --auto-generate --staged`，收到阶段成果后展示并自动执行 `resume <返回的任务号> --staged`。脚本内部跟踪进度，原平台任务持续运行。明确支持实时订阅的客户端仍可使用原连续输出模式。

1. `POST /interpretations` 上传招标文件，得到解读任务。
2. `GET /jobs/{job_id}` 轮询解读进度。
3. `GET /jobs/{job_id}/result` 获取 `project_id` 和 8 维度解读结果。
4. `POST /bid-documents/{project_id}/packages` 抽取分包。
5. 明确直接制作时简述目标页数和预估字数，以实际消耗字数为准。仅需选择时列出包名和页数范围。
6. `POST /bid-documents/{project_id}/generate` 生成成品标书。
7. 任务返回 `preview_available=true` 时，可读取 `GET /jobs/{job_id}/outline`、`GET /jobs/{job_id}/chapters` 或 `GET /jobs/{job_id}/chapters/{chapter_id}`。快照可传 `since=<revision>`，相同版本保留旧预览。仅在内存中有完整章节且平台返回 `delta_supported=true` 时，才向章节列表传 `since=<revision>&delta=true`。收到增量响应时核对任务、目录和 `base_revision`，按章节 ID 合并。校验失败或任务结束时重新读取完整快照。附件单独核对，不能算成缺失正文。
8. 成功导出后通过 `GET /jobs/{job_id}/download-url` 获取在线链接，通过 `GET /jobs/{job_id}/result` 自动保存并校验 Word，交付附件和链接。按 `completion` 核对正文，按 `pending_templates`、`pending_attachments` 核对制式模板和附件说明，按 `stop_reason` 解释中断。只有目录或 Word 导出失败时交付可用预览，不虚构下载链接。已确认续写且平台允许时执行 `resume <原任务号> --continue-missing`。

## `POST /interpretations`

- 入参：multipart `file` 或 JSON `{"file_url":"https://..."}`。
- 文件：招标文件 `.pdf/.doc/.docx`，≤ 50 MB。
- 返回：`{"job_id":"..."}`
- 计费：智能解读免费，可用字数为 0 也能发起；生成前按页数做消耗预估，预估仅供参考，实际消耗以平台最终结算为准。

结果中的 `result.project_id` 是后续抽包、生成、废标项检查的统一项目句柄。

核心字段：

- `project_info[]`：项目基本信息。
- `compliance[]`：合标/资格要求。
- `disqualification[]`：废标红线。
- `evaluation[]`：评分标准。
- `key_requirements[]`：关键要求。
- `business_terms[]`：商务条款。
- `pricing[]`：报价要求。
- `procurement_analysis{}`：采购背景。

## `POST /bid-documents/{project_id}/packages`

- 无 body。
- 返回分包列表和页数建议。
- 抽包是标书制作的准备动作，不作为独立成果单独计费。

典型结果：

```json
{
  "service": "bid_document",
  "result": {
    "packages": [],
    "is_multi_package": false,
    "package_count": 1,
    "suggested_pages": 200,
    "max_total_pages": 1200,
    "estimated_words_per_page": 500,
    "estimate_reserve_factor": 1.05,
    "suggested_estimated_words": 105000,
    "estimate_note": "按目标页数约 500 字/页估算，预计消耗仅供参考，实际消耗以平台最终结算为准"
  }
}
```

规则：

- `is_multi_package=true`：按真实分包列表验证用户已选的 `package_ids`。尚未选择时列出包名并等待选择。
- `is_multi_package=false`：跳过选包。已授权直接制作时按用户指定或项目建议页数继续，手动生成时传 `--no-package`。
- 未授权制作时停止。要求先确认时等待用户确认。页数不得超过 `max_total_pages`。
- 使用系统建议页数时，也必须把抽包结果里的 `suggested_pages` 明确带入 Skill 生成命令，不能默认按固定页数处理。

## `POST /bid-documents/{project_id}/generate`

入参：

```json
{"package_ids":[11,12],"total_pages":80}
```

非多包项目可省略 `package_ids`。页数上限取自当前抽包结果。

## 计费、进度与交付

- 按本项目建议页数预估时优先使用 `suggested_estimated_words`。自定义页数按 `total_pages × estimated_words_per_page × estimate_reserve_factor` 计算，缺少系数时按 500 字/页和 1.05 估算。以实际消耗字数为准。
- 普通生成和续写要求可用字数大于 0。预估量不作为提交门槛。仅按真实阶段播报选包、需求、大纲、正文、处理制式模板和附件说明、企业资料和导出。
- `total_templates` 和 `total_attachments` 是可选的整份标书总数，分别减去对应待生成数得到完成数。`progress.templates_summary` 和其中的 `attachments` 只统计本批。旧响应单独返回的待核对附件数不能作为续写依据。不得用目录标题数推算总数。
- 任务成功后核对 `/jobs/{job_id}/download-url` 的 `partial` 及 `completion`。正文已齐但模板或附件说明仍待生成时也要交付半成品，原因不明时不推断欠费。只有平台确认 `continue_available` 且用户同意才通过 `POST /bid-documents/{project_id}/continue-generate` 提交原 `outline_id`。失败或取消不签发新链接，详见 [操作手册](usage.md)。
