---
name: speech-to-text
description: 录音文件/视频音轨转文本（语音识别、ASR、转写）。当用户提供音频或视频文件（本地路径或公网 URL）并要求转写、听写、提取说话内容、生成会议纪要/待办事项/字幕/文字稿，或提到 mp3/wav/m4a/aac/amr/ogg/spx 等音频格式识别时使用本技能；视频文件（mp4/mov/mkv 等）会自动抽取音轨后转写。
---

# Speech to Text Skill（录音/视频转写）

用户给出音频或视频文件要求转写时使用本技能。

- 用户**只上传音频/视频、未说明处理意图**时（如仅发来一个 mp3），**用 ask 工具先询问是否需要转写成文字**，确认后再调用；不要直接转写。

## CLI 命令

`SKILL_PATH_BASH` 由宿主注入（含 `speech-to-text` 子目录的技能根目录），按下列形式直接调用。

**等待语义统一**：所有命令**默认等到终态**（`succeeded`/`failed`）；只有加 `--no-wait` 才立即返回，稍后再取结果。

- 转写（最常用，提交并等到终态）：
  `python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --file <本地音频或视频路径> [--format <fmt>] [--name <产物名主干>] [--segment <n>] [--no-speaker] [--no-timestamp] [--audio-track <n>] [--output-dir <目录>] [--timeout <秒>]`
- 公网音频 URL 转写：
  `python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" transcribe --url <http(s)音频地址> [--format <fmt>] [--no-speaker] [--no-timestamp] [--output-dir <目录>]`
- 凭任务号继续等结果（同样默认等到终态，succeeded 时落盘产物）：
  `python "$SKILL_PATH_BASH/speech-to-text/scripts/cli.py" query --task-id <task_id> [--name <产物名主干>] [--segment <n>] [--no-speaker] [--no-timestamp] [--output-dir <目录>] [--timeout <秒>]`
- 不等待（`transcribe` / `query` 通用）：给上面任一命令加 `--no-wait`
  —— `transcribe --no-wait` 只提交并立即给出 task_id，`query --no-wait` 只取一次当前状态；后续再 `query` 取结果。

## brief

`brief` 会作为操作卡片的标题展示给用户，只写命令实际做的事：

| 命令 | brief |
| --- | --- |
| `transcribe` | `提交 xxx 的转写任务` |
| `query` | `查询转写结果` |

转写是否完成一律以结果 `status` 为准，拿到 `succeeded` 前不要对用户说「转写完成」。

## 输出

- 成功：`{"ok": true, "data": {...}, "summary": {...}, "outputs": {"transcript_md": "..."}}`
  - `summary`：`char_count`（字数）/`speaker_count`（说话人数）/`text_preview`（前 80 字），据此向用户简述即可。
  - `outputs.transcript_md`：转写稿 Markdown 路径（仅 succeeded 时）。
- 失败：`{"ok": false, "error": "...", "status_code": n, "result": "...", "hint": "...", "retryable": bool}`。
  - `hint`：**面向用户的中文文案**（服务端已按语言本地化）；只要非空就**原文转达**给用户，不要改写、不要自行推测或重算其中的数值。

退出码 0 表示调用成功（**含 `status=failed` 的业务终态**），1 表示调用失败。

stderr 会给出 `ffmpeg_path`（`ffmpeg`/`ffprobe` 绝对路径），提交成功后还会给出 `{"event": "submitted", "task_id": "..."}`——即使后续命令被杀（如宿主超时），也能拿这个 task_id 调 `query`。

## 产物

转写结果由 CLI 生成 Markdown 转写稿，路径见 `outputs.transcript_md`；直接把这个路径给用户即可。

**命名规范（固定，不得自行改名）**：`<原音视频文件名>_转写.md`（原文件名去扩展名）。

- **分段转写**（音视频过长、切成多个音频分别提交）必须同样以**原始完整文件名**为主干，仅按顺序追加编号：`<原文件名>_转写_分段1.md`、`<原文件名>_转写_分段2.md`…… 分段提交时带 `--name <原文件名> --segment <n>`（n 从 1 递增），**不要**用 `part1`/`chunk2` 这类临时文件名当主干。
- 提交时已记下 task_id 对应的原文件名，之后的 `query --task-id` 会自动沿用；若产物名仍然是任务号（如跳目录/换会话），带 `--name <原文件名> [--segment <n>]` 重跑一次 `query` 修正。
- 同一个音视频只应产出一份 `<原文件名>_转写.md`（分段除外）。
- **说话人区分**：默认区分（≥2 人时渲染「说话人 N」前缀）；用户明确表示不需要区分、或明确要「不带说话人标识」的文稿时，加 `--no-speaker`（只影响转写稿呈现，提交参数与落盘 JSON 不变）。
- **时间戳**：默认保留（有分句数据就渲染 `[hh:mm:ss]`）；用户不想要时间戳时加 `--no-timestamp`。
- **不要重写全文、不要复述**；用户只要「说了什么」的概要时，基于 `summary.text_preview` 回答。（需生成会议纪要/待办时才读取转写稿，见下）

### 会议纪要 / 待办事项（按需）

会议、访谈、讨论类录音（可参考 `summary.speaker_count` / `text_preview` 判断），可基于转写稿提炼纪要或待办：

- 用户已明确要求 → 直接生成（此时需读取 `transcript_md`，内容长时分段读）。
- 用户未提及时 → 在转写完成后**用 ask 工具主动询问**是否需要会议纪要 / 待办事项、以及保存格式（Markdown（默认）/ Word `.docx` / 智能文档 `.otl`）；用户要才生成，不要就只交付转写稿。
- 非会议讨论类内容（如单人朗读、口述）不必主动询问。
- **分段转写后的纪要与待办只出一份**：读完全部 `_转写_分段*.md` 合并整理，命名 `<原文件名>_会议纪要.md` / `<原文件名>_待办事项.md`（**不加分段编号**），**不要**每个分段各出一份。

**会议纪要**

**读取转写稿（`transcript_md`，长时分段读）后自行整理输出**，结构：

```text
# 《<原文件名>》会议纪要

> **会议主题：**…
> **涉及人员：**…
> **关键时间节点：**…

## 会议摘要

（3~5 句）

## 会议内容

### 一、议题甲

#### 要点分组

- **小标题**：说明
- ……

### 二、议题乙

……

*内容由AI生成，仅供参考*

## 待办事项

1. 事项 - 负责人 - 时间节点
（无待办时写「本次无」）
```

- **会议内容要重新组织，不照抄转写原文**：按议题用 `###` 一级、要点分组用 `####`、中文序号（一、二、三…）形成层级；要点用列表分条，关键结论可加粗；合并口语重复，剔除无信息量的应答。
- **「会议内容」末尾固定加一行** `*内容由AI生成，仅供参考*`（斜体、独立成行，位于「待办事项」之前）。
- 待办事项逐条 `事项 - 负责人 - 时间节点`，未提及负责人/时间写「待确认」；**录音里没有明确待办时写「本次无」**。
- 其余章节无实质内容的写「本次无」，不得编造。
- 需要 Word/智能文档时基于该 md 转换，不要重打正文。

**单独的待办事项清单**（用户只要待办时）

- 读取转写稿后逐条列出 `事项 - 负责人 - 时间节点`；只提取录音中明确提到的待办，未提及负责人/时间写「待确认」；**没有明确待办时写「本次无」**。

**保存**

- 命名 `<原文件名>_会议纪要` / `<原文件名>_待办事项` + 扩展名，与转写稿同目录（重名追加 `-2`/`-3`，不覆盖）。
- Markdown 直接写文件；Word 用 `docx` 技能；智能文档用 `wps-docs` 技能。

## 输入

- 本地音频/视频文件（`--file`）或公网音频 URL（`--url`）。
- 缺省按扩展名推断格式，推断不出时用 `--format` 指定。CLI 支持 mp3/wav/m4a/aac/amr/ogg/spx；**其它格式（如 .flac/.wma）会自动转码成 m4a 后提交**，不需要你提示用户换格式。只有裸音频（.raw/.pcm，无头信息）会直接报错。超过大小/时长上限时 CLI 会中文报错，把原因转达用户即可。
- 视频自动抽取音轨；**多音轨**且未指定音轨时 CLI 会返回 `MultiAudioTrack` 错误（见「错误处置」），需**用 ask 工具询问用户要哪条**，再带 `--audio-track <index>` 重新调用。

## 结果语义（必读）

`status` 四态：`submitted` / `running`（非终态）、`succeeded` / `failed`（终态）。

- **`failed` 是合法业务终态**：`ok=true`、原因在 `data.error`；据此向用户说明失败原因，不要当成调用异常重试。
- **`succeeded` 且 `text=""` 是合法结果**（静音/无有效语音），不是失败；转写稿仍会落盘并标注「无有效语音内容」。

## 超时处理

- 本地超时（CLI 抛错）≠ 任务失败：错误 JSON 里已带 **`task_id` 字段**（结构化，不必从 error 文案里抠），直接用它调 `query` 继续取结果（`query` 默认会接着等到终态）；**务必向用户回显 `task_id`**。
- 超长录音用 `transcribe --no-wait`：立即拿到 task_id（stderr 会同步输出 `submitted` 事件），先告知用户任务已提交，后续轮次再 `query --task-id <id>`（自动等到终态，不需要自己循环重查）。
- 只想看一眼当前进度、不想阻塞时，用 `query --no-wait`。

## 错误处置

按 `result` 判读（同一 `status_code` 可能有不同原因，例如 `403` 既有会话不一致、也有智点不足）：

| `result`（HTTP） | 处置 |
| --- | --- |
| `InvalidArgument`（400） | 不重试：修正格式/参数/文件后重新提交 |
| `UserUnauthorized`（401） | 登录态失效，请用户重新登录后重试 |
| `CreditInsufficient`（403） | **智点不足**：`hint` 已给出预估消耗，例如「本次转写预计消耗 xx 智点，请确认余额充足后再试」—— **原文转达用户**；不要自行编造数字。此错误发生在创建任务之前，**未开始转写**，充值后可原样重试 |
| `PermissionDenied`（403） | **会话不一致**：`task_id` 只在**提交它的那个会话**内可查（服务端绑定 `X-Cc-Session-ID`）。在别的会话里查旧任务会得到 403，直接向用户说明「换个会话就无法再查这个任务」即可，不要去重试或改参数 |
| `MultiAudioTrack`（本地） | **多音轨视频**：错误信息与 stderr `audio_tracks` 事件里有音轨清单（序号/语言/声道）——告知用户这是多音轨视频，用 ask 工具展示清单并询问要转写哪一条，再带 `--audio-track <index>` 重新调用；不要自行选轨 |
| `NotFount`（404） | 任务不存在或已过期，需要结果就重新提交 |
| `RateLimiter`（429） | 退避后重试（`retryable=true`） |
| `InternalError` / `Unavailable`（5xx） | 可重试（`retryable=true`） |

无法归类时，直接把 `error`（或 `hint`）原文告知用户，不要臆断原因。

## 典型流程

```text
用户给出 meeting.wav，要求转成文字
→ transcribe --file meeting.wav
→ 报告产物路径 + summary 要点（人数/字数），无需重写全文
→ 会议类录音且用户未提及：用 ask 工具询问是否需要会议纪要 / 待办事项、以及保存格式（md/docx/otl）

用户给出会议录音，要求"出个会议纪要"
→ transcribe --file meeting.wav
→ 读取 transcript_md（长时分段读）→ 按议题重新组织会议内容 → 得 `<stem>_会议纪要.md`

用户问"这个 mp4 里说了什么"
→ transcribe --file talk.mp4（自动抽音轨）
→ 基于 summary.text_preview 概括回答；要完整稿就给 transcript_md 路径

多音轨视频
→ transcribe 返回 ok=false、result=MultiAudioTrack（错误信息含音轨清单）
→ 告知用户这是多音轨视频，用 ask 工具展示音轨（序号/语言/声道）并询问转写哪条
→ transcribe --file talk.mkv --audio-track <index>

多个文件（如 3 个音频）
→ 逐 file 跑 transcribe → 全部 succeeded 后统一报告产物路径

超长录音
→ transcribe --file long.wav --no-wait 记下 task_id → 先告知用户「已提交，正在转写」→ 后续 query --task-id <id>（默认等到终态）

音视频过长需分段（自行切分后逐段转写）
→ 用 ffmpeg 切分（ffmpeg 路径见 stderr 的 ffmpeg_path）→ 逐段 transcribe --file 分段文件 --name "<原音视频文件名>" --segment <n>
→ 产物为 <原文件名>_转写_分段1.md / _分段2.md …（不要用 part1_转写.md）
→ 用户要会议纪要/待办时：读完全部分段后只出一份 <原文件名>_会议纪要.md（不加分段编号）

余额不足
→ transcribe 返回 ok=false、result=CreditInsufficient、hint 形如「本次转写预计消耗 xx 智点，请确认余额充足后再试」
→ 把该 hint 原文转达用户（数字以 hint 为准，不要自己算），说明未开始转写、充值后可重试；不要重试
```
