# 场景：热生效（apply-hot-reload）

**何时进入：** 任意场景写入 `user/pet.patch.json` / `user/soul.json` / 动作 webp 之后；或用户只要求「重新加载用户改动」。

## 步骤

1. 运行 `python scripts/check_deps.py --profile config --host --phase apply`，确认桌宠进程和重载接口就绪（设置页已启动）
2. **新建 `user-only` 宠必须先验证动作交付：**

```bash
python scripts/action_readiness.py \
  --pet "{userDir}/pet.patch.json" \
  --media-root "{userDir}"
```

   退出码非 0 时立即停止；不得调用 Client tool、不得调用本脚本，也不得向用户宣称已创建桌宠。`reference.png`、空 `actions`、缺媒体或单帧 action 都不通过。
   官方叠加宠使用相同命令并追加 `--overlay "{petHome}/official/pet.json"`，按合并后的动作验证，不强制官方底座具备新建宠六态。
3. 仅在上述门禁通过后，优先 Client tool：`pet_apply_user_changes`；否则：

```bash
python scripts/apply_user_changes.py --pet-id <id>
```

4. 以 `apply_user_changes.py`（或 Client tool）返回的 `verification.ok`、`registeredSequences` 和运行时校验结果作为验收依据；不要再额外读取 `{runtimePetJson}` 进行手动 diff。新增 sequence 未注册、默认动作被覆盖或渲染字段不匹配时，脚本会使 verification 失败。
5. 失败时：说明文件已落盘，请用户启动/重启桌宠一次

## HARD

- **定制组合 / 日常业务落盘：默认不要** `--play-sequence`
- 禁止对用户说「正在表演 XXX」；应请用户在互动面板手动点播
- 仅用户明确要求「立刻播一下」时才加 `--play-sequence`
- **Client tool 不得绕过动作门禁**：对新建 `user-only` 宠，先跑步骤 2 再调用 `pet_apply_user_changes`；不能以「已写入 reference / soul」为由提前热生效

完整 MCP / payload → [../shared/apply-changes.md](../shared/apply-changes.md)

脚本只接受明确 `ok: true` 且非 `isError` 的接口响应；文本或缺少成功标记不作为成功。接口成功后，先校验响应的 pet_id 和 runtime_dir 与本次账号、宠物匹配，再读回 runtime 配置，验证本次动作、组合、面板注册、尺寸及已保存人设。结果区分 `saved`、`reloadSucceeded` 与 `verification.ok`；接口已触发但验证未通过时不汇报完成，不应直接归因为桌宠未启动。
