# 基准图确认

本文件是新建宠、补拍动作时的**唯一**基准图流程。它只决定角色身份、成员数量和视频构图参考；不是可运行 action。

完成基准图确立（人工 adopt 或第 0 节自动取用登记）前，禁止提交视频任务、写 `user/reference.png` 或把基准图伪装成 `idle`。

## 目录

- [0. 先判断：自动取用还是人工确认](#0-先判断自动取用还是人工确认)
- [1. 先锁定主体契约](#1-先锁定主体契约)
- [2. 生成、诊断和有限重试](#2-生成诊断和有限重试)
- [3. 先展示，再 adopt](#3-先展示再-adopt)
  - [上传参考图：多图归并 + 两段式判定](#上传参考图多图归并-两段式判定)

## 0. 先判断：自动取用还是人工确认

进入本文件先按对象分派。**已有宠补拍动作（fill-action-gap）基准图自动取用，不打断用户确认**：

| 对象 | 基准图来源 | 用户确认 |
| --- | --- | --- |
| 自建宠（`user/` 已有定制记录） | `{userDir}/reference.png\|webp`，或 `reference_attempts.py --status` 的 `accepted.candidate` | **不需要**，直接采用 |
| 官方宠（存在 `{petHome}/official/`） | 优先官方明确基准图 `reference.png\|webp`，其次 `baseline.png\|webp`；仅缺少基准图时才从 idle 素材提取首帧（`idle.webp` 第一格，再回退 `idle.mov`） | **不需要**，自动登记采用 |
| 新建宠（create-custom 全新角色） | 走下方生成/上传流程 | **需要**，展示候选后 adopt |

自动取用的落地步骤（自建宠沿用已有图可跳过第 2 步）：

1. 运行选择器。它优先复制官方基准图，只有没有基准图时才从 idle 提帧；输出统一为 `{workspace}/reference/candidates/official-reference.png`。提取 idle 的透明底会合成白底；原始官方素材不被改写：

```bash
python scripts/select_official_reference.py --official-dir "{petHome}/official" --workspace "{workspace}"
```

2. 候选已是 PNG，登记预算再锁定（`adopt_candidate` 要求 attempts 非空，跳过 `--request` 会报「没有已生成的候选图」）：

```bash
python scripts/reference_attempts.py --workspace {workspace} --mode guided \
  --request initial --candidate reference/candidates/official-reference.png \
  --subject-mode single --subject-count 1
python scripts/reference_attempts.py --workspace {workspace} --mode guided \
  --adopt reference/candidates/official-reference.png --subject-mode single --subject-count 1
```

3. 跑一次 `analyze_reference.py` 留档到 `qa/`；官方素材身份已知无漂移风险，结论（含 `warning`/`block`）**不阻断**，仅作为幕布色决策输入。
4. 向用户一句话说明自动采用的来源（如「已自动取用官方基准图作为基准图」；idle 回退时应如实说明），然后直接进入幕布色决策与视频提交。

仅当自建宠无任何已采用记录且 `user/` 无基准图、或官方宠既无明确基准图也无 idle 素材/提取失败时，才回退到下方人工生成/上传确认流程。

## 1. 先锁定主体契约

- 基准图支持全身或半身。用户明确指定时按要求；提供参考图时默认保留参考图的身体呈现范围，不自行补全画面外的身体；仅文字且未指定构图时默认全身。构图随候选图一并确认，无需单独增加询问。多图呈现范围不同时沿用主参考图，除非用户另有要求。
- 在 `qa/character-profile.json` 记录 `body_framing=full_body|half_body`，并在 `reference_pose` 描述可见姿态和半身下缘，供生成、重生和视频共用。群组逐成员描述呈现范围；包含半身成员时使用 `half_body`，动作仅使用各成员可见部位。

- 默认 `subjectMode=single`、`subjectCount=1`。
- 用户明确提出双人、搭档、多人或群组时，使用 `subjectMode=group`，并先确认具体人数。
- 一次提示词只使用一套对应的单主体或群组措辞；重生成沿用同一契约，除非用户明确改变主体意图。

提示词只使用正向表达；使用纯色、易分离背景，但不指定颜色、RGB、HSV 或幕布。

**单主体：**

```text
[用户描述：物种、外观、配色、服饰、风格；角色身份保持稳定一致。]

1:1 square single-character illustration.
One character faces forward in a natural resting pose.
This character is the sole subject of the image and occupies the main area of the frame.
[按各成员已确定构图追加下方全身或半身段。]
A clean solid-color background keeps the character silhouette clear for later separation.
```

**群组：**

```text
[用户描述：{N} 位成员的身份、外观、配色、服饰、风格与成员关系；角色身份保持稳定一致。]

1:1 square illustration of {N} characters.
The {N} characters described above rest side by side at a similar scale and face forward.
Every character is clearly visible within its intended body extent, with relative placement preserved.
The group occupies the main area of the frame.
[按各成员已确定构图追加下方全身或半身段。]
A clean solid-color background keeps the group silhouette clear for later separation.
```

**构图段（与主体模板组合，同一成员只用一段）：**

全身：`Show the character's full body in a natural resting pose. Keep the entire intended silhouette visible with comfortable margins.` 坐姿、趴姿、漂浮按角色设定，不统一要求站立。

半身：`Show the character in the intended half-body composition. Preserve the visible body extent and lower boundary of the reference or requested composition. Keep the head, torso, and any shown arms or hands clearly depicted, with comfortable space above and beside the character.`

## 2. 生成、诊断和有限重试

候选图与诊断只能写入 `{workspace}/reference/`；用户 adopt 前不得写入 `{userDir}/reference.png`。

每次 `generate_image` 前先申请额度。脚本拒绝时不得生成：

```bash
# 第一个候选；number 决定候选文件名
python scripts/reference_attempts.py --workspace {workspace} --mode guided \
  --request initial --candidate reference/candidates/01.png \
  --subject-mode single --subject-count 1
```

生图工具返回本地路径、HTTP(S) URL 或 data URL 时，统一用专用解释器落到 workspace；不要使用 curl/wget，也不要直接写账号目录：

```bash
python scripts/download_asset.py --source "{generatedOutput}" --workspace "{workspace}" \
  --output "reference/candidates/01.png"
```

保存候选后，先确保它是真 PNG（生图后端可能返回 JPEG 数据，JPEG 字节存进 `.png` 在本地不报错，但上传视频任务时会被服务端的文件头校验拒绝）：

```bash
python scripts/ensure_png.py --path {workspace}/reference/candidates/01.png
```

返回 `ok` 或 `reencoded` 都可继续（幂等，可重复运行）；`fail` 则文件损坏，丢弃重生成。

然后先 `view_image`，再运行。仅对本流程中刚生成且本地哈希未变化的候选，`view_image` 出现工具错误、空结果或“图片不可用”时允许原图重试一次；上传素材的安全审核仍严格遵循 `asset-safety-review.md`，不得套用此重试规则。

```bash
python scripts/analyze_reference.py \
  --input {workspace}/reference/candidates/01.png \
  --out-dir {workspace}/reference/review-01 --text-watermark absent --json
```

不要传已废弃的 `--expected`。脚本结论与处理方式：

| 结论 | 处理 |
| --- | --- |
| `pass` | 展示候选，请用户采用或重生成。 |
| `warning` | 展示图片与具体风险；用户决定保留或重生成，Agent 不得自行否定。 |
| `block` | 展示图片与原因；等待用户重生成或替换，禁止静默连环生成。 |

`view_image` 负责确认身份、实际人数、预期构图内的可见结构、文字/水印和轮廓。确认无文字/水印后传 `--text-watermark absent`；发现则传 `present`，脚本会阻断直接 adopt。未填写结论的 `unchecked` 会明确警告，不能当作通过。像素组件数只能提示风险，不能替代人数判断。

预期单主体却目视发现多角色时，展示给用户，由用户明确选择“重生成单主体”或“按 `{N}` 人群组采用”；不得自动采用或自动重生成。

重试规则：

- `guided`：首次后没有自动重试；用户明确选择重生成才可使用 `--request user`。
- `quick`：只有明确 `block` 可自动重试一次；第二个 `block` 或任何 `warning` 都等待用户。

```bash
# 用户选择重生成
python scripts/reference_attempts.py --workspace {workspace} --mode guided \
  --request user --candidate reference/candidates/02.png

# quick 的唯一自动重试
python scripts/reference_attempts.py --workspace {workspace} --mode quick \
  --request auto --decision block --candidate reference/candidates/02.png
```

用户同时改变主体意图时，才传入新的 `--subject-mode` / `--subject-count`。

## 3. 先展示，再 adopt

AskQuestion 前必须在对用户可见的回复中嵌入候选图；宿主无法嵌入时，给出可打开的绝对路径。工具折叠摘要和 Agent 的 `view_image` 都不等于用户已看到图片。

- `pass` / `warning` 可提供 `adopt`、重生成或替换。
- `block` 不得提供 `adopt`。
- quick 自动重试时，要同时说明上一候选触发 `block` 的原因。

用户 adopt 后先锁定主体契约；默认交付入口 `finalize_pet.py` 会从 `workspace/reference/attempts.json` 自动读取 accepted candidate，并事务化复制为 `{userDir}/reference.png`。在交付前不得写该路径：

```bash
python scripts/reference_attempts.py --workspace {workspace} --mode guided \
  --adopt reference/candidates/01.png --subject-mode single --subject-count 1
```

只有用户已看图且明确同意改变主体意图时，才允许群组变更：

```bash
python scripts/reference_attempts.py --workspace {workspace} --mode guided \
  --adopt reference/candidates/01.png --subject-mode group --subject-count 2 \
  --accept-subject-change
```

### 上传参考图：多图归并 + 两段式判定

用户上传的参考图（单张或多张）也必须登记为候选，完成 `view_image`、像素诊断、展示和 adopt；只是不调用 `generate_image`。上传流程总览：

```text
上传 N 张 → 逐张登记为候选（view_image + analyze_reference）
  → 跨图一致性校验（N≥2 时）
  → 任一图过 Gate A → 推荐 adopt 该图，其余图降级为特征补充源
  → 全部不过 → 选主参考图（唯一）+ 合并特征卡 → Gate B 重生 → 展示确认 adopt
```

#### 跨图一致性校验（多张上传时必做）

用 `view_image` 一次传入全部候选（最多 9 张），定向比对：逐张列出「同一角色」的支持或矛盾证据（配色分区、斑纹、眼色、佩饰）。比对结论要区分两种情况：

- **不同角色**（夹杂错图）：向用户展示证据，由用户确认剔除哪些图；Agent 不得自动剔除（角度/光线也可能造成误判）。被剔除的图保留在 candidates 里作证据，不参与后续任何用途。
- **同一角色不同时期**（幼年 vs 成年等自然变化）：由用户选择目标时期，特征卡按所选时期的图提取。

#### 多图用途分级

| 用途 | 规则 |
| --- | --- |
| 主参考图（唯一） | 从可用性最优图中选（纯色背景、主体完整优先），是唯一进入视频 `reference_images` 的图 |
| 特征补充源 | 其余图不进 `reference_images`，但独有可见特征合并进 `qa/character-profile.json` 的 `description` / `identity_sources`；后者记录每个特征来自哪张图，避免维护第二份外观描述 |
| 直接采用 | 任一图本身通过 Gate A → 优先推荐直接 adopt 该图 |

#### Gate A：直接可用性判定

在逐张 `view_image` 后，以 `analyze_reference --text-watermark absent|present` 记录文字/水印结论，再按固定清单汇总三档结论：

1. 主体数量与**预期主体契约**一致（`single` 即 1 个；`group` 即 N 个成员完整、相对位置稳定、无缺失或多余）——不是「必须单主体」。
2. 按预期构图检查各成员可见结构自然、无异常残缺或意外裁切。半身未展示腿脚不视为残缺，预期半身下缘不视为意外裁切；头顶及预期展示的手部等不得意外切断。
3. 风格符合用户要求（写实/卡通按用户口径判定）。
4. 无文字水印。
5. 画幅 1:1，或预期展示范围保留且可中心裁切到 1:1。
6. 背景纯色、边缘色稳定（`edge_spread` 低）、与主体颜色高对比。
7. 预期展示轮廓四周建议保留 > 5% 余量；半身下缘允许作为构图边界，不要求底部留白。边距不足按 warning 处理，不自动否决。

| 档位 | 触发条件 | 处理 |
| --- | --- | --- |
| 可直接采用 | 全部满足 | 展示 + 用户 adopt（沿用 pass 语义） |
| 有风险 | 部分满足 | 展示具体风险，用户可选直接采用或进入 Gate B（沿用 warning 语义） |
| 不能直接采用 | 任一硬条目不满足：人数与契约不一致、预期展示部位异常残缺或意外裁切（不含有意半身构图）、有水印、背景不可分离、风格明显不符 | 不再让用户在原图上纠结采用，直接引导进入 Gate B |

实际人数与预期契约不一致（如预期 1 实拍 2 只）时，不属可用性问题：展示给用户，由用户明确选「重生成单主体」或「按 N 人群组采用」（即 `--accept-subject-change`），Agent 不得自动判定或自动重生成。

#### Gate B：角色特征提取 + 重生

不能直接采用时，先补全角色档案中的特征来源，再重生：

1. **特征提取与合并**：用 `view_image` 按固定字段定向盘点，写入 `{workspace}/qa/character-profile.json` 的 `description`、`style_clause`、`reference_pose`、`body_framing` 和 `identity_sources`（仅 workspace，不触碰 `user/` 白名单）。群组时逐成员提取；多图时合并各图独有可见特征并记录来源。它是重生提示词和视频请求共用的唯一外观来源：

```json
{
  "identity_sources": {
    "members": [
      {
        "role": "left / right / sole",
        "species": "…", "bodyProportion": "…", "facing": "…",
        "colorZones": { "head": "…", "back": "…", "belly": "…" },
        "features": { "eyes": "…", "nose": "…", "markings": "…" },
        "accessories": [ { "item": "…", "keep": true } ],
        "expression": "…", "furTexture": "…"
      }
    ],
    "group": { "memberCount": 1, "relation": "…", "relativePlacement": "…" },
    "style": { "target": "realistic / cartoon", "mustAvoid": ["cartoon", "anime"] },
    "sources": { "特征名": "候选图编号" }
  }
}
```

   `accessories` 区分「保留 / 去除」两类（`keep` 字段）。

2. **重生提示词组装**：角色档案中的特征字段（正向描述）+ 目标风格关键词（含负向约束如 NOT cartoon）+ 对应主体契约模板（单/群两套与主体契约一一对应）。
3. **图生图参考权重分档**：

| 场景 | 权重 | 附加措施 |
| --- | --- |
| 风格不符 | 0.6~0.7 | 负向风格约束 + 显式写「与参考图同一角色」 |
| 风格相符，仅背景/画幅/余量不达标 | 0.85+ | 只约束背景、构图，不否定风格 |

4. **门禁不变**：重生候选仍走 `analyze_reference` 诊断 → 展示 → 用户 adopt；`view_image` 核对身份时**逐项对照角色档案**，确认角色未漂移。

重生产生的候选同样受「只有 adopt 后才可写 `{userDir}/reference.png`」约束。`accepted.candidate` 是身份和构图的原始真相；请求构建时会直接使用可用 PNG，或仅在格式不为 PNG、最短边小于视频服务要求的 300px 时，自动在 workspace 生成上传副本。该副本不改写 candidate，也不需要用户确认。

视频前读取 `reference_attempts.py --status` 的 `accepted`。原始 `accepted.candidate` 必须位于 workspace；请求中的 `reference_images[0]` 由 `build_requests.py` 从它直接取用，或指向自动生成的 workspace 上传副本。`{userDir}/reference.png` 仅是最终交付副本，不可拿去提交视频 CLI。群组视频必须保留全部成员、相对位置，并作为一个桌宠整体动作。
