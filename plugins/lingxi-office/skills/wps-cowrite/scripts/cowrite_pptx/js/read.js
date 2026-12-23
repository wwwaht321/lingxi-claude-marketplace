/* ---------- 快照 ---------- */
function box(sh) { return { l: round(sh.Left), t: round(sh.Top), w: round(sh.Width), h: round(sh.Height) }; }
function textOf(sh) {
  if (!hasText(sh)) return '';
  return String(sh.TextFrame.TextRange.Text || '').replace(/\r/g, '\n');
}
function fontOf(tr) {
  try {
    const f = tr.Font;
    return { font: f.Name || f.NameAscii || '', eaFont: f.NameFarEast || '', size: f.Size, bold: f.Bold === -1, color: rgb2hex(f.Color.RGB) };
  } catch (e) { return null; }
}
function placeholderType(sh) {
  try { return sh.Type === msoPlaceholder ? sh.PlaceholderFormat.Type : null; } catch (e) { return null; }
}
const FILL_TYPE_NAME = { 1: 'solid', 2: 'patterned', 3: 'gradient', 4: 'textured', 5: 'background', 6: 'picture' };
function readFill(f) {
  try {
    const vis = on(f.Visible);
    if (!vis) return { visible: false };
    const t = f.Type;
    const out = { visible: true, type: FILL_TYPE_NAME[t] || t };
    if (t === 1 || t === 3) {
      try { const c = rgb2hex(f.ForeColor.RGB); if (c) out.color = c; } catch (e) { /* 无前景色 */ }
    }
    try { const tr = f.Transparency; if (isNum(tr) && tr > 0) out.transparency = round(tr); } catch (e) { /* 无透明度 */ }
    return out;
  } catch (e) { return null; }
}
function readLine(ln) {
  try {
    const vis = on(ln.Visible);
    if (!vis) return { visible: false };
    const out = { visible: true };
    try { const c = rgb2hex(ln.ForeColor.RGB); if (c) out.color = c; } catch (e) { /* 无边框色 */ }
    try { const w = ln.Weight; if (isNum(w)) out.weight = round(w); } catch (e) { /* 无边框宽 */ }
    return out;
  } catch (e) { return null; }
}
/* 形状信息：每个属性只读一次（AirScript 里每次属性读取都是一次远程调用）。
   首字样式与外观代价高，只在 opts.style 时读（shape.info）。 */
function info(sh, opts) {
  opts = opts || {};
  const max = opts.maxText === undefined ? 300 : opts.maxText;
  const type = sh.Type;
  const o = { id: sh.Id, name: sh.Name, kind: 'shape', box: box(sh) };
  try { const r = round(sh.Rotation || 0); if (r) o.rot = r; } catch (e) { /* 不支持旋转 */ }
  if (type === msoPlaceholder) { try { o.placeholder = sh.PlaceholderFormat.Type; } catch (e) { /* 非占位符 */ } }
  if (isTable(sh)) {
    o.kind = 'table';
    const t = sh.Table, rows = t.Rows.Count, cols = t.Columns.Count;
    o.table = { rows: rows, cols: cols };
    if (opts.text !== false) o.cells = cellTexts(t, rows, cols, max);
  } else if (KIND[type]) {
    o.kind = KIND[type];
    if (type === msoGroup) {
      o.items = [];
      const g = sh.GroupItems, n = g.Count;
      for (let i = 1; i <= n; i++) o.items.push(info(g.Item(i), opts));
    }
  } else if (hasText(sh)) {
    const tr = sh.TextFrame.TextRange;
    const t = String(tr.Text || '').replace(/\r/g, '\n');
    if (t.trim()) o.kind = 'text';
    if (opts.text !== false) o.text = max > 0 && t.length > max ? t.slice(0, max) + '…' : t;
    if (opts.style && t) o.style = fontOf(tr.Characters(1, 1));
  }
  if (opts.style && type !== msoGroup && o.kind !== 'table' && o.kind !== 'chart') {
    const rf = readFill(sh.Fill);
    if (rf) o.fill = rf;
    const rl = readLine(sh.Line);
    if (rl) o.line = rl;
  }
  return o;
}
function layoutName(s) { try { return s.CustomLayout.Name; } catch (e) { return null; } }
function titleOf(s) {
  try {
    const shapes = s.Shapes;
    for (let i = 1; i <= shapes.Count; i++) {
      const sh = shapes.Item(i);
      const ph = placeholderType(sh);
      if ((ph === ppPlaceholderTitle || ph === ppPlaceholderCenterTitle) && hasText(sh)) return textOf(sh);
    }
  } catch (e) { /* 无标题 */ }
  return null;
}
function notesShape(s) {
  const shapes = slide(s).NotesPage.Shapes;
  for (let i = 1; i <= shapes.Count; i++) {
    const sh = shapes.Item(i);
    if (placeholderType(sh) === ppPlaceholderBody && hasText(sh)) return sh;
  }
  return null;
}
function outline(opts) {
  opts = opts || {};
  const out = { size: { w: round(SLIDE_W()), h: round(SLIDE_H()) }, count: pres.Slides.Count, slides: [] };
  slides(opts.slides).forEach((s) => {
    const o = { index: s.SlideIndex, id: s.SlideID, layout: layoutName(s), title: null };
    try { const n = s.TimeLine.MainSequence.Count; if (n) o.anim = n; } catch (e) { /* 无动画 */ }
    if (opts.shapes !== false) {
      o.shapes = shapeList(s, false).map((sh) => info(sh, opts));
      // 标题直接取已读到的占位符文字，不再遍历一遍；不读文字时才单独找
      const t = o.shapes.find((x) => (x.placeholder === ppPlaceholderTitle || x.placeholder === ppPlaceholderCenterTitle) && x.text !== undefined);
      o.title = t ? t.text : (opts.text === false ? titleOf(s) : null);
    } else o.title = titleOf(s);
    if (opts.notes) o.notes = notes(s);
    out.slides.push(o);
  });
  return out;
}

/* ---------- 备注 ---------- */
function notes(s) {
  const sh = notesShape(s);
  return sh ? textOf(sh) : '';
}
function setNotes(s, text) {
  s = slide(s);
  const sh = notesShape(s);
  if (!sh) fail('第 ' + s.SlideIndex + ' 页没有备注占位符');
  sh.TextFrame.TextRange.Text = norm(text);
  return { index: s.SlideIndex, id: s.SlideID };
}

/* ---------- 内容提取 ---------- */
function extract(o) {
  o = o || {};
  const withNotes = o.notes !== false, withTables = o.tables !== false;
  const data = slides(o.slides).map((s) => {
    const texts = [], tables = [];
    const walk = (sh) => {
      if (sh.Type === msoGroup) { const g = sh.GroupItems; for (let i = 1; i <= g.Count; i++) walk(g.Item(i)); return; }
      if (isTable(sh)) { if (withTables) tables.push(tableData(sh, 0)); return; }
      const t = textOf(sh).trim();
      if (t) texts.push(t);
    };
    shapeList(s, false).forEach(walk);
    const item = { index: s.SlideIndex, id: s.SlideID, title: titleOf(s), texts: texts };
    if (withTables) item.tables = tables;
    if (withNotes) item.notes = notes(s);
    return item;
  });
  if (o.format !== 'md') return data;
  return data.map((d) => {
    const lines = ['## 第 ' + d.index + ' 页' + (d.title ? '：' + d.title.replace(/\n/g, ' ') : '')];
    d.texts.forEach((t) => { if (t !== d.title) lines.push(t); });
    const cell = (v) => String(v).replace(/\n/g, ' ').replace(/\|/g, '\\|');
    (d.tables || []).forEach((t) => {
      const rowsMd = ['| ' + t[0].map(cell).join(' | ') + ' |', '|' + t[0].map(() => ' --- |').join('')];
      t.slice(1).forEach((r) => rowsMd.push('| ' + r.map(cell).join(' | ') + ' |'));
      lines.push(rowsMd.join('\n'));
    });
    if (d.notes) lines.push('> 备注：' + d.notes.replace(/\n/g, '\n> '));
    return lines.join('\n\n');
  }).join('\n\n');
}

function find(o) {
  o = o || {};
  const out = [];
  slides(o.slide === undefined ? 'all' : o.slide).forEach((s) => shapeList(s, true).forEach((sh) => {
    if (o.kind !== undefined && kindOf(sh) !== o.kind) return;
    if (o.placeholder !== undefined) {
      const pt = placeholderType(sh);
      if (typeof o.placeholder === 'string') {
        const set = PLACEHOLDERS[o.placeholder];
        if (!set) fail('placeholder 语义名须为 title 或 body：' + o.placeholder);
        if (set.indexOf(pt) < 0) return;
      } else if (pt !== o.placeholder) return;
    }
    if (o.name !== undefined && sh.Name !== o.name) return;
    if (o.text !== undefined && textOf(sh).indexOf(o.text) < 0) return;
    out.push(sh);
  }));
  return out;
}

/* ---------- Python 接口用到的读取片段 ---------- */
function tagged(s, name) { s.Tags.Add(ANCHOR, String(name)); return s; }
function shapesInfo(s, deep, opts) { return shapeList(s, deep).map((sh) => info(sh, opts)); }
function findInfo(q, opts) {
  return find(q).map((sh) => {
    const o = info(sh, opts);
    const s = slideOfShape(sh);
    if (s) o.slide = { index: s.SlideIndex, id: s.SlideID };
    return o;
  });
}
function findOne(q) { const r = find(q); return r.length ? r[0] : null; }
function slidesInfo() { return slides('all').map(sref); }
function pagesOf(sel) { return slides(sel).map((s) => s.SlideIndex); }

const THEME_COLOR_NAMES = [
  'dark1', 'light1', 'dark2', 'light2',
  'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6',
  'hyperlink', 'followedHyperlink',
];
function deckFonts() {
  const seen = {}, out = [];
  const fs = pres.Fonts;
  for (let i = 1; i <= fs.Count; i++) {
    const n = String(fs.Item(i).Name || '');
    if (n && !seen[n]) { seen[n] = true; out.push(n); }
  }
  return out;
}
function deckTheme() {
  const out = {};
  try { out.templateName = String(pres.TemplateName || ''); } catch (e) { /* 无模板名 */ }
  try {
    const ds = pres.Designs, list = [];
    for (let i = 1; i <= ds.Count; i++) list.push(String(ds.Item(i).Name || ''));
    out.designs = list;
  } catch (e) { /* 无设计集合 */ }
  try {
    const m = pres.SlideMaster;
    out.masterName = String(m.Name || '');
    const bg = readFill(m.Background.Fill);
    if (bg) out.masterBackground = bg;
    try {
      const th = m.Theme;
      out.themeFonts = {
        major: String(th.ThemeFontScheme.MajorFont.Item(1).Name || ''),
        minor: String(th.ThemeFontScheme.MinorFont.Item(1).Name || ''),
      };
    } catch (e) { /* 无主题字体 */ }
    try {
      const hf = m.HeadersFooters;
      out.headersFooters = {
        footerVisible: on(hf.Footer.Visible),
        footerText: String(hf.Footer.Text || ''),
        slideNumberVisible: on(hf.SlideNumber.Visible),
      };
    } catch (e) { /* 无母版页眉页脚 */ }
  } catch (e) { /* 无母版 */ }
  try {
    const src = pres.Slides.Count > 0 ? pres.Slides.Item(1).ThemeColorScheme : pres.SlideMaster.Theme.ThemeColorScheme;
    const colors = {};
    for (let i = 1; i <= THEME_COLOR_NAMES.length; i++) {
      const hex = rgb2hex(src.Colors(i).RGB);
      if (hex) colors[THEME_COLOR_NAMES[i - 1]] = hex;
    }
    if (Object.keys(colors).length) out.themeColors = colors;
  } catch (e) { /* 无主题色 */ }
  return out;
}
