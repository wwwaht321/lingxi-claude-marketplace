# 场景：角色配置（character-config）

**何时进入：**

- [create-custom.md](create-custom.md) 的 actions 门禁通过后（HARD，除非用户跳过组合与人设）
- [import-assets.md](import-assets.md) 导入后 `{userDir}/soul.json` 仍不存在时（HARD，除非用户明确跳过人设）
- 用户单独要求「补人设 / 改 soul / 补 baseModes bubble」

## 步骤

生成默认组合前，以 `{workspace}/qa/character-profile.json` 为单一数据源，按角色设定和已验收的实际动作表现，为 `actions.atomic` 中的**全部六态动作**（`idle` / `working` / `happy` / `fail` / `running_left` / `running_right`）填写简短拟人中文 `name`（如四足动物用「乖乖发呆 / 埋头赶稿 / 开心蹦跶 / 委屈垂耳 / 向左小窜 / 向右小窜」，球体/幽灵用「轻轻飘着 / 聚光思考 / 飘起来乐 / 泄气下沉 / 向左飘呀 / 向右飘呀」，人形用「发会儿呆 / 埋头干活 / 开心比耶 / 扶额叹气 / 向左溜达 / 向右溜达」）；名称须贴合素材，保留用户指定名称。

- `idle` 仅写入 `actions.atomic.idle.name` 并纳入命名门禁，**不**在 `sequences` / `categories.sequence.states` 中新增 `idle_play`；交互面板保持 5 项默认组合（`working_play` / `happy_play` / `fail_play` / `run_left_play` / `run_right_play`）。
- 传入 `--character-profile "{workspace}/qa/character-profile.json"` 时，`enrich_pet_patch.py` 会将缺失或仍为裸状态词的六态 `name` 自动派生为角色拟人回退名，并同步用于 5 项默认组合（不追加「一下」或「中」）；已有非裸定制组合名称保持不变。

```text
enrich_pet_patch.py --character-profile <profile>   ← 六态拟人回退 + 5 项默认组合主路径（禁止跳过；同时显式关闭自动离家）
  → actions.atomic.{idle,working,happy,fail,running_left,running_right}.name 拟人补齐
  → working_play / fail_play / happy_play / run_left_play / run_right_play + behaviors
  → baseModes（仅自定义 sequence + directional wander；三态不挂）/ clipLoopRange / homeAction
enrich_pet_patch.py --check --strict-action-names --character-profile <profile>  （HARD：组合完备 + 六态拟人命名门禁）
write_soul_patch.py --from-pet --character-profile <profile>（再按角色润色；禁止手写精简 soul）
  → user/soul.json
write_soul_patch.py --check
fill_base_mode_bubbles.py    （无 baseModes 时可跳过，属正常；默认不加信箱未读提示）
→ 用户明确要求时才启用离家信箱
→ [apply-hot-reload.md](apply-hot-reload.md)
```

```bash
python scripts/enrich_pet_patch.py --pet-id <id> --character-profile "{workspace}/qa/character-profile.json"
python scripts/enrich_pet_patch.py --pet-id <id> --check --strict-action-names --character-profile "{workspace}/qa/character-profile.json"
python scripts/write_soul_patch.py --pet-id <id> --from-pet --character-profile "{workspace}/qa/character-profile.json"
python scripts/write_soul_patch.py --pet-id <id> --check
python scripts/fill_base_mode_bubbles.py --pet-id <id>
# 仅用户明确要求时：
# python scripts/enrich_pet_patch.py --pet-id <id> --with-mailbox-presentation
# python scripts/fill_base_mode_bubbles.py --pet-id <id> --with-mailbox-unread
python scripts/apply_user_changes.py --pet-id <id>
```

**HARD：**
- **六态动作命名硬门禁**（`enrich_pet_patch.py --check --strict-action-names` / `finalize_pet.py`）：六态 `actions.atomic[].name` 与 5 项默认组合 `sequences[*_play].name` **禁止**命中裸状态词（待机 / 工作 / 开心 / 失败 / 向左跑 / 向右跑 / 向左走 / 向右走 / 英文 ID）、**禁止**包含「一下」或以「中」结尾、**禁止**包含角色档案禁词及冲突器官词（如无尾角色禁止「摇尾/尾巴」）。
- 禁止只写精简 soul 冒充人设完成（见 soul `--check`）
- **禁止**用 `generate_sequences.py` 代替 `enrich_pet_patch.py`（前者仅 P2 追加；未 enrich 时脚本会拒绝）
- 默认组合齐 = 有 `working_play`/`fail_play`/`happy_play`（及有左右跑时的 `run_left_play`/`run_right_play`）+ `behaviors`，**不**等于有 `baseModes`，也**不**新增 `idle_play`

完整字段规则、P1/P2/P3 玩法追加 → [../shared/character-design.md](../shared/character-design.md)  
契约 → [../shared/schema.md](../shared/schema.md)  
信箱两层（未读气泡 + 离家 `mailboxPresentation`）→ [../shared/mailbox-presentation.md](../shared/mailbox-presentation.md)

## 子模式（创建宠 enrich 之后）


| 子模式  | 触发                | 行为                                |
| ---- | ----------------- | --------------------------------- |
| P1   | 用户描述玩法            | 生成 1 条 sequence                   |
| P2   | 「随机 N 个」          | **enrich 之后** `generate_sequences.py --count N`（不可代替 enrich） |
| P3   | 「根据 actions 全量生成」 | 批量扫描                              |
| 跳过组合 | 「不要组合」            | 跳过 sequences / 依赖其的 baseModes     |
| 跳过人设 | 「不要人设」            | 跳过 soul.json                      |


编排硬约束 → [../shared/sequences.md](../shared/sequences.md)

`--from-pet` 默认只补模板缺项，保留已有角色设定、称呼和气泡内容；显式传入的 JSON 增量和 `--user-name` 才覆盖对应字段。`--replace` 仅在确实要求整体替换时使用。人设生成和写入在同一宠物事务内完成，避免模板基于旧内容覆盖并发更新。
