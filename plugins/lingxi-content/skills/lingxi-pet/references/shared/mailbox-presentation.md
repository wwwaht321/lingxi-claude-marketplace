# 信箱相关配置（lingxi-pet）

桌宠侧「信箱」有两层能力；本技能**只负责配置与文案**，不实现运行时队列 / notify。


| 层             | 用户感知                   | 技能是否支持                        | 落盘位置                                                   |
| ------------- | ---------------------- | ----------------------------- | ------------------------------------------------------ |
| **A. 闲时未读提示** | 闲时气泡提一句「信箱还有未读」        | ✅ 已支持                         | `baseModes.actions[].bubble.texts` 含 `{mailboxUnread}` |
| **B. 离家信箱表现** | 久无交互后猫离开，主窗显示信箱图；可双击召唤 | ⚠️ 按需填写 `mailboxPresentation` | `pet.patch.json` → `mailboxPresentation`               |


产品契约见桌宠 PRD（`docs/prd/2026-07-03-mailbox-presentation.md`）§9.1（v2.1 信箱图内置兜底）。

---

## 目录

- [A. 闲时未读提示（已有脚本）](#a-闲时未读提示已有脚本)
- [B. mailboxPresentation（离家表现）](#b-mailboxpresentation离家表现)
  - [何时写](#何时写)
  - [推荐填写示例](#推荐填写示例)
  - [硬约束（与引擎 v2.1 对齐）](#硬约束与引擎-v21-对齐)
  - [显式 enrich 策略](#显式-enrich-策略)
- [与用户话术对照](#与用户话术对照)

## A. 闲时未读提示（已有脚本）

- 脚本：`fill_base_mode_bubbles.py` / `base_mode_bubble.ensure_mailbox_unread_tip`
- 规则：**整池恰好一条**含 `{mailboxUnread}` 的文案；已有则跳过；排除 sleep / hold
- Agent 润色时**必须保留** `{userName}` / `{mailboxUnread}`
- 细则：[character-design.md](character-design.md)「baseModes.bubble」

仅用户明确要求闲时未读提醒时，才运行 `fill_base_mode_bubbles.py --with-mailbox-unread`。

---

## B. mailboxPresentation（离家表现）

### 何时写


| 情况                                  | 建议                                       |
| ----------------------------------- | ---------------------------------------- |
| 普通自定义宠（无离场/回归序列素材）                  | 写 `idleAwayEnabled: false`，显式关闭自动离家 |
| 用户只要改「多久离家 / 多久自动回来」                | 用 `enrich_pet_patch.py --with-mailbox-presentation` 显式启用，再按需覆盖时长 |
| 已有 `away_`* / `return_*` 等 sequence | 再挂 `awaySequence` / `readLetterSequence` |
| 用户提供了自定义信箱图并已放入 `user/`             | 才写 `mailboxImage`                        |


### 推荐填写示例

**仅时长（最常见，无需 mailbox.png）：**

```json
"mailboxPresentation": {
  "idleAwayEnabled": true,
  "disappearAfterSec": 1800,
  "disappearAwaySec": 300
}
```

**有离场 / 读信序列时（对齐三花语义，id 必须已存在）：**

```json
"mailboxPresentation": {
  "idleAwayEnabled": true,
  "disappearAfterSec": 1800,
  "disappearAwaySec": 300,
  "awaySequence": "away_disappear_play",
  "readLetterSequence": "return_appear_play"
}
```

**可选布局（无需换图文件）：**

```json
"mailboxPresentation": {
  "idleAwayEnabled": true,
  "disappearAfterSec": 1800,
  "disappearAwaySec": 300,
  "mailboxImageScale": 1,
  "mailboxImageFit": "contain",
  "mailboxImageOffsetY": 0
}
```

**仅当用户自带信箱图时覆盖（相对宠物素材根目录）：**

```json
"mailboxPresentation": {
  "idleAwayEnabled": true,
  "mailboxImage": "mailbox.png"
}
```

并把 `mailbox.png` 写入 `user/`（白名单已允许 `.png`），热生效后合并进 runtime。

### 硬约束（与引擎 v2.1 对齐）

- **默认不要写 `mailboxImage`** — 未配置时桌宠使用程序内置信箱图；各宠不必自带 `mailbox.png`
- **新建宠必须显式写 `idleAwayEnabled: false`** — 宿主在字段缺失时会使用自动离家的默认值
- **禁止编造** `awaySequence` / `readLetterSequence` id；无对应 sequence 就省略字段
- **对照三花**：只对齐字段语义；无 walk / disappear 素材时**不要**硬抄三花的 away 序列名
- 布局字段（`mailboxImageScale` / Width / Height / Fit / Offset*）可写，与是否配置 `mailboxImage` 无关

### 显式 enrich 策略

默认运行 `enrich_pet_patch.py` 会在该字段缺失时写入 `idleAwayEnabled: false`。仅当用户明确要求闲置离家/信箱表现时，才附加 `--with-mailbox-presentation`；它启用离家，并只补其余缺失键：

| 自动写入 | 条件 |
|----------|------|
| `idleAwayEnabled: true` | 显式传入 `--with-mailbox-presentation`；覆盖默认的 `false` |
| `disappearAfterSec: 1800` | 尚未配置该键 |
| `disappearAwaySec: 300` | 尚未配置该键 |
| `awaySequence` | 尚未配置，且已有候选 sequence（如 `away_disappear_play`） |
| `readLetterSequence` | 尚未配置，且已有候选 sequence（如 `return_appear_play`） |
| `mailboxImage` | **永不自动写**（程序内置兜底；仅用户自带图时由 Agent 另写） |

已有自定义时长和序列不覆盖。无离场/读信序列时仍会写时长，Away 图走内置兜底；未传该参数时保留已有的明确开关选择。

---

## 与用户话术对照


| 用户说          | 技能动作                                |
| ------------ | ----------------------------------- |
| 「信箱里提醒我还有未读」 | 层 A：`fill_base_mode_bubbles`（已有）    |
| 「多久不理我就离家」   | 层 B：先用 `--with-mailbox-presentation` 启用，再写 `disappearAfterSec` |
| 「离家后多久自己回来」  | 层 B：先用 `--with-mailbox-presentation` 启用，再写 `disappearAwaySec` |
| 「离家动画用某某组合」  | 层 B：先启用，确认 sequence 存在后写 `awaySequence` |
| 「回归读信用某某组合」  | 层 B：先启用，再写 `readLetterSequence` |
| 「信箱换成我这张图」   | 层 B：先用 `--with-mailbox-presentation` 启用，再落盘 png + 写 `mailboxImage` |
| 「信箱图标」但未给图   | **不要**写 `mailboxImage`；说明将用程序内置兜底   |
