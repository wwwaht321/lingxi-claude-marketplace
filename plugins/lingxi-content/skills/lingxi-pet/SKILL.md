---
name: lingxi-pet
description: >-
  灵犀桌宠官方定制技能，支持通过文字或参考图创建桌宠、生成与组合动作、导入素材，以及调整人设与互动表现。
---

# 灵犀桌宠定制

创建自己的桌宠，或为已有桌宠添加动作、调整人设与互动表现。你可以描述想要的角色，也可以提供参考图片或已有动作素材。

执行本技能前，先读取[执行指南](references/shared/execution-guide.md)，完成场景选择和环境预检；后续只读取当前场景需要的文档。

## 场景路由

| 用户意图 | 使用流程 |
| --- | --- |
| 新建桌宠、创建自己的宠物 | [创建桌宠](references/scenarios/create-custom.md) |
| 给已有桌宠组合动作 | [组合动作](references/scenarios/compose-sequence.md) |
| 为已有桌宠补充新动作 | [补充动作素材](references/scenarios/fill-action-gap.md) |
| 导入动画、帧序列、合图或 ZIP 素材 | [导入素材](references/scenarios/import-assets.md) |
| 调整性格、说话方式或互动表现 | [角色配置](references/scenarios/character-config.md) |
| 应用已保存的修改 | [重新加载](references/scenarios/apply-hot-reload.md) |

## 新建宠默认主线

确认角色需求 → 展示并确认参考图 → 制作基础动作 → 检查素材 → 配置人设与互动 → 应用并确认生效。

默认包含待机、工作、开心、失败、向左跑和向右跑六种基础动作。参考图片用于确定外观，不能替代动作素材。创建过程及可选分支见[创建桌宠流程](references/scenarios/create-custom.md)。

使用前需登录灵犀并启动桌宠；生成新角色或新动作还需要当前环境提供相应的图片、视频能力。每次先只读检查并优先复用已有技能环境，仅在缺少组件时准备环境；新开会话不重复安装或主动申请环境写入权限。

## 全局约束

- 只修改当前账号允许的自定义内容，保留官方资源；写入范围见[目录约定](references/shared/paths.md)。
- 按对应场景完成素材审核与质量检查，不跳过执行流程中的必要验证。
- 新建桌宠须具备完整基础动作；修改已有桌宠时结合已有素材验证，不要求重复生成。
- 应用修改并复核结果后才汇报完成；新增互动动作须确认已在面板中注册。

## 参考文档

| 说明 | 内容 |
| --- | --- |
| [执行指南](references/shared/execution-guide.md) | 环境准备、平台差异、执行约定和技术文档索引 |
| [参考图确认](references/shared/reference-image.md) | 新角色外观确认及已有角色参考图取用 |
| [素材制作](references/shared/material-pipeline.md) | 动作素材的生成、处理和质量检查 |
| [交付验收](references/shared/qa-rubric.md) | 完成前需要确认的结果 |
