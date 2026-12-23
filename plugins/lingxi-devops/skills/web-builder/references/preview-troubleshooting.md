# 预览故障排查

仅在用户反馈版本卡片预览失败、发布后的访问链接打不开，或提供预览错误码时读取。先区分失败入口，再按对应流程核对；没有足够信息时，不猜测原因。

## 发布后的访问链接打不开

检查用户提供的链接，未提供时请用户发链接。`/webpages/` 不是完整应用的发布入口，遇到此类链接时，只询问用户是否需要模型帮忙重新发布，不解释链接类型或资源打包细节；用户同意后按 [发布流程](app-hosting.md#发布或更新已发布版本) 获取 `/apps/` 链接。

已是 `/apps/` 时检查发布状态与资源加载错误；本地版本卡片预览失败按下文排查。

## 本地版本卡片的排查顺序

1. **先复核卡片**：找到被点击卡片的 `lingxi-artifact`，对照该版 `create-version` 或 `version-restore` 成功结果，核对 `project_path`、`app_id`、`version_id`、`version_no`、`commit_id`。原文不可见时请用户提供；成功结果不在上下文时可[查询云端版本](app-hosting.md)。字段不符先纠正；恢复卡片使用新版本身份，不拿当前 HEAD 代替历史版本，也不猜测 ID。
2. **再核对请求**：按反馈时间查本机客户端日志中的 `project/version/preview` 请求与响应；无法读取时请用户提供。对照请求中已有的字段与卡片；`version_no` 未传不视为卡片错误。字段不符时先查卡片到 RPC 的传参。
3. **最后定位失败**：根据响应的 `error.data.detail.code` 按下表处理；RPC 成功但页面打不开时，检查 `file_path`、`preview_root`、`entry` 及页面加载错误。预览错误不会自动进入模型上下文，不凭页面现象猜错误码。

## 预览的执行边界

客户端调用 `project/version/preview`，由 app-server 内部调用预览 CLI。模型不需要主动执行 `current-preview` 或 `version-preview`，也不需要把这些命令交给用户。

- 旧卡片没有 commit：先找当前项目的静态产物，缺失时自动调用已有静态化脚本构建当前项目。
- 指定 commit：优先复用缓存或导出该 commit 的静态产物；缺少产物时使用目标 commit 的源码隔离构建并缓存，不使用当前工作区源码代替历史版本。
- 缺少 `dist` 本身不代表源码丢失。自动构建仍失败时，再根据错误进行诊断。

本地 `.web_builder/project.json` 缺失时，只要预览请求带有原卡片的 `app_id`，app-server 就会查询云端 App，确认当前用户归属与返回 ID 后补写绑定并继续。已有旧绑定必须与请求一致；已有主绑定不匹配或损坏不会被覆盖。云端查询失败时不写绑定，也不自动新建 App。

需要进一步核对云端身份时，使用 [云端版本与发布](app-hosting.md#查询已有-app) 中的 `get-app`，无需手工调用 HTTP 接口。

## 错误与处理

恢复 CLI 的错误可直接从工具结果获得；不需要在项目中另写预览日志。

| 错误码 | 检查与处理 |
|---|---|
| `PREVIEW_SOURCE_NOT_FOUND` | 检查项目路径、源码及 `package.json` 是否存在。原生 HTML 检查实际入口；构建型项目检查根目录或 `frontend`。历史预览检查目标 commit 的文件，不能仅凭当前工作区有源码就认定旧版本可构建。源码确实缺失时说明缺失项，不伪造页面或版本。 |
| `PREVIEW_BUILD_FAILED` | 检查 Node/npm 环境、构建配置、依赖及源码。复用 `web-builder` 的 `staticize` 构建入口定位实际报错并修复，不另写一套构建流程。历史问题在目标源码的临时副本中诊断，不编辑预览缓存或覆盖当前工作区。 |
| `PROJECT_APP_MISMATCH` | 核对请求的项目路径、App ID 与本地绑定；主绑定在 `.web_builder/project.json`，旧项目可能使用 `.lingxi/app.json`。指出不一致来源，不删除或篡改绑定来绕过校验，也不另建 App。 |
| `PROJECT_BINDING_LOOKUP_UNAVAILABLE` | app-server 未配置可用的 App 查询客户端，检查客户端运行配置。 |
| `PROJECT_BINDING_WRITE_FAILED` | 云端确认成功但本地绑定未能保存，检查目录权限、文件系统及磁盘；不要重复创建 App。 |
| `VERSION_IDENTITY_MISMATCH` | 恢复目标的版本 ID、commit、App 或版本号不对应，重新查询目标版本记录，不混用不同版本的字段。 |
| `VERSION_IDENTITY_UNVERIFIED` | 恢复目标的本地凭据缺失或损坏，且目标身份无法确认；检查云端记录、登录态与网络，不跳过恢复校验。 |
| `VERSION_OPERATION_CANCELLED` | 预览因请求取消、断连、账号切换或客户端关闭而结束，重新打开卡片可重试。 |
| `VERSION_ENTRY_NOT_FOUND` | 检查入口参数和实际构建产物，确认构建是否生成所需 HTML；不要将 SPA 的源码入口当作可直接打开的产物。 |

修复当前项目时，使用静态交付文档中的构建与验证流程；如果修改了源码，按正常交付流程创建新 Version 并输出新卡片。仅诊断问题或重试预览不需要创建版本；未实际验证前，不宣称预览已经恢复。
