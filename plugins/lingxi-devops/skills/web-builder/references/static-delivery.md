# 静态交付

原生 HTML、React/Vite 或其他能够脱离运行中服务独立使用的项目读取本页。首次生成和每次修改都必须完成以下闭环，不得在创建 Version 前输出 artifact：

```text
创建或定位项目 → 实现 → staticize（仅构建型项目）→ 按需 Browser 验证 → create-version → lingxi-artifact
```

各命令均先按当前默认权限执行；某条命令失败不表示后续命令也需要提权。

macOS 上的 `create-app` 会先验证 Git 是否真正可用，不能把尚未安装 Xcode
Command Line Tools 时的 `/usr/bin/git` 占位程序当作 Git。若命令报告需要安装
Lingxi Portable Git，先向用户说明“不安装 Git 将无法支持历史回溯和版本管理”，
取得用户授权后，以提升权限原样重试这一次 `create-app`；此授权只用于写入当前用户的
`~/Library/Application Support/WPS 灵犀/serverdir/tools/git/`，不需要管理员或 root
权限。不要执行 `xcode-select --install`，也不要自行下载、解压或上传 Git 包。CLI
会在下载前检查安装目录，按当前架构只下载一次、校验并安装到固定位置；后续会话的
`create-app` 会自动发现并复用。若授权后仍然失败，报告实际错误，不要反复申请权限或
重复下载。

需要脱离 `webdev` 直接执行原生 Git 命令时，不要假设 `git` 已在当前会话的
`PATH` 中。先执行以下探测命令，并使用最后一个 JSON 结果中的 `git_path` 绝对路径：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" git-path
```

同一段工作中复用这个绝对路径。新会话可再次探测固定安装位置；已安装时不会重复下载。

## 1. 创建或定位项目

新建静态项目的第一步是创建独立项目目录、Git 仓库和云端 App：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" create-app <项目目录> --name "<应用名称>"
```

命令通过运行时登录态完成操作。不要直接调用托管 HTTP 接口，也不要自行处理或保存登录凭证。新建成功结果包含：

```json
{
  "project_path": "<项目目录绝对路径>",
  "app_id": "<云端 App ID>",
  "git_path": "<Git 可执行文件绝对路径>",
  "response": { "id": "<云端 App ID>" }
}
```

后续命令使用返回的 `project_path`；直接执行原生 Git 时使用返回的 `git_path`。

`create-app` 会将 `app_id` 保存到 `.web_builder/project.json`，重复调用会复用已有绑定。
`create-version` 自动读取它；若传入 `--app-id`，必须与绑定一致。
修改已有项目时沿用原 `project_path` 和 `app_id`，artifact 也使用此 ID。

命令参数可使用绝对项目路径；shell 已在项目根目录时也可使用 `.`。不要进入项目后再次传项目名，否则会错误指向嵌套路径。

推荐布局：

```text
# 原生页面                    # React/Vite
project/                      project/
├── index.html                ├── src/
├── assets/                   ├── public/
├── styles.css                ├── package.json
└── app.js                    ├── vite.config.*
                              └── dist/
```

原生单文件页面可内联 CSS 和 JavaScript，不强制创建 `package.json`。

### 升级现有 HTML

本轮 `iab_context` 带有 `source_file_path` 时，直接沿用上下文给出的目标 `project_path` 和已绑定的 `app_id`。原 HTML 及其资源留在原位。

1. 先读原 HTML，核对它引用的 CSS、JavaScript、图片等资源。在目标目录内优先复用原文件和目录结构，只调整迁移所需的入口或资源路径。纯 HTML 继续按静态页面交付。
2. 保持原页面的布局、配色、字体、组件样式、文案和已有交互。仅要求“升级为网页应用”或“升级并分享”时，不重做设计、不改技术栈、不增加功能。用户明确提出的变化只应用到对应部分。
3. 创建版本前，用浏览器在相同视口和相同页面状态下，对照原页与目标页的视觉效果和主要交互。修复迁移导致的明显差异，再完成版本和 artifact 交付。

## 2. 构建静态前端

原生 HTML 不需要构建或 `staticize`。React、Vite、SPA 或其他构建型静态前端直接执行：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" staticize <项目目录>
```

`staticize` 会完成依赖准备、构建和静态化，并处理 Rollup 平台可选依赖；不要再单独执行 `install`、`build`、`npm install` 或 `npm run build`，也不要把 `@rollup/rollup-*` 写入项目依赖。

每次修改源码后重新 `staticize`。同一项目只保留固定的 `<项目目录>/dist`，不创建 `dist-static`；`--out` 仅兼容旧调用，正常情况省略，若必须传则只能指向同一个 `dist/`。

以 `staticize` 最后一条 JSON 为真实结果：`out` 是静态产物目录绝对路径，`file_path`
是浏览器预览入口的绝对路径，`entry` 是发布目录内的相对入口（通常为 `index.html`）。
`create-version --entry` 使用相对值，不传 `file_path`。这些路径用于构建、验证和创建 Version，最终 artifact 只输出项目与版本身份。

### 构建变量与静态限制

- `VITE_*` 会进入静态产物，只能包含可公开值，不能存放 Secret。
- staticize 前搜索源码实际读取的 `import.meta.env.VITE_*`，为必需值提供命令环境或 `.env.production`，并在应用初始化处检查缺失值。
- SPA 使用 Hash 路由，例如 `#/students`。
- 构建产物不能依赖 ES Module 入口、动态 `import()`、Worker、Service Worker 或必须具备 HTTP Origin 的功能。
- 页面不能通过相对路径 `fetch()` 读取本地 JSON；应在构建时内联或转为 JavaScript 数据。
- 远程 API 必须使用浏览器可访问的绝对 HTTPS 地址，并处理 CORS、超时和失败状态；`no-cors` 不能修复跨域。

若发现项目依赖 SSR、本地/私有后端、WebSocket、数据库或其他运行时服务，停止静态 artifact 流程，改用 [本地服务](local-service.md)。

## 3. Browser/CDP 验证

单页展示类静态网页（仅含常规轻量交互），或已有项目的文案、配色、样式及静态素材微调，完成编码（构建型项目通过 `staticize`）后无需 Browser 验证，直接进入下节创建 Version。多路由或含复杂状态/计算交互的项目按以下流程做最小闭环验证：

读取 [Browser Skill](../../browser/SKILL.md)，将最终入口绝对路径转换为 `file://` URL：Windows 路径使用 `file:///C:/.../index.html`，路径分隔符改为 `/`，空格等字符按 URL 编码。

| 类型 | 最终入口 |
|---|---|
| 原生 HTML | 项目内实际主 HTML，优先 `index.html` |
| React/Vite | `staticize` 返回的绝对 `file_path`，通常为 `<项目目录>/dist/index.html` |

宿主提供 `BROWSER_IN_APP_PORT` 且使用内置浏览器时，使用项目的真实 `app_id` 打开验证标签：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" open \
  --url "<最终入口 file:// URL>" --app-id "<项目 app_id>"
```

用命令返回的 `target_id` 作为后续 Browser 操作的 `--target-id`。应用标签使用应用分享，打开标签不创建版本。客户端未确认应用身份时，报告错误，不另开普通标签；非 IAB 环境继续用 Browser Skill 打开入口。

使用该 TargetId 做一次最小主流程闭环检查：确认首屏正常渲染无报错，并跑通 1 条核心交互或主路由即止，不要逐个功能点逐步验证。

为验证新建页面并记录每个 `TargetId`。正式交付仍输出 `lingxi-artifact`，由卡片打开对应版本。

验证结束后，关闭本轮为验证新建的页面，再用 `tabs_list` 确认目标已消失；验证失败也清理这些临时页。不要关闭用户已有页面或从版本卡片打开的项目页。

```bash
python "$SKILL_PATH_BASH/browser/scripts/cli.py" tabs_close --target-id <验证页TargetId>
python "$SKILL_PATH_BASH/browser/scripts/cli.py" tabs_list
```

关页不支持或失败时如实说明，不将残留验证页当成交付页面。

只有 Browser 明确返回当前环境不支持或无法打开 `file://` 时，才用 Bash 工具设置 `run_in_background: true` 启动兜底预览：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" preview serve <项目目录> --root <入口所在目录>
```

记录返回的 `background_pid`，用返回的 `localhost` URL 完成同样的 Browser 验证；IAB 中仍用 `webdev open` 并携带项目的 `app_id`。结束后调用 `await(task_id=background_pid, timeout=1, terminate=true)` 停止服务。临时 Preview 只用于兼容性兜底，不是交付地址。

## 4. 创建 Version

新建静态项目和每次成功修改都必须在完成构建与按需验证后创建本轮云端 Version：

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" create-version <项目目录> \
  --resource-dir <静态产物目录> \
  --entry <入口相对路径> --message "<本次修改摘要>"
```

- 原生 HTML 的 `resource-dir` 是项目根目录，入口是实际主 HTML。
- React/Vite 的 `resource-dir` 是 staticize 返回的 `out`，`--entry` 是返回的相对 `entry`；绝对 `file_path` 只用于预览。
- 命令提交源码、构建配置和已验证静态产物的 Git 快照，并自动打包、上传静态产物；无需另行制作 ZIP。
- 交付清单 `.web_builder/snapshot.json` 随 commit 保存，记录产物目录、入口和文件集合；上传 ZIP 从该 commit 导出，重试时内容及 ZIP 摘要保持一致。
- 成功结果中的 `version_id`、`version_no`、`commit_id` 是本次 artifact 的版本身份，必须按系统协议原样填写。云端分配 `version_no` 后，CLI 创建 `lingxi/vN` 附注 tag，保存云端身份、commit、修改摘要、提交时间、静态入口与 ZIP Hash；tag 目标 commit 不移动。
- `dist/` 即使被 `.gitignore` 忽略也会加入快照；项目内 `.web_builder/tmp/`、`node_modules/`、缓存、历史预览目录和真实 `.env*` 不会新加入 Git。
- 不得在参数、输出或项目文件中写入 Cookie。

App 或 Version 创建失败时停止交付，不得伪造 ID 或成功结果。上传失败返回 `VERSION_UPLOAD_FAILED` 和已经保存的 `commit_id`；用 `create-version <项目目录> --commit-id <原 commit_id> --message "<原摘要>"` 重试，CLI 从原 commit 上传，不读取或提交当前工作区。

云端成功但 tag 写入失败或冲突时，结果仍包含真实版本身份和 `warnings`，不要重新创建 Version，也不要移动已有 tag 的目标 commit。对相同 commit 重试时，已有轻量 tag 可补为附注 tag；已有且一致的附注 tag 原样复用。

使用 `get-local-version <项目目录>` 读取当前 HEAD 对应的版本元数据，或增加
`--version-no <N>` 查询历史版本。直接解析 Git tag 的目标 commit 时必须使用
`lingxi/vN^{commit}`；裸附注 tag 的对象 ID 不能当作 `commit_id`。

需要查询云端版本、发布状态、发布或取消发布时，按 [云端版本与发布](app-hosting.md) 使用
`list-versions`、`get-publish`、`publish`、`unpublish`。用户明确要求发布到外网或更新已发布版本时才调用 `publish`，成功后返回访问链接。创建 Version 不自动公开发布，本地预览也不要求发布。

## 历史预览与恢复

预览由 Desktop 调用 `project/version/preview`，模型无需主动调用预览 CLI。用户反馈预览失败时，按需读取 [预览故障排查](preview-troubleshooting.md)。恢复通过 LUI 用户消息交给模型，模型调用已有 CLI，不调用 restore RPC。

```bash
bash "$SKILL_PATH_BASH/web-builder/scripts/webdev" version-restore <项目目录> \
  --app-id <app_id> --version-id <version_id> --commit-id <commit_id> --version-no <N>
```

恢复会先核对目标 `app_id`、`version_id`、`commit_id`，以及提供时的 `version_no`。优先使用本地附注 tag；旧轻量 tag 或本地凭据缺失时查询云端版本列表，可能需要登录与联网。`VERSION_IDENTITY_MISMATCH` 表示目标身份不对应，`VERSION_IDENTITY_UNVERIFIED` 表示暂时无法确认；不得忽略校验继续恢复或猜测版本身份。

用户要求“恢复到 Vn”时，复用原项目路径和 App 绑定。优先使用恢复消息携带的目标版本信息；未携带时用 `get-local-version <项目目录> --version-no <N>` 查询本地附注 tag。旧轻量 tag 只有 commit、没有云端 Version ID 时，使用 `list-versions --app-id <app_id>` 并按 `next_cursor` 翻页，匹配同一版本号及 commit；列表中的 `id` 对应 CLI 的 `--version-id`。不能用当前预览版本或最新版本替代用户指定的目标，不能猜测 ID。

CLI 检查工作区干净，精确还原目标 commit 的受管文件，并删除目标中不存在的受管文件；保留 `.env`、依赖、缓存、本机配置和项目 App 绑定。未跟踪文件与目标路径冲突时停止。已有的 `plan.md` 随快照恢复，新项目不强制创建它。`WORKTREE_DIRTY` 或路径冲突时向用户说明，不自行执行 `reset --hard`、`clean`、提交或 stash 来绕过检查。

恢复后由 `create-version` 统一创建新 commit 和云端 Version，保留原有提交与 tag。上传失败的错误包含 `local_restored=true` 和新的本地 `commit_id`：说明本地已恢复、云端版本未确认，使用 `version-restore ... --retry-commit-id <该 commit_id>` 继续上传，不重新执行文件恢复。若 HEAD 已变化则拒绝重试。

`version-restore` 已在内部完成版本创建。命令成功后，直接使用返回的新 `app_id`、`version_id`、`version_no`、`commit_id` 和 `project_path`，按下节输出 `lingxi-artifact`，让客户端渲染新版本卡片。项目名称与类型沿用已有项目；`main_file` 只在该源码文件仍存在时填写。不得再次调用 `create-version`，不得输出目标旧版本身份；例如当前 V3 恢复 V1，交付的是返回的新 V4。恢复不自动发布，也不需要重新构建或修改已恢复的文件。

恢复失败时说明实际阶段，不输出成功 artifact；仅当云端 Version 已确认成功后下发新卡片。成功结果带 tag 警告时仍使用真实返回值，不重复创建版本。

恢复时同路径文件直接覆盖；仅移除目标中不存在的受管文件和文件/目录形态冲突。
`RESTORE_WRITE_FAILED` 表示已经回滚，`RESTORE_ROLLBACK_FAILED` 表示回滚未完成，
必须检查项目文件，不能声称工作区未变化。

CLI 异常导致恢复失败时，由模型检查当前状态并用 Git 接手，再继续版本创建和卡片交付；沿用文件保护规则，不重复已完成的步骤。

## 5. 输出 artifact

每次 Version 成功后，按照系统提示中的 `lingxi-artifact` schema 输出 `name`、`type`、`project_path`、`app_id`、`version_id`、`version_no` 和 `commit_id`。版本身份逐项取自本次成功结果；`main_file` 仅在明确源码视图默认文件时按需填写。

预览入口与资源目录统一由客户端调用 `project/version/preview` 获取：`file_path` 是实际入口，`preview_root` 是该版本的预览资源目录，`entry` 是相对入口。artifact 不输出 `file_path`、`dist_path`、`entry`，也不保存预览缓存路径。后续编辑始终使用 `project_path`，不能把历史预览目录作为源码项目目录。

原生单 HTML 与 SPA 使用相同的 artifact 语义；不要额外输出 `file:///` 或把入口 HTML 当作普通文件链接。存在多个 HTML 时优先 `index.html`，没有时使用任务确定的主页面，其余文件仍属于同一静态集合。

保持干净交付：Browser 截图只用于验证，不在最终回复中展示、附加或引用。最终回复只需简短说明完成情况，并输出系统要求的 `lingxi-artifact`；除非用户明确要求，不附带预览图片、截图、文件链接或冗长的实现与验证过程。
