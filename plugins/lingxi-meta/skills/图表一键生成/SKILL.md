---
name: 图表一键生成
description: 一句话生成专业的架构图、流程图、时序图、思维导图等各类图表。
version: 1.0.0
---

# 图表一键生成

把技术或概念信息绘制成专业、深色主题的 SVG 图表。输出为**单个自包含的 `.svg` 文件**（样式与字体内嵌），随后自动转出 @2x PNG。

## 支持的图表类型

| 类型 | 适用场景 | 关键特征 |
|------|----------|---------|
| 架构图 | 系统组件与关系 | 分组盒子、连线箭头、区域边界 |
| 流程图 | 决策逻辑、处理步骤 | 菱形判断、圆角步骤框、方向流 |
| 时序图 | 参与者按时间交互 | 垂直生命线、水平消息、激活条 |
| 结构图 | 类图、ER 图、组织架构 | 分栏盒子、带类型的关系线 |
| 思维导图 | 头脑风暴、主题展开 | 中心节点、放射分支、有机布局 |
| 时间线 | 时间顺序事件 | 水平/垂直轴、事件标记、时段跨度 |
| 状态机 | 状态流转、生命周期 | 圆角状态、带标签转移、起止标记 |
| 数据流 | 数据转换管线 | 处理气泡、数据存储、外部实体 |
| 说明图 | 概念解释、对比 | 自由布局、图标、标注、视觉隐喻 |

## 设计系统

### 语义配色

| 类别 | 填充(rgba) | 描边 | 用途 |
|------|-----------|------|------|
| 主色 | `rgba(8, 51, 68, 0.4)` | `#22d3ee` 青 | 前端、面向用户、输入 |
| 次色 | `rgba(6, 78, 59, 0.4)` | `#34d399` 翠绿 | 后端、服务、处理 |
| 第三色 | `rgba(76, 29, 149, 0.4)` | `#a78bfa` 紫 | 数据库、存储、持久化 |
| 强调色 | `rgba(120, 53, 15, 0.3)` | `#fbbf24` 琥珀 | 云、基础设施、区域 |
| 告警色 | `rgba(136, 19, 55, 0.4)` | `#fb7185` 玫红 | 安全、错误、警告 |
| 连接色 | `rgba(251, 146, 60, 0.3)` | `#fb923c` 橙 | 总线、队列、中间件 |
| 中性色 | `rgba(30, 41, 59, 0.5)` | `#94a3b8` 石板 | 外部、通用、未知 |
| 高亮色 | `rgba(59, 130, 246, 0.3)` | `#60a5fa` 蓝 | 活跃状态、焦点、当前步骤 |

流程图与时序图按**角色**（参与者/判断/过程）配色，而非按技术分类。

### 字体

使用内嵌 `@import` 引入等宽字体，中文标签时追加中文字体（CJK 字符更宽，需加大盒子宽度）：

```svg
<style>
  @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600;700&amp;display=swap');
  text { font-family: 'JetBrains Mono', 'SF Mono', 'Cascadia Code', monospace; }
</style>
```

字号按角色：标题 16px/700；组件名 11-12px/600；副标签 9px/400 色 `#94a3b8`；注释 8px；箭头上小标签 7-8px。

### 背景与网格

背景 `#0f172a`（slate-900）加细网格：

```svg
<defs>
  <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
    <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#1e293b" stroke-width="0.5"/>
  </pattern>
</defs>
<rect width="100%" height="100%" fill="#0f172a"/>
<rect width="100%" height="100%" fill="url(#grid)"/>
```

### 箭头标记

标准箭头（实心）、按色箭头、开放箭头（异步/返回消息用）三种，按需创建：

```svg
<marker id="arrow" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
  <polygon points="0 0, 10 3.5, 0 7" fill="#64748b"/>
</marker>
<!-- 开放箭头 -->
<marker id="arrow-open" markerWidth="10" markerHeight="7" refX="9" refY="3.5" orient="auto">
  <polyline points="0 0, 10 3.5, 0 7" fill="none" stroke="#64748b" stroke-width="1.5"/>
</marker>
```

## SVG 结构与分层（关键）

按此顺序绘制以获得正确的 z 轴（SVG 从后往前渲染）：

1. 背景填充 + 网格
2. 区域/分组边界（虚线外框）
3. 连线箭头
4. **不透明遮罩矩形**（与组件盒子同位置，`fill="#0f172a"`）
5. 组件盒子（半透明填充 + 描边）
6. 文字标签
7. 图例（右下角或底部，在所有边界之外）
8. 标题块（左上角）

**不透明遮罩技巧必不可少**——否则半透明的组件填充会透出底下的箭头：

```svg
<rect x="100" y="100" width="160" height="60" rx="6" fill="#0f172a"/>
<rect x="100" y="100" width="160" height="60" rx="6" fill="rgba(8,51,68,0.4)" stroke="#22d3ee" stroke-width="1.5"/>
<text x="180" y="125" fill="white" font-size="11" font-weight="600" text-anchor="middle">API Gateway</text>
<text x="180" y="141" fill="#94a3b8" font-size="9" text-anchor="middle">Kong / Nginx</text>
```

## 间距规则（防止重叠，严格遵守）

- 组件盒子高度：常规 50-70px，复杂 80-120px
- 组件最小间距：垂直 40px，水平 30px
- 箭头标签距盒边至少 10px
- 区域边界内边距 20px
- 图例至少低于最低元素 20px
- 标题块距左上 20px，位于图表内容区之外
- viewBox 四周留 30px 内边距，保证容纳全部内容

## 组件模板

**标准盒子（服务/过程）：**
```svg
<rect x="X" y="Y" width="160" height="60" rx="6" fill="#0f172a"/>
<rect x="X" y="Y" width="160" height="60" rx="6" fill="FILL" stroke="STROKE" stroke-width="1.5"/>
<text x="CX" y="Y+24" fill="white" font-size="11" font-weight="600" text-anchor="middle">名称</text>
<text x="CX" y="Y+40" fill="#94a3b8" font-size="9" text-anchor="middle">描述</text>
```

**决策菱形（流程图）：**
```svg
<g transform="translate(CX, CY)">
  <polygon points="0,-35 50,0 0,35 -50,0" fill="#0f172a"/>
  <polygon points="0,-35 50,0 0,35 -50,0" fill="rgba(120,53,15,0.3)" stroke="#fbbf24" stroke-width="1.5"/>
  <text y="4" fill="white" font-size="10" font-weight="600" text-anchor="middle">条件?</text>
</g>
```

**数据库圆柱：**
```svg
<g transform="translate(X, Y)">
  <rect x="0" y="10" width="120" height="50" rx="2" fill="#0f172a"/>
  <ellipse cx="60" cy="10" rx="60" ry="12" fill="#0f172a"/>
  <ellipse cx="60" cy="60" rx="60" ry="12" fill="#0f172a"/>
  <rect x="0" y="10" width="120" height="50" fill="rgba(76,29,149,0.4)"/>
  <ellipse cx="60" cy="10" rx="60" ry="12" fill="rgba(76,29,149,0.4)" stroke="#a78bfa" stroke-width="1.5"/>
  <ellipse cx="60" cy="60" rx="60" ry="12" fill="rgba(76,29,149,0.4)" stroke="#a78bfa" stroke-width="1.5"/>
  <line x1="0" y1="10" x2="0" y2="60" stroke="#a78bfa" stroke-width="1.5"/>
  <line x1="120" y1="10" x2="120" y2="60" stroke="#a78bfa" stroke-width="1.5"/>
  <text x="60" y="40" fill="white" font-size="11" font-weight="600" text-anchor="middle">PostgreSQL</text>
</g>
```

**区域边界：**
```svg
<rect x="X" y="Y" width="W" height="H" rx="12" fill="none" stroke="#fbbf24" stroke-width="1" stroke-dasharray="8,4"/>
<text x="X+12" y="Y+16" fill="#fbbf24" font-size="9" font-weight="600">AWS us-east-1</text>
```

**安全组：**
```svg
<rect x="X" y="Y" width="W" height="H" rx="8" fill="none" stroke="#fb7185" stroke-width="1" stroke-dasharray="4,4"/>
<text x="X+10" y="Y+14" fill="#fb7185" font-size="8" font-weight="500">VPC / Security Group</text>
```

## 类型布局要点

### 架构图
主方向二选一：**左→右**（数据管线、请求流，客户端在左存储在右）或**上→下**（分层架构，客户端在上基础设施在下）。按角色分组（客户端/网关/服务/数据/基础设施），每层一列（或一行），层内堆叠间距≥40px；共享基础设施（如 AWS 区域、K8s 集群）用区域边界框起；层间用连接条/总线。列间距 200-220px，行间距 120-140px。跨组件的连线用 L 形两段式路径；消息总线用连接色（橙）横条。多云/多区域嵌套边界，用不同虚线区分层级：外层 `12,4`、中层 `8,4`、内层 `4,4`。

### 流程图
主流程**自上而下**，从判断点分出的分支向左/右。形状词汇：大圆角矩形=开始/结束（rx 25）、矩形=过程（rx 6）、菱形=判断、平行四边形=输入/输出、圆柱=数据存储。主路径（happy path）走中央；"是"继续向下、"否"右分支；分支用 L 形折回主路径；回环走图最外侧。步距 60-80px，判断菱形 70×100px，分支横向偏移 200px。判断标签（是/否/True/False）标在出口箭头上、距菱形 10px。配色：开始/结束=高亮蓝，过程=主色/次色，判断=琥珀，错误路径=玫红虚线箭头，happy path 箭头略亮。

### 时序图
参与者盒子横排在顶部（间距 150-200px），每条从盒子向下画**垂直虚线生命线**；消息按时间顺序自上而下画成水平箭头。消息垂直间距 40-50px；激活条宽 10px 居中于生命线、从入消息延伸到出消息。同步消息=实心箭头，异步=开放箭头，返回=虚线反向箭头，自消息=环形箭头。复杂（8+ 消息）用圆圈数字编号。条件/循环用带标签标签页的虚线框（alt/loop）。每个参与者分配独立颜色，用于盒子描边、激活条和出向箭头。

### 结构图（类图 / ER / 组织架构）
类图用三栏盒子：类名 / 属性 / 方法，抽象类斜体、接口加 `«interface»`。关系线：实线+空心三角=继承、虚线+空心三角=实现、实线+实心菱形=组合、实线+空心菱形=聚合、虚线+开放箭头=依赖、实线+开放箭头=关联。ER 图用两栏盒子，主键标 `PK` 加粗、外键标 `FK`，关系用乌鸦脚标记。组织架构自上而下树形，根在顶部中央，同级均匀分布（垂直间距 100-120px），用颜色区分部门/层级；深树（5+ 层）改用横向布局。

### 思维导图
从中心概念自由放射布局，分支用三次贝塞尔曲线（`<path>`），分支颜色取自调色板并向外递变，中心节点字号最大、向外递减。

### 时间线
水平或垂直轴线，事件用圆/菱形标记在轴上，描述文字交替分置两侧避免重叠，用颜色区分事件类型。

### 状态机
圆角矩形状态，复合状态用双边框，初始态实心圆、终态靶心圆，自转移用曲线箭头，转移标签格式 `事件 [守卫] / 动作`。

## 输出规则

1. 输出**单个 `.svg` 文件**，除 Google Fonts 外无外部依赖
2. `viewBox` 容纳全部内容并留 30px 内边距；**不设固定 `width`/`height`**，让 SVG 自适应缩放
3. 根元素包含 `xmlns="http://www.w3.org/2000/svg"`
4. 所有 `<style>`、`<defs>`、标记、图案置于 SVG 顶部
5. 居中标签用 `text-anchor="middle"`，确保文字不溢出盒子
6. **中文支持**：含中文时字体用 `'JetBrains Mono', 'Noto Sans SC', 'PingFang SC', sans-serif` 并加大盒子宽度（CJK 更宽）
7. **保存位置**：输入为文件时存到 `{输入文件目录}/diagram/`；否则存 `{项目目录}/diagram/{话题slug}/`，目录不存在则创建

## 转 @2x PNG

脚本 `scripts/main.ts`（本技能目录下）。运行环境：优先 `bun`，否则 `npx -y bun`，都没有则提示安装 bun。

```bash
${BUN_X} {技能目录}/scripts/main.ts <svg路径> [选项]
```

选项：
- `-s, --scale <n>` 缩放倍数（默认 2）
- `-o, --output <路径>` 自定义输出路径（默认 `<输入>@2x.png`）
- `--json` JSON 输出

## 工作流程

1. 从用户请求识别图表类型
2. 依据上方"类型布局要点"规划布局：列出全部组件、确定分组与流向、计算坐标
3. 按"SVG 结构与分层"顺序编写 SVG
4. 校验间距规则——无重叠、图例在边界外、viewBox 足够
5. 保存 SVG 文件
6. 运行脚本生成 @2x PNG
7. 将两个文件一并交付用户
