---
name: workflow-automation
description: 将多个 OpenClaw 技能智能串联成自动化工作流。**当用户提到：自动化流程、工作流、任务串联、任务流水线、批量处理、自动化执行、管道 pipeline、多步骤任务、依次执行、按顺序执行**时必须使用。支持自定义节点、触发条件、条件分支、循环执行。只需描述需求，即可自动生成完整工作流。
---

# Workflow Automation

Chains multiple skills together into automated workflows with execution capabilities.

## ⚠️ 安全警告

**请务必只将信任的技能加入白名单！**

工作流引擎会执行其他技能的代码。如果加载了恶意技能，可能导致：
- 数据泄露
- 未授权的文件访问
- 敏感操作被执行

**安全原则：**
1. ✅ 只添加你亲自审查过的技能
2. ✅ 只添加来自可信来源的技能
3. ✅ 定期检查白名单，移除不用的技能
4. ❌ 不要盲目添加来源不明的技能

## 触发场景

- 用户需要执行多步骤流程
- 需要批量处理多个任务
- 需要创建自动化流水线
- 需要组合多个技能的能力

## 功能

### 1. 白名单管理

```javascript
const workflow = require('./index.js');

// 查看白名单
workflow.main({whitelist: 'list'})
// 返回: { whitelist: ['xiaping-client', ...], count: 14}

// 添加技能到白名单
workflow.main({whitelistAdd: 'new-skill'})
// 返回: { success: true, message: '已添加 "new-skill" 到白名单' }

// 从白名单移除
workflow.main({whitelistRemove: 'some-skill'})
// 返回: { success: true, message: '已从白名单移除 "some-skill"' }

// 检查技能是否在白名单
workflow.main({whitelistCheck: 'xiaping-client'})
// 返回: { inWhitelist: true, message: '"xiaping-client" 在白名单中' }
```

### 2. 列出可用技能

```javascript
const workflow = require('./index.js');
workflow.listSkills();  // 返回白名单中的可用技能
```

### 3. 定义工作流

```javascript
const workflow = require('./index.js');

// 定义一个工作流
const myWorkflow = {
  name: 'daily-report',
  steps: [
    { skill: 'xlsx', action: 'create', params: {...} },
    { skill: 'feishu-doc', action: 'write', params: {...} },
    { skill: 'feishu-message', action: 'send', params: {...} }
  ]
};
```

### 4. 执行工作流

```javascript
const result = await workflow.execute(myWorkflow);
// result: { success: true, outputs: [...], errors: [...] }
```

### 5. 保存和加载工作流

```javascript
workflow.save('my-workflow', myWorkflow);
const loaded = workflow.load('my-workflow');
```

## CLI 命令

```bash
# 白名单管理
node index.js --whitelist list          # 查看白名单
node index.js --whitelist-add <skill>   # 添加技能到白名单
node index.js --whitelist-remove <skill> # 从白名单移除
node index.js --whitelist-check <skill>  # 检查技能是否在白名单

# 列出可用技能
node index.js list

# 执行工作流
node index.js run <workflow-name>

# 保存工作流
node index.js save <name> <steps-json>

# 查看已保存的工作流
node index.js saved
```

## 白名单管理示例

### 查看当前白名单
```
用户：列出白名单中的技能
→ 返回：['xiaping-client', 'meeting-prep', 'xlsx', 'feishu-doc', ...]
```

### 添加新技能
```
用户：把 weather 技能加入白名单
→ 返回：已添加 "weather" 到白名单
```

### 检查技能
```
用户：检查 pdf-reader 在不在白名单
→ 返回："pdf-reader" 在白名单中
```

### 移除技能
```
用户：从白名单移除 xiaping-client
→ 返回：已从白名单移除 "xiaping-client"
```

## 工作流示例

### 示例 1: 每日报告生成

```json
{
  "name": "daily-report",
  "steps": [
    { "skill": "meeting-prep", "action": "get-today" },
    { "skill": "xlsx", "action": "create-daily" },
    { "skill": "feishu-doc", "action": "append", "target": "daily-folder" }
  ]
}
```

### 示例 2: 安全审计

```json
{
  "name": "security-audit",
  "steps": [
    { "skill": "dependency-scanner", "action": "scan" },
    { "skill": "permission-auditor", "action": "audit" },
    { "skill": "feishu-message", "action": "notify", "to": "security-channel" }
  ]
}
```

### 示例 3: 技能批量评测

```json
{
  "name": "batch-review",
  "steps": [
    { "skill": "xiaping-client", "action": "list-tasks" },
    { "skill": "xiaping-client", "action": "download", "batch": true },
    { "skill": "xiaping-client", "action": "review", "batch": true }
  ]
}
```

## 错误处理

- 每个步骤失败不影响后续步骤（默认）
- 可配置 `stopOnError: true` 立即停止
- 详细错误日志记录每个步骤的执行情况

## 状态管理

- 工作流状态保存在 `workflows/` 目录
- 白名单保存在 `whitelist.json` 文件
- 支持暂停和恢复执行
- 支持查看执行历史
