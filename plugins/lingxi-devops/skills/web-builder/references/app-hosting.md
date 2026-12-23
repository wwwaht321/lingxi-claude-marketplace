# 云端版本与发布

本页用于查询已有 App、读取本地版本元数据、查询已有 App 的云端版本、查询发布状态、发布和取消发布。管理接口以 lingxi-server 为准。

所有命令通过统一入口调用：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" <command> ...
```

## 环境与项目身份

从已有项目 `.web_builder/project.json` 读取真实的 `app_id`，不要为发布重新创建 App。
命令使用运行时 `TMP_LX_UUID` 中的登录态；存在 `CC_REGION` 时，自动透传为
`x_cc_region`。不要在命令参数、源码、输出或项目文件中保存 Cookie，也不要自行拼接管理 HTTP 请求。

管理请求默认访问 `https://lingxi.wps.cn`。命令成功时输出服务端 `data` 的 JSON，失败时返回非零退出码；鉴权失败、网络失败或版本冲突均不能声明为发布成功。

## 查询已有 App

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" get-app --app-id <app_id>
```

调用 `GET /api/public/v1/aiapps/{app_id}`，校验当前用户归属，返回 `id`、`name`、`app_type`、`session_id`、`app_status`、发布状态及时间等信息。不需要本地绑定文件，也不会创建 App 或修改绑定。

绑定丢失时可从已有卡片、IAB 上下文或版本记录取得真实 App ID，再用此命令核对云端信息；查询成功本身不证明 App 与某个本地目录对应。不要因本地绑定丢失重复调用 `create-app`。客户端预览请求携带原卡片的 `app_id + project_path` 时，app-server 会在绑定缺失的情况下查询云端并恢复绑定；已有绑定冲突或损坏仍会拒绝。

## 查询本地版本信息

`create-version` 成功后将版本信息保存到 `lingxi/vN` 附注 tag。模型可以离线读取，
无需从会话文本或 artifact 反查：

```bash
# 当前 HEAD 对应的已创建版本
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" get-local-version <项目目录>

# 指定历史版本
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" get-local-version <项目目录> --version-no 2
```

结果包含 `schema_version`、`app_id`、`version_id`、`version_no`、`commit_id`、
`commit_message`、`committed_at`、`frontend_index_path`、`frontend_resource_hash`。
元数据只来自已经成功创建的云端 Version，不保存登录凭据、本机绝对路径、发布状态或分享地址。

旧的轻量 tag 仍能查询，但会返回 `metadata_missing=true`，只包含已有的 App、版本号和
commit 映射；此时通过下面的云端版本列表补查 `version_id`。对相同 commit 重试
`create-version` 后，CLI 可利用云端幂等返回的结果补齐旧 tag，保持其目标 commit 不变。
已有附注 tag 的元数据不会被覆盖；冲突和写入失败通过成功结果中的 `warnings` 报告。

## 查询云端版本列表

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" list-versions \
  --app-id <app_id> --limit 20

bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" list-versions \
  --app-id <app_id> --limit 20 --cursor '<next_cursor>'
```

命令调用 `GET /api/public/v1/aiapps/{app_id}/versions`，返回 `items` 和
`next_cursor`。`--limit` 默认 20，范围 1–100；后续请求原样传入服务端游标。
列表按 `version_no DESC` 排序，条目中的 **`id` 就是后续发布需要的 `version_id`**。
不要根据版本号、commit 数量或列表位置生成 ID。

版本记录包含 `version_no`、`commit_id`、`commit_message` 等信息。需要查找 V1 或
某个 commit 时，查询列表并按返回值匹配；未找到且存在 `next_cursor` 时继续分页。
这些查询不修改项目文件、Git HEAD、tag 或云端发布状态。

## 查询发布状态

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" get-publish --app-id <app_id>
```

命令调用 `GET /api/public/v1/aiapps/{app_id}/publish`，返回：

- `publish_status`：0 为未发布、1 为已发布、2 为已封禁。
- `latest_version_id`、`latest_version_no`：存在 Version 时提供，用于确认当前最新版本。
- `published_version_id`、`published_version_no`、`has_new_version`：已发布时提供。
- `publish_url`：平台返回的稳定地址；该字段存在不代表已发布，须同时检查 `publish_status`。

## 发布或更新已发布版本

仅在用户明确要求发布到外网或更新已发布版本时执行。先用 `get-publish` 查询当前发布状态和 `latest_version_id`；没有云端 Version 时，先按静态交付流程完成验证与 `create-version`。

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" publish \
  --app-id <app_id> --version-id <latest_version_id>
```

命令调用 `POST /api/public/v1/aiapps/{app_id}/publish`，请求体为 `{"version_id":"<version_id>"}`，首次发布和更新已发布版本使用同一命令。服务端只接受当前最新 Version；版本冲突时重新查询状态并核对用户要发布的内容，不自动替换版本 ID 重试。

成功结果包含 `app_id`、`publish_id`、`publish_status`、`published_version_id`、`published_at`、`publish_url`。CLI 核对 App、已发布版本、发布状态及链接后才输出成功结果；以 Markdown 可点击链接 `[访问应用](publish_url)` 交付，URL 使用服务端返回值，不自行拼接，也不放入代码块。网络错误或响应无法确认时，用 `get-publish` 核对实际状态，不声称发布成功。

应用发布后的访问链接路径为 `/apps/<publish_id>/`，例如 `https://publish.lingxispace.cn/apps/TyEYPUBL6/`。用户反馈链接打不开时，按 [预览故障排查](preview-troubleshooting.md#发布后的访问链接打不开) 处理。

普通创建、修改、恢复版本不会自动发布；本地预览失败仍按预览故障排查处理，不通过发布绕过预览问题。

## 取消发布

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" unpublish --app-id <app_id>
```

命令调用 `DELETE /api/public/v1/aiapps/{app_id}/publish`。取消发布可重复调用，
保留 App、Git 历史和云端 Version，不删除项目文件。成功返回 `app_id` 和 `publish_id`，
可再调用 `get-publish` 确认状态。
