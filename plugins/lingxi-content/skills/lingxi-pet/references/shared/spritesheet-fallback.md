# 精灵图回退路径

默认创建使用每个 atomic 一条 stacked `.mov`。只有 `encode_action_webm.py --ensure-only` 在自动安装后仍失败，或用户明确要求兼容旧图集时，才使用本文件；不要因为绿幕、透明校验或 `which ffmpeg` 为空就静默降级。

```bash
python scripts/make_spritesheet.py -o "{workspace}/_build/happy" \
  --prefix happy --names happy --fps 24 --frame-size 480 \
  "{workspace}/gif/happy.gif"
```

- 每个 atomic 使用唯一前缀，避免多个批次覆盖 `sprite.webp`。
- `frame-size=480` 时横条约 34 帧即超过 WebP 16383 像素上限；此时主交付为 `{prefix}.png`。
- `{prefix}_partN.webp` 仅是工作区调试产物，绝不写入 `user/` 或 `actions.*.spritesheet`。
- `build_pet_json.py` 必须引用 manifest 的真实 `sprite`；`user/` 中缺图或仍指向不存在的 `.webp` 即为失败。

编码期多行折行仍是未实施设计，不属于当前技能执行路径。
