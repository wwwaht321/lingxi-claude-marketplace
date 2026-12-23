# PDF 脚本验收

不调用模型读取 PDF 页图（含抽查）；原始照片选材可看图。脚本只保证支持范围内的结构与可计算排版，不保证事实、图文语义或审美。

## 统一处置

| agentAction.action | 行为 |
|---|---|
| deliver | 交付返回的正式 PDF 并结束；warning 只报告 |
| repair_source | 按报告中的具体问题修复 HTML，最多三轮，每次使用新输出名 |
| stop | 报告阻塞原因并停止，不能看图补判或盲目重试 |

顶层和 errors 内的 suggestedAction 与 agentAction.message 相同，code/reason 保留原始证据。不要把 unknown 复述成 fail 或把 stop 记成 repair_source。

## 源门禁与最终门禁

源页面先检查。确定的编写规范违规（例如非空伪元素文字、表格缺列、越界）为 fail；无法确认的布局仍 unknown。两者均在导出前阻断，SOURCE_PREFLIGHT_FAILED，rendered/published:false、source.exported:false，没有 candidate.pdf/validated.json。

此阶段保留 source-manifest.json、source-preflight.json、qc-report.json 和 report.json；quality.scope:source-only，accepted:false，清单没有 PDF 哈希。只证明源规则，不代表最终 PDF。

源通过后导出，最终完整门禁仍使用 PDFium 和源/PDF 哈希；丢字、错页、不可见、占位符等不能交付。最终 unknown 仍 stop。正常构建 validation.pngs:[] 合法；所有页仍本地渲染。render-pages:all 是本地诊断能力，不能据此调用模型。成功后不重复 render/validate，不因 advisory 换图美化。

stdout 被截断时可用 pdf_tools.sh report <reportPath> 读一次摘要，不手写 Python 反复读 JSON。

## 分阶段恢复与诊断

- 宿主只保证同一会话的 Agent run 互斥，后台 Bash 进程仍可能重叠。构建以操作系统文件锁保护同一任务状态；结束时关闭句柄释放，空 `.lock` 文件保留，存在文件不表示任务仍在运行。旧版遗留的 `.lock` 目录不自动删除或接管，遇到时报告并停止；升级后在新会话/用户轮次测试。退出时新增的告警同步保存到 report.json，并由报告摘要透传。
- 源路径越出宿主 WORKSPACE_DIR 时，在建页前返回 source.path:fail / repair_source。仅复制当前任务自行生成的源及资源到已授权工作区；无法确认归属、资源引用或权限时停止。PDF 与验证输出路径越界直接停止，不创建外部输出、不改授权。宿主未提供工作区时保留离线调用兼容，由 Main 继续判定导航权限。
- 新增大小写变换和列表标记预检属于明确源 fail，可以修复后完整重验；原因不明的最终文字 unknown 仍 stop，不能凭猜测改为可修复或通过。
- 每次 IAB_UNAVAILABLE 先执行一次只读 Browser.getVersion 诊断探测，不重新注册 Session、不建页或关页。探测失败即停止；成功仅证明此刻通道可用，不证明原请求未执行。权限拒绝、接口不支持、Session 结束及用户取消不通过重试绕过。
- 只有失败的只读健康查询，或底层异常链明确表明连接被拒绝、原请求尚未发出时，才允许探测通过后重试失败步骤一次，不重跑整个构建。重试仍失败就停止，不再循环探测。session_start、建页、导航、脚本或打印超时均视为可能仍在执行，探测通过也不重发。取消本地等待不证明宿主取消了操作。
- 连接初始化共用最多 10 秒等待预算，原请求、探测和安全重试都计入；诊断探测单次最多 3 秒。WORKSPACE_DIR 存在时，工作区 .pdf-workflow/ 保存同一宿主 Session/Group、同一源文件的状态：源修复最多三轮，安全恢复共两次（connectionRetries），其中明确未发出的打印最多重试一次（printRetries）。换 PDF 文件名、验证目录或 Browser 命令编号不刷新额度。stop/deliver/未结束的构建不再次执行，新用户轮次使用新的宿主 Group。它是工作流保护，不是防止 Agent 更换源路径或环境的安全边界；无宿主上下文的离线调用不启用跨进程计数。
- 错误及 report 摘要保留 operation、exceptionType、elapsedSeconds、timeoutSeconds、targetId、requestMayStillBeRunning 和失败调用计时；connectionProbe/recoveryEvents 记录诊断结果及是否实际重试，原错误不被探测结果覆盖。retryAllowed:false 表示脚本已处理允许的恢复，Agent 不再追加重试。只正常回收本次明确创建的目标，不把 tabs_close 当作恢复手段；打印状态不明或通道不可用时报告延后回收，交由宿主生命周期处理，不关闭其他页面或结束共享 Session。

## 独立复验

仅在用户要求时执行：

```bash
bash "$SKILL_PATH_BASH/pdf/pdf-builder/scripts/pdf_builder.sh" validate report.pdf \
  --output .src/revalidate --source-manifest "<已导出且匹配的清单>"
```

独立命令只用 PDFium/Pillow，不连接 IAB。缺清单仅有 PDF 本体检查，scope:pdf-only、accepted:false；未绑定的源预检清单/哈希错配/必要 unknown 不通过完整验收。

运行任务不执行开发测试或另找浏览器。真实 IAB 最小表格验证可使用随包的 scripts/tests/fixtures/minimal-chinese-table.html；固定样本字体仍须与 doctor 确认结果一致。
