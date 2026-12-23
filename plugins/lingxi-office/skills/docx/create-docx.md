# 创建 DOCX 文档

**流程**：确定形式要求 → 写 JS → `docx.sh create`；已有 JS 用 `file edit` 定点改后再 `create`。

**必读**：[helpers-api.md](references/helpers-api.md)；需要自主设计时再读 [design.md](references/design.md)。

`docx-helper` 仅在远程 `create` 可用。JS 中的 `require` 使用服务端固定的 `docx/scripts/docx-helper` 路径；本地 Skill 的名称为 `docx`。接口不明时查本 Skill 的 API 或使用已支持的低层 XML 方法，不在本地磁盘搜索服务端源码。

本指南提供新建 DOCX 的技术方法。做同款任务先按 [做同款指南](reference-docx.md) 完成模板分析和制作方式选择，确需重建时再使用本指南；模板副本的填充与扩展使用 [编辑指南](edit-docx.md)。

---

## 1. 设计

创建前，结合任务用途、文种、发文主体、受文对象及其行文关系，确定适用的文体规范；将用户指定的格式标准和需沿用的范本要求一并纳入。适用党政机关公文格式时，先读 [公文规范](references/government-doc.md)，据此确定形式、适用要素及交付检查要求。

自主设计的气质、色板、字体、封面、页面设置及文体速查见 [设计规则](references/design.md)。用户明确要求优先，其次是本次要求沿用的模板属性，最后才是无模板时的默认设计建议。

做同款重建时，使用 [参照重建初始化](references/reference-config.md)，把本次应继承的页面及文字样式值显式传入；必要分节、表格合并和固定组件也按来源处理。未约束的部分才采用默认值。helper 默认 Letter、正文 11 磅，不会自动采用来源的纸型或字号。

仅参考章节组织的任务保留已确认的章节约束，再设计其余部分。左右字段、固定区域或跨页内容组按需查 [稳定排版做法](references/layout-patterns.md)，无需为普通正文加载全部示例。


---

## 2. 写 JS

**短文**：一次 `file(action=write, ...)` 写完整脚本。  
**长文（正文 >2000 字，含论文）**：`write` 骨架 + 按章 `append` 完整函数，最后再 `append` `h.build()`。

- 中文写原始字符，勿 `\uXXXX`；避免 emoji / 生僻符号
- 中文正文用中文标点：引号用「」或“”，不要用 ASCII `"` / `'`；英文专名、代码、西文文献条目除外
- `file` 的 `content` 不能为空串（否则 0 字节文件）
- 按区块拆函数（`coverSection` / `chapter1`…），便于定点修复
- 同一文件追加时：`h` / `refs` / `hf` / `COLORS` 只定义一次；每次 append 必须语法闭合（禁止跨次续写字符串或 `return [`）

### 骨架示例

以下为自主设计文档的示例。按参照重建时使用 [参照配置示例](references/reference-config.md)；封面、目录及分节按本次需要设置。

```javascript
const path = require('path');
const h = require(path.join(process.env.SKILL_PATH, 'docx', 'scripts', 'docx-helper'))({
  fonts: { heading: 'Microsoft YaHei', body: 'Microsoft YaHei' },
  colors: { primary: '2B579A', accent: '4A90D9', text: '333333', light: 'F2F6FC' },
  page: { width: 11906, height: 16838, margins: { top: 1440, bottom: 1440, left: 1440, right: 1440 } },
});

const C = h.colors;
const hf = h.headerFooter('文档标题');

function coverSection() { return [/* 封面用 h.p，不要 h.h1 */]; }
function tocSection() { return [h.h1('目  录', { align: 'center' }), h.spacer(200), h.toc()]; }
function chapter1() { return [h.h1('第一章 …'), h.h2('1.1 …'), h.p('…')]; }

// 封面 / 目录 / 正文分节；页码：封面无、目录大罗马、正文阿拉伯从 1
h.build({
  sections: [
    { role: 'cover', children: coverSection() },
    { role: 'front', ...hf, children: tocSection() },
    { role: 'body', ...hf, children: [...chapter1()] },
  ],
});
```

补丁（水印、图表、`coverColor` 等）放在 `h.build` 第二参数，详见 helpers-api。论文公式/三线表等也见 helpers-api。

### 长文 append

```javascript
// write：骨架（可暂无 h.build）
const refs = h.refTracker();
function coverSection() { return [...]; }

// append：每次一个完整函数
function chapter1Part1() {
  return [h.h1('第一章 绪论'), h.p('正文[@wang2024]。')];
}

// 最后 append
h.build({
  sections: [
    { role: 'cover', children: coverSection() },
    { role: 'body', ...hf, children: [...chapter1Part1(), h.h1('参考文献'), ...refs.autoBibliography()] },
  ],
});
```

### 图片与资源

`generate_image` 落到工作区根的 `images/`。**JS 也写在工作区根**（不要放到 `js/`、`script/`），路径用 `images/文件名`：

```javascript
h.img('images/chart.png', { width: 480 });
h.coverBg('images/cover.jpg');
```

禁止：`../`、本机绝对路径、函数返回值、动态拼接写进 JS（`..` 会被拒）。HTTP/data/blob 须先下成本地。  
JS 已在子目录时：把图拷到「脚本同级/images/」，或 `--ref "images/xxx.png=本地绝对路径"`（等号左边不要带 `..`）。  
解析失败时给 `create` 加 `--ref "远端=本地"` 或 `--asset-manifest`。路径作带引号的 CLI 参数传入，勿嵌进 `python -c` / here-doc。

---

## 3. 执行

```bash
bash "$SKILL_PATH_BASH/docx/scripts/docx.sh" create "/path/to/script.js" -o "/path/to/output.docx"
```

**必须前台执行**：不要对 `create` 设 `run_in_background=true`。

成功时会打印 `STATS`（字数/引用，零值省略）和 `DELIVER:`，表示生成已成功。字数采用 `STATS` 的统计口径，避免为重复计数反复生成。

生成后核对本次要求的内容与交付物；使用特殊布局时集中核对相关 [关键参数](references/helpers-api.md#关键参数的落实) 是否落实。生成目录或索引时，核对条目及实际显示的页码；只有空域、待用户更新，不算可用目录。按工具能力完成域更新或提供页码正确的静态目录；非必要目录无需主动添加。

做同款继续完成 [模板对照和页面验收](reference-docx.md#5-对照成品并完成页面验收)；需要查看页面时读取 [渲染指南](render-docx.md)。生成后再处理 XML 时，遵循 [重建与低层修改的衔接](edit-docx.md#重建与低层修改的衔接)，保持同一版本。复用已有结果，不为同一检查重复生成；未验项据实说明。

---

## 4. 修改已有 JS

排错与内容调整**优先局部修改**；**禁止**不加思考的整文件重写，也禁止 `sed`、Python/`open()` 旁路写文件。

1. `file(action=read, ...)` 读报错行或目标附近原文  
2. `file(action=edit, ...)` 用精确 `find` / `replace` 改  
3. 再跑 `docx.sh create`

要点：

- `find` 必须是文件里的精确原文（含缩进）；先 read 再抄  
- 默认只替换首次匹配；`find` 带够上下文（函数名、相邻行），勿轻易 `all: true`  
- 删除：`replace` 为空串；插入：`find` 锚住附近原文，`replace` 写成「原文 + 新增」  
- 未匹配则重读后改 `find`  
- 确需大范围调整时，先想清楚改动边界，再考虑 `write` 重写

```text
file(
  action=edit,
  path=/path/to/script.js,
  edits=[{
    find: "    h.p('原来的段落'),",
    replace: "    h.p('修改后的段落'),"
  }]
)
```

---

## 5. 硬约束

### 新建脚本约束

使用本指南新建文档时，通过 `docx.sh create` 执行；模板副本编辑按编辑指南使用 `edit` / `unpack` / `pack`。

新建脚本禁止下列做法：

- TypeScript 语法（`as any`、类型标注、`interface` 等）
- `require('docx')` / `new Table()` / `new Paragraph()` 等 — 一律 `h.xxx()`；例外从 `h.raw` 解构
- 用 `h.p()` + `indent` 冒充列表 — 用 `h.bullet()` / `h.numbered()`
- section 之间再加 `h.pageBreak()`（报告封面/目录/正文必须分节，用 `role`，不要分页符凑合）
- 用 `h.p({ bold, size })` 冒充各级标题（导航窗格会空；必须 `h.h1`–`h.h4`）
- 默认给封面加 `coverColor` / `h.coverBg`
- 中文句子里用英文直引号 `"..."` / `'...'`
- 写入 JS 的同一轮里跑 bash；先写完再 `create`
- 先 `creative` 再包装成 JS
- 顶层悬空 `h.p()` / `h.img()` / `h.table()` — 必须在函数返回的 children 或 `h.build` 内
- 再封装一层「自动缩进段落函数」— `h.p()` 已吃全局 `indent` / `spacing.body`

### 注意

- `h.numbered()` 默认全文一条编号链；要从 1 重计时传不同 `{ ref: 'xxx' }`
- 同级标题同一 API


---

## 6. Troubleshooting

| 问题 | 处理 |
|------|------|
| JS 为 0 字节 | `content` 空了；删掉重写。禁止用 Python `open()` 写 JS |
| `UNCLOSED_STRING` / `UNCLOSED_BRACKET` | read 报错上下文 → `file edit` 定点改 → 再 `create` |
| `RESOURCE_ERROR` / 缺图缺文献 | JS 放到工作区根并对准 `images/`；或拷图到脚本旁；或 `--ref`（remote 不要 `..`） |
| 无参考文献 | 正文有 `[@key]` 时文末 `refs.autoBibliography()`；检查 `references.json` |
