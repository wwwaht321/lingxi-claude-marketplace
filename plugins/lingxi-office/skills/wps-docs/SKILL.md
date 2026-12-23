---
name: wps-docs
description: >-
  灵犀封装了金山云文档能力。若用户指定 *.kdocs.cn/l/xxxx 这类金山云文档链接，相关操作均通过本技能处理。包含以下四大模块：
  - 云文档基础能力：支持文件信息查询、文件上传与下载。
  - 在线表格与智能表格：支持云端创建与编辑在线表格与智能表格，两者共用同一套底层 API。在线表格后缀为 .xlsx，智能表格后缀为 .ksheet。在线表格与智能表格又称ET（即 Electronic Table）。
  - 多维表格：面向多维表，提供 Schema 查询、记录读写、字段与各种视图管理能力。多维表格后缀为 .dbt。多维表格又称DbSheet（即 Database Sheet）。
  - 智能文档：提供智能文档的创建和修改能力。智能文档后缀为 .otl。智能文档又称AP（即 ActivePage），在使用中也称 otl 文档。
---

# 金山云文档 SKILL

## 强制规则
1. **禁止使用浏览器操作云文档**：对 `*.kdocs.cn` 链接，禁止使用浏览器（browser skill）进行任何操作（下载、打开、截图等）。所有云文档操作必须且只能通过本技能提供的 API 完成。
2. **前置操作失败时，暂停依赖该步骤的读写。** 例如 `drive get-file-info` 未能识别文件类型时，暂停按该类型处理文件。独立且已获用户授权的任务可以继续。失败原因和已完成的步骤按下方「失败判定与错误处理」说明。
3. **默认存储位置**：本技能创建或上传的云文档默认存入「账号配置的云端存储路径」下的会话目录（`<配置路径>/<会话标题>`；标题未就绪时使用会话 ID）。
   - 路径由客户端「云端存储位置」设置维护，技能通过 `GET /api/public/v1/cloud_output_location` 读取。确认目录被删并按原路径重建后，技能会回写新目录 ID
   - 账号未配置时默认 `我的云文档/WPS灵犀`
   - 目录被删时按原路径重建；配置变更后新产物跟随新路径，历史产物不迁移
   - 落盘参数约定如下（各子模块 `folder_id` / `parent_id` / `location` 语义同此表）：

| 写法 | 含义 |
|------|------|
| 省略 `folder_id`/`parent_id` 和 `location` | 当前会话目录 |
| `folder_id="0"` / `parent_id="0"` | 根目录 |
| `folder_id="xxx"` | 指定文件夹 ID |
| `location="某/路径"` | 按路径解析目标文件夹 |

4. **仅支持本文档已列出的操作**：本技能的可用接口就是本文档（含各子文档）中已列出的命令与参数，**没有其他未公开的接口或参数**。当用户要求的操作不属于这些已列出的接口时（例如未列出的云文档类型或未提供的功能），**直接拒绝并明确告知用户"暂不支持该操作"**，然后终止该请求。禁止以下行为：猜测或编造命令/子命令/参数、尝试用浏览器或其他变通方式绕过、改用第三方库或直连服务端接口替代。不要依赖记忆补充接口，以本文档实际列出的为唯一依据。

### 常见链接格式

https://365.kdocs.cn/l/{file_id}?lingxi_file_name={file_name}

## CLI 调用约定（drive / DbSheet / AP）

统一入口：

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" <domain> <子命令> [参数]
```

`<domain>` 为 `drive` / `dbsheet` / `ap`。ET 的单元格读写、格式等仍用 `python_cell_exec`（详见 et_guide.md）。

**写操作入参约定**

- 长文本 / 批量结构化数据写入工作区 Markdown 文件后用对应 flag 传入（如 `--content-file`、`--records-file`、`--fields-file`、`--ops-file`、`--objects-file`、`--body-file`）；文件格式见各命令调用示例。

### 失败判定与错误处理

CLI 返回 `success=false` 或进程退出码非零时，读取可用的 `error`、stderr 和诊断字段，报告失败的操作及原因。保留同一结果中的文件 ID 和已完成的步骤。

**字段**

| 字段 | 含义 |
|------|------|
| `error_type` | 本地状态或异常类名，取决于命令。Mindmap 返回 `create_failed` / `invalid_file` / `write_state_unknown` / `partial_success`；经 `kdocs_bridge` 的 CLI 失败在错误文案符合权限特征时还会设 `permission`。纯 Python 异常出口可能是 `ValueError`、`RuntimeError` 等类名。类名不能单独判断写请求是否已发出，需结合文件 ID 和失败步骤。 |
| `upstream_error_type` | 本技能按来源和业务码补充的项目类型。当失败层 `upstream_code` 为 `403000001` 时映射为 `PermissionDenied`（v7 meta 与 kdocs-cli 结构化失败均适用）；`429001` 映射为 `RateLimiter`。权限类失败还可配合 `error_type=permission`（见下行）与 `error` 文案判断。 |
| `upstream_code` / `upstream_errno` / `upstream_result` | 上游业务字段的原始值 |
| `upstream_message` / `hint` | 上游原始消息 / 上游显式提供的提示 |
| `stage` / `http_status` / `request_id` / `exit_code` | 失败阶段、该次请求返回的 HTTP 状态、请求 ID、子进程退出码 |

未列出的码按原值报告，并说明失败步骤。

**权限与恢复。** 只有可信的权限结果明确表明当前身份缺少对目标文件执行该操作的权限时，才能认定为权限问题。单凭 `PermissionDenied`、`403000001`、HTTP 403、权限字样或旧副本的权限标签，都只能按具体失败阶段报告。操作被拒且条件未变时，禁止重复调用或换工具绕过。

**写入结果。** 已确认产物时，交付该产物，并说明未完成的子步骤。

`stage` 只用于定位失败步骤，不能单独推断写入状态。写入类命令收到业务拒绝时转述原因；只有阶段和超时等笼统异常时，报告结果未确认；只有明确指向写前失败时，才说明本次尚未发起写请求。各命令的具体阶段含义见其小节。下载或上传到外部地址时，连接异常按 `stage` 和异常类型报告。

## 场景路由

收到云文档链接或 file_id 后，先获取文件信息，根据文件类型分发：

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive get-file-info --file-id {file_id}
```

| 文件类型 | 文件后缀        | 使用模块 | 调用方式 |
| -------- | --------------- | -------- | -------- |
| 智能文档 | .otl | AP（导出 Markdown / 块操作） | python（`ap`） |
| 表格     | .xlsx           | ET                               | `python_cell_exec` |
| 智能表格 | .ksheet         | ET（同 .xlsx）                   | `python_cell_exec` |
| 多维表   | .dbt            | DbSheet                          | python（`dbsheet`） |
| 其他     | .docx / .pdf / 文件夹 | 云文档基础能力（下载到本地处理 / 浏览子项） | python（`drive`） |

**附件与内嵌媒体**：按块类型和接口返回的附件资源判断，不按 `sourceKey` 名称猜。
- OTL 附件：`WPSDocument(viewType=4)` 的 `wpsDocumentId`，以及 `picture`、`processon`、`linkView`、封面的 `sourceKey` 是附件 ID；先用 `ap list-attachments --file-id <文档>` 取返回的 `attachment_id`，再用 `drive download-attachment` 下载（能否在返回列表命中为准）。
- OTL 正文 `video` / `audio` 块：`sourceKey` / `sourceId` 不是附件 ID，按 `ap/ap_guide.md` 的「内嵌媒体」路径下载。
- 多维表附件字段：用 `dbsheet list-records --text-value original` 取 `uploadId` 作为 `--attachment-id`，走 `drive download-attachment`；默认格式只返回文件名字符串，拿不到 ID。若 `uploadId` 是 32 位十六进制，下载结果 `name` 可能仍是 ID，需按记录里的 `fileName` 命名。
- 其他文档中的附件用对应接口返回的附件 ID 走 `drive download-attachment`；普通云文档文件本身用 `drive download-file`。

**规则**：除非用户明确要求下载到本地，对云文档的操作都在云端进行。禁止将云文档下载到本地后用 openpyxl / pandas 等python库处理再上传——这会丢失云端格式、公式、图表和协作状态。必须使用对应模块的云端 API 直接操作。

---

## 一、云文档基础能力


```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive <子命令> [参数]
```

### drive get-file-info

获取云文档文件信息。

| 参数 | 说明 |
|------|------|
| `--file-id` | 文件ID |

**返回值**

```json
{
  "success": true,
  "data": {
    "file_id": "文件ID",
    "drive_id": "云盘ID",
    "name": "文件名（含后缀）",
    "link_url": "云文档访问链接",
    "size": "1.23 MB",
    "ctime": "创建时间(ISO 8601)",
    "created_by": {"id": "创建者ID", "name": "创建者名称"}
  },
  "message": "成功获取文件信息: xxx.ksheet"
}
```

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive get-file-info --file-id xxx
```

### drive download-file

下载云文档文件到本地。

| 参数 | 说明 |
|------|------|
| `--file-id` | 文件ID |
| `--save-dir` | 本地保存目录 |

**返回值**

```json
{
  "success": true,
  "data": {
    "file_id": "文件ID",
    "name": "云端文件名",
    "link_url": "云文档访问链接",
    "size": "1.23 MB",
    "ctime": "创建时间(ISO 8601)",
    "created_by": {"id": "创建者ID", "name": "创建者名称"}
  },
  "message": "下载成功，保存路径为: /path/to/file.xlsx"
}
```

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive download-file --file-id xxx --save-dir workspace/output
```

**下载失败排障。** 根据 `stage` 区分获取下载地址和实际传输：`download transport` 表示传输请求异常，`download storage` 表示下载端点返回非 2xx。临时地址返回 403 时，报告该次下载请求被拒，权限仍未确认。仅提供 `TMP_LX_KSID` 时可获取并下载独立签名地址；遇到需要 SID 的登录型下载端点会提示补充 `TMP_LX_UUID` / `WPS_SID`。

### drive download-attachment

获取**已登记附件**的下载信息，可选保存。`.otl` 的已登记附件先用 `ap list-attachments` 取实际 `attachment_id`；正文音视频媒体不走本命令（见 `ap/ap_guide.md`）。

| 参数 | 说明 |
|------|------|
| `--file-id` | 附件所属文档的 file_id（三选一） |
| `--link-id` | 附件所属文档的分享链接 ID（三选一） |
| `--url` | 附件所属文档的链接（三选一） |
| `--attachment-id` | 附件资源 ID（OTL 用 `ap list-attachments` 返回的 `attachment_id`；多维表用 `uploadId`） |
| `--save-dir` | 可选，保存目录；不传只返回下载信息 |

**返回值**

```json
{
  "success": true,
  "data": {
    "attachment_id": "附件资源ID",
    "name": "附件.html",
    "size": 12345,
    "file_path": "/workspace/附件.html"
  },
  "message": "附件已保存: /workspace/附件.html"
}
```

不传 `--save-dir` 时返回 `download_url`，链接有时效；同名文件不覆盖。

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive download-attachment \
  --file-id <附件所属文档ID> --attachment-id <附件资源ID> --save-dir workspace/materials
```

### drive upload-file

上传本地文件到云文档。

**注意**： 直接上传，无需提前检查是否存在同名文件。

| 参数 | 说明 |
|------|------|
| `--file-path` | 本地文件路径 |
| `--folder-id` | 目标文件夹的 `file_id`；不传则使用当前会话目录；传 `0` 为根目录 |
| `--location` | 目标文件夹路径（如 `工作/项目A`）；`--folder-id` 优先 |

**返回值**

```json
{
  "success": true,
  "data": {
    "file_id": "文件ID",
    "name": "文件名",
    "link_url": "云文档访问链接",
    "size": "1.23 MB",
    "ctime": "创建时间(ISO 8601)",
    "created_by": {"id": "创建者ID", "name": "创建者名称"}
  },
  "message": "上传成功，云文档文件名为: xxx.docx，链接为: https://..."
}
```

**调用示例**

```bash
# 默认上传到当前会话目录
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive upload-file --file-path /tmp/report.docx

# 上传到根目录
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive upload-file --file-path /tmp/report.docx --folder-id 0

# 按路径上传
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive upload-file --file-path /tmp/report.docx --location "工作/项目A"
```

### drive move-file

移动文件到目标文件夹。

| 参数 | 说明 |
|------|------|
| `--file-id` | 源文件 ID |
| `--dst-parent-id` | 目标文件夹 ID；`0` 表示根目录 |
| `--dst-drive-id` | 目标云盘 ID；不传时按 `--dst-parent-id` 自动解析 |

**返回值**

```json
{
  "success": true,
  "data": {
    "file_id": "文件ID",
    "name": "文件名",
    "link_url": "云文档访问链接",
    "size": "1.23 MB",
    "ctime": "创建时间(ISO 8601)",
    "created_by": {"id": "创建者ID", "name": "创建者名称"}
  },
  "message": "文件已移动到文件夹 <dst_parent_id>"
}
```

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive move-file --file-id xxx --dst-parent-id {folder_id}
```

**失败排障。** 阶段为 `v7 metadata` 或 `v7 folder meta` 时，写请求尚未发出，可报告本次未移动。阶段为 `v7 move` 且只有超时等笼统异常时，移动结果未确认，不要自动重发。返回业务拒绝时直接转述原因。

### drive create-folder

创建文件夹。

| 参数 | 说明 |
|------|------|
| `--name` | 文件夹名称 |
| `--parent-id` | 父文件夹 ID；不传使用当前会话目录；传 `0` 为根目录 |

```bash
# 在指定文件夹下创建（用户给出目标文件夹 / 要求「在 X 下新建」时必须传 --parent-id）
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive create-folder --name "项目资料" --parent-id {folder_id}

# 未指定位置时，默认创建在当前会话目录
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive create-folder --name "项目资料"
```

### drive find-folder-by-path

按文件夹名称或 `/` 分隔的路径查找文件夹，返回最终文件夹 ID。

| 参数 | 说明 |
|------|------|
| `--path` | 文件夹名称或路径，例如 `工作/项目A` |

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive find-folder-by-path --path "工作/项目A"
```

### drive list-latest-items

获取最近访问/编辑的文件列表

| 参数 | 说明 |
|------|------|
| `--page-size` | 每页条数，最大 500，默认 20 |
| `--page-token` | 翻页 token，首次不传 |

**返回值**

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "file_id": "文件ID",
        "name": "文件名",
        "type": "file",
        "drive_id": "云盘ID",
        "link_url": "云文档链接",
        "mtime": "修改时间(ISO 8601)"
      }
    ],
    "next_page_token": "翻页token（无更多数据时为空）"
  },
  "message": "获取到 N 条最近记录"
}
```

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive list-latest-items --page-size 20
```

### drive list-folder-files

获取文件夹下的直接子项。文件夹本身也是 file，拥有 `file_id`，可再次传入本命令逐层下钻。

| 参数 | 说明 |
|------|------|
| `--folder-id` | 文件夹的 `file_id`（**必填**）；根目录用 `list-my-files` |
| `--page-size` | 每页条数，默认 100，范围 1–500 |
| `--page-token` | 翻页 token，首次不传，后续传 `next_page_token` |
| `--filter-type` | 只返回指定类型：`file` / `folder` / `shortcut` |
| `--order-by` / `--order` | 排序，如 `--order-by mtime --order desc` |

**返回值**

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "file_id": "F2",
        "name": "合同归档",
        "type": "folder",
        "drive_id": "V1",
        "parent_id": "F1",
        "ctime": "2025-11-01T08:00:00Z",
        "mtime": "2025-11-20T00:00:00Z"
      },
      {
        "file_id": "D1",
        "name": "续约计划.docx",
        "type": "file",
        "drive_id": "V1",
        "parent_id": "F1",
        "link_url": "https://365.kdocs.cn/l/xxx?lingxi_file_name=续约计划.docx",
        "mtime": "2025-11-19T23:00:00Z"
      }
    ],
    "next_page_token": "tok_2",
    "total": 64
  },
  "message": "获取到 100 个文件"
}
```

本页条目全部返回。`next_page_token` 非空时表示云端还有后续页，把它作为 `--page-token` 续页，其余查询条件保持不变。

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive list-folder-files --folder-id xxx
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive list-folder-files --folder-id xxx --filter-type folder
```

### drive search-files

按文件名或正文搜索云文档。

| 参数 | 说明 |
|------|------|
| `--type` | 搜索类型：`file_name` / `content` / `all`，**默认 `all`** |
| `--keyword` | 搜索关键字 |
| `--parent-ids` | 限定目录，逗号分隔；多个目录为 OR，**不递归** |
| `--page-size` | 每页条数，默认 20，范围 0–500（传 0 按 50） |
| `--page-token` | 翻页 token，首次不传 |
| `--file-type` | 可选：`file` / `folder` |
| `--file-exts` | 后缀过滤，逗号分隔 |
| `--with-total` | 返回总数 |

正文命中片段在 `highlights.file_content`，名称命中片段在 `highlights.file_name`，片段带 `<em>` 标记。

`--parent-ids` 只覆盖每个目录的**直接子文件**。要含子目录，先用 `list-folder-files --filter-type folder` 取子文件夹 ID，再一并传入。

**返回值**

```json
{
  "success": true,
  "data": {
    "items": [
      {
        "file_id": "D000",
        "name": "客户续约评估-000.docx",
        "type": "file",
        "drive_id": "V1",
        "mtime": "2025-11-20T00:53:20Z",
        "highlights": {
          "file_content": ["客户A存在<em>续约风险</em>，需在月底前确认采购计划。"],
          "file_name": ["客户<em>续约</em>评估"]
        }
      },
      {
        "file_id": "D002",
        "name": "续约条款对照-002.docx",
        "type": "file",
        "drive_id": "V1",
        "mtime": "2025-11-19T23:53:20Z",
        "highlights": {
          "file_content": ["附件列出<em>续约</em>条款变更点。"],
          "file_name": ["续约条款对照"]
        }
      }
    ],
    "next_page_token": "tok_2",
    "total": 37
  },
  "message": "搜索到 100 个结果"
}
```

`next_page_token` 非空时作为 `--page-token` 续页，沿用原关键词、范围、筛选和排序条件。同一次搜索累计最多取前 500 条：已取条数加下次请求的 `--page-size` 不得超过 500，接近上限时缩小页大小，或按目录拆成多次查询。

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive search-files --keyword "周报" --page-size 20
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive search-files --type content --keyword "续约风险" --parent-ids F1,F2
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive search-files --type file_name --file-type folder --parent-ids F1
```


### drive rename-file

重命名文件（夹）。

| 参数 | 说明 |
|------|------|
| `--file-id` | 文件 ID |
| `--dst-name` | 新文件名，须含后缀 |
| `--drive-id` | 可选，云盘 ID |

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive rename-file --file-id xxx --dst-name "新名称.otl"
```

### drive copy-file

复制文件到指定目录。

| 参数 | 说明 |
|------|------|
| `--file-id` | 源文件 ID |
| `--dst-parent-id` | 目标文件夹 ID；`0` 表示**某个盘**的根目录 |
| `--dst-drive-id` | 目标云盘 ID；指向具体文件夹时可省略 ；`--dst-parent-id 0` 时**必填** |
| `--drive-id` | 可选，源云盘 ID |

**调用示例**

```bash
# 复制到具体文件夹：盘 ID 可省略
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive copy-file --file-id xxx --dst-parent-id PID

# 复制到某个盘的根：必须显式指定盘 ID
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive copy-file --file-id xxx --dst-parent-id 0 --dst-drive-id DID
```

### drive save-as-file

将文件另存为到指定目录。

| 参数 | 说明 |
|------|------|
| `--file-id` | 源文件 ID |
| `--dst-drive-id` | 目标云盘 ID |
| `--dst-parent-id` | 目标文件夹 ID |
| `--name` | 可选，目标文件名 |
| `--on-name-conflict` | 可选：`fail` / `rename` |

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive save-as-file --file-id xxx --dst-drive-id DID --dst-parent-id PID
```

### drive list-my-files

浏览「我的云文档」根目录。

> 列根目录用本命令，**不要**用 `list-folder-files --folder-id 0`。

| 参数 | 说明 |
|------|------|
| `--page-size` | 每页条数，默认 50，范围 1–500 |
| `--page-token` | 翻页 token，首次不传 |

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive list-my-files
```

### drive list-deleted-files

获取回收站文件列表。

> 返回的 `items[].file_id` 用于 `restore-deleted-file`，**勿与 `get-file-info` 的 id 混用**。

| 参数 | 说明 |
|------|------|
| `--page-size` | 每页条数，默认 20，范围 1–100 |
| `--page-token` | 翻页 token，首次不传 |

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive list-deleted-files
```

### drive restore-deleted-file

将回收站文件还原到删除前的位置。

**影响用户数据，执行前必须向用户确认。**

| 参数 | 说明 |
|------|------|
| `--file-id` | 回收站文件 ID，须取自 `list-deleted-files` 的 `items[].file_id` |

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive restore-deleted-file --file-id xxx
```

### drive delete-file

将文件移入回收站（误删可用 `restore-deleted-file` 找回）。

**影响用户数据，执行前必须向用户确认。**

> **仅支持单个文件**。文件夹 / 复合文件需批量删除接口，当前规格未提供，不得用本命令替代。

| 参数 | 说明 |
|------|------|
| `--file-id` | 文件 ID |
| `--drive-id` | 可选，文件所在云盘 ID；不传自动解析 |

**调用示例**

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive delete-file --file-id xxx
```

### drive upload-mindmap

将 FreeMind `.mm`、XMind `.xmind` 或 Mermaid `.mmd` / `.mermaid` 保存为可编辑的原生思维导图：

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive upload-mindmap \
  --file-path workspace/路线.xmind --name 路线
```

也可用 `--mermaid` 直接传原始文本，与 `--file-path` 二选一：

```bash
python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive upload-mindmap \
  --mermaid 'mindmap
  路线
    第一步
    第二步' --name 路线
```

Mermaid 仅支持 `mindmap`，自动转为 FreeMind 后上传，保留文字和层级，不保留形状；图标、样式等不支持的语法会报错。

**限制**：输入文件及解压后的导图内容 ≤ 5 MiB，双重编码后的请求体 ≤ 10 MiB，最多 200 层（含根节点；这些数值为客户端保护值，非平台限制）；`.xmind` 仅支持单画布；`.mm` 必须单根且不含 DTD/实体声明；`.mm`、Mermaid 文本及 XMind 的 `content.json` 须使用 UTF-8。

`--name` 可省略，默认使用源文件名并补 `.pof`，原始文本默认 `mindmap.pof`；未传 `--parent-id` 时自动移至当前会话目录。若创建成功但移动失败（`"success": false` 且 `data` 仍可能含 `file_id`），先用 `get-file-info` 核查已有文件，禁止自动重试创建。需要确认位置且已知目标目录 ID 时，用 `drive list-folder-files` 按文件 ID 核对；创建结果只有名称时，可用 `drive list-my-files` 核查根目录；同名或未查到都无法确认本次创建结果，禁止自动重建。

### 错误处理

| 错误 | 原因 | 解决方案 |
| ---- | ---- | -------- |
| CLI 失败（`"success": false` 或 exit code 非 0） | 参数错误、网络/服务端失败等 | 读取 stdout JSON 的 `error`（及可能的 `error_type`），禁止忽略后继续写操作 |
| 获取下载地址失败 | 文件无权下载或不存在 | 检查 `--file-id` 是否合法 |
| 无权限 / 申请访问权限 | 当前用户无权访问该文件 | **立即终止所有操作**，告知用户无权限并建议联系文件所有者授权。禁止尝试浏览器、wget 等变通方案 |

---

## 二、ET（在线表格 / 智能表格）

使用前必须先读取完整文档：

```
{skill_path}/wps-docs/et/et_guide.md
```

涵盖能力：创建和编辑在线表格（.xlsx）或智能表格（.ksheet），两种文件类型共用同一套 API。包括数据读写、公式、格式美化、图表、条件格式、数据透视表和图片插入等（详见 et_guide.md）。

---

## 三、DbSheet（多维表）

DbSheet 功能作为本技能的子模块，使用前必须先读取完整文档，完整文档请读取：

```
{skill_path}/wps-docs/dbsheet/dbsheet_guide.md
```

涵盖能力：查询 Schema、列举/检索/创建/更新/删除记录，以及数据表、字段、视图和表单元数据管理（详见 dbsheet_guide.md）。

---

## 四、AP（智能文档）

AP 功能作为本技能的子模块，使用前必须先读取完整文档：

```
{skill_path}/wps-docs/ap/ap_guide.md
```

涵盖能力：导出智能文档为 Markdown、创建智能文档、查询文档块结构、插入/删除/更新块内容，以及发现内嵌附件）。

---

## 云文档交付规范


凡是通过本技能创建或上传云文档后，向用户交付结果时，按系统提示词里的 `<delivery_format>` 规则处理。

- `link_url` 取 API 返回值中的 `link_url` 字段，该字段已包含 `lingxi_file_name` 参数，**直接使用，禁止截断或替换为裸链接或对文件名重新编码/解码**
- 文件名原样作为卡片标题
