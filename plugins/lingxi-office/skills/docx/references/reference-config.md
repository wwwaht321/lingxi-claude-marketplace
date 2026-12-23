# 参照重建的初始化与核对

仅在按参照重建时使用，技术接口见 [helper API](helpers-api.md)，执行与资源路径见 [创建指南](../create-docx.md)。把本次确认需继承的值集中存为常量，或复用已有制作计划中的数据；无需新增参数文件或逐段登记。未约束项才用默认值。以下为一个已知来源配置的示例，数值和字体均应换成本次来源，不能固定套用。

```javascript
const path = require('path');
const ref = {
  page: { width: 11906, height: 16838, margins: { top: 1247, bottom: 1020, left: 1304, right: 1304 } },
  fonts: { heading: '黑体', body: '宋体' },
  sizesPt: { h1: 20, body: 13 },
  bodySpacing: { before: 0, after: 0, line: 440, lineRule: 'exact' },
  firstLine: 520,
};
const h = require(path.join(process.env.SKILL_PATH, 'docx', 'scripts', 'docx-helper'))({
  page: ref.page,
  fonts: ref.fonts,
  sizes: Object.fromEntries(Object.entries(ref.sizesPt).map(([role, pt]) => [role, Math.round(pt * 2)])),
  indent: ref.firstLine,
});
h.build({ sections: [{ children: [
  h.h1('事项说明'),
  h.p('本段展示参照正文样式的应用。', { spacing: ref.bodySpacing }),
] }] });
```

每种需要继承的正文、标题或局部样式各设置一次，复用到对应区域；不同样式或分节分别映射，不把一个正文值覆盖全篇。示例的固定行距 440 DXA 为 22 磅；多倍行距保留相应规则与单位，不能按固定行距换算。

生成后集中对照同一组已确认的值：

| 来源中要继承的属性 | 写入位置 | 成品核对 |
|---|---|---|
| 纸型、方向、边距 | `page` 与必要的节属性 | 各相关 `w:sectPr` 的 `w:pgSz`、`w:pgMar` |
| 正文和标题字号 | `sizes.body` / `sizes.h1` 等；局部 `size` | 有效 `w:sz`，单位半磅；例如 13 磅对应 26，而非 13 |
| 中西文字体 | `fonts`；局部 `font` | 有效 `w:rFonts` 的对应文字范围，必要时查主题字体 |
| 行距、缩进、段间距 | 对应段落 `spacing`、`indent` | 有效 `w:spacing`、`w:ind`，同时比较规则与数值 |
| 本次特殊组件 | 受支持 API 或低层 XML | 边框、合并、行跨页、分节和页脚引用等相应节点 |

已有结构检查直接复用；普通样式各看代表区域及已知局部覆盖，不逐段反复检查。有效值可能来自直接格式、字符或段落样式、`basedOn`、`docDefaults` 或主题；没找到直接属性不等于未设置，不能解析的项记为未验。关键值不符时先修配置或覆盖，再看实际页面；不得用“字段存在、文字可读”认定保真。此核对合并到已有成品检查，不要求额外一轮生成或导出。
