/* ---------- 表格（D14：新表无边框，Borders 先 Visible；D16：只能 Columns.Add(before)） ---------- */
function tableData(sh, max) {
  const t = shape(sh).Table;
  return cellTexts(t, t.Rows.Count, t.Columns.Count, max);
}
function cellTexts(t, rows, cols, max) {
  const out = [];
  for (let r = 1; r <= rows; r++) {
    const row = [];
    for (let c = 1; c <= cols; c++) {
      let v = String(t.Cell(r, c).Shape.TextFrame.TextRange.Text || '').replace(/\r/g, '\n');
      if (max > 0 && v.length > max) v = v.slice(0, max) + '…';
      row.push(v);
    }
    out.push(row);
  }
  return out;
}
/* 只建表、写文字；外观沿用文档的默认表格样式，不额外加边框、表头色 */
function addTable(s, rows, b) {
  s = slide(s);
  checkBox(b, 'addTable');
  if (!Array.isArray(rows) || !rows.length || !Array.isArray(rows[0])) fail('addTable 的 rows 须为二维数组');
  const nr = rows.length, nc = Math.max.apply(null, rows.map((r) => r.length));
  const sh = s.Shapes.AddTable(nr, nc, b.l, b.t, b.w, b.h);
  const t = sh.Table;
  for (let r = 1; r <= nr; r++) {
    for (let c = 1; c <= nc; c++) {
      t.Cell(r, c).Shape.TextFrame.TextRange.Text = norm(rows[r - 1][c - 1] === undefined ? '' : rows[r - 1][c - 1]);
    }
  }
  touch(sh);
  return sh;
}
/* 行、列选择：null 全部；'odd' / 'even'；{segs: [[起, 止]]}，止为 null 到最后 */
function pickLines(spec, n, what) {
  const all = [];
  for (let i = 1; i <= n; i++) all.push(i);
  if (spec === null || spec === undefined) return all;
  if (spec === 'odd') return all.filter((i) => i % 2 === 1);
  if (spec === 'even') return all.filter((i) => i % 2 === 0);
  const seen = {};
  spec.segs.forEach((sg) => {
    const to = sg[1] === null || sg[1] === undefined ? n : sg[1];
    if (sg[0] > n || to > n) fail(what + ' ' + sg[0] + (to !== sg[0] ? '-' + to : '') + ' 越界：表格共 ' + n + ' ' + what);
    for (let i = sg[0]; i <= to; i++) seen[i] = true;
  });
  return all.filter((i) => seen[i]);
}
const BORDER_SIDES = { top: ppBorderTop, left: ppBorderLeft, bottom: ppBorderBottom, right: ppBorderRight };
/* 一片单元格的样式：底色、边框、垂直对齐、文字样式。底色 'transparent' 用来去掉文档表格样式的表头色、隔行色 */
function styleCells(sh, sel, o) {
  sh = shape(sh);
  const t = sh.Table;
  const rs = pickLines(sel.rows, t.Rows.Count, '行'), cs = pickLines(sel.cols, t.Columns.Count, '列');
  const bd = o.border;
  rs.forEach((r) => cs.forEach((c) => {
    const cell = t.Cell(r, c), csh = cell.Shape;
    if (o.fill !== undefined) {
      const f = csh.Fill;
      f.Visible = msoTrue;
      f.Solid();
      /* 实测 Fill.Visible=false 去不掉样式底色，设成完全透明的纯色才行 */
      if (o.fill === 'transparent') { f.ForeColor.RGB = 0xFFFFFF; f.Transparency = 1; } else { f.ForeColor.RGB = hex2rgb(o.fill); f.Transparency = 0; }
    }
    if (bd !== undefined) {
      (bd === 'none' ? ['top', 'left', 'bottom', 'right'] : bd.sides).forEach((k) => {
        const x = cell.Borders.Item(BORDER_SIDES[k]);
        if (bd === 'none') { x.Visible = msoFalse; return; }
        /* 先 Visible、Weight 再 ForeColor：先设颜色时表格外圈有的边会丢色 */
        x.Visible = msoTrue;
        x.Weight = bd.weight;
        x.ForeColor.RGB = hex2rgb(bd.color);
      });
    }
    if (o.valign) csh.TextFrame.VerticalAnchor = o.valign === 'middle' ? msoAnchorMiddle : o.valign === 'bottom' ? msoAnchorBottom : msoAnchorTop;
    if (o.text) {
      if (o.text.inset) applyInset(csh, o.text.inset);
      applyStyle(csh.TextFrame.TextRange, o.text);
    }
  }));
  touch(sh);
  return { id: sh.Id, cells: rs.length * cs.length };
}
function setCells(sh, data, o) {
  sh = shape(sh);
  o = o || {};
  const t = sh.Table;
  let n = 0;
  if (Array.isArray(data) && Array.isArray(data[0])) {
    const r0 = o.r || 1, c0 = o.c || 1;
    data.forEach((row, i) => row.forEach((v, j) => {
      if (v === null || v === undefined) return;
      writeTextKeepFormat(t.Cell(r0 + i, c0 + j).Shape.TextFrame.TextRange, v);
      n++;
    }));
  } else {
    arr(data).forEach((x) => { writeTextKeepFormat(t.Cell(x.r, x.c).Shape.TextFrame.TextRange, x.v); n++; });
  }
  return { id: sh.Id, cells: n };
}
function merge(sh, r1, c1, r2, c2) {
  sh = shape(sh);
  sh.Table.Cell(r1, c1).Merge(sh.Table.Cell(r2, c2));
  return { id: sh.Id };
}
function mergedRanges(sh) {
  sh = shape(sh);
  const t = sh.Table;
  const nr = t.Rows.Count, nc = t.Columns.Count;
  /* 冷启动表格尚未排版时 Cell.Shape.Width 为 0，读取 BoundHeight 可触发内核排版计算 */
  try { if (nr > 0 && nc > 0 && !(t.Cell(1, 1).Shape.Width > 0)) { const _bh = t.Cell(1, 1).Shape.TextFrame.TextRange.BoundHeight; void _bh; } } catch (e) { /* 忽略预热 */ }
  const rowH = [0], colW = [0];
  for (let r = 1; r <= nr; r++) rowH.push(t.Rows.Item(r).Height);
  for (let c = 1; c <= nc; c++) colW.push(t.Columns.Item(c).Width);
  const visited = {};
  const out = [];
  let hasDim = false;
  for (let r = 1; r <= nr; r++) {
    for (let c = 1; c <= nc; c++) {
      if (visited[r + ',' + c]) continue;
      const cs = t.Cell(r, c).Shape;
      const w = cs.Width, h = cs.Height;
      if (w > 0 || h > 0) hasDim = true;
      if (!(w > 0) && !(h > 0)) continue;
      let c2 = c, accW = colW[c];
      while (c2 < nc && w - accW > 2) { c2++; accW += colW[c2]; }
      let r2 = r, accH = rowH[r];
      while (r2 < nr && h - accH > 2) { r2++; accH += rowH[r2]; }
      if (r2 > r || c2 > c) {
        out.push({ r1: r, c1: c, r2: r2, c2: c2 });
        for (let rr = r; rr <= r2; rr++) for (let cc = c; cc <= c2; cc++) visited[rr + ',' + cc] = true;
      }
    }
  }
  if (!hasDim) {
    const s = slideOfShape(sh);
    if (s && typeof queryTable === 'function') {
      try {
        const q = queryTable({ slideIndex: s.SlideIndex, shapeId: sh.Id });
        if (q && q.ok && q.data && Array.isArray(q.data.mergedRanges)) {
          return q.data.mergedRanges.map((m) => ({ r1: m.startRow, c1: m.startCol, r2: m.endRow, c2: m.endCol }));
        }
      } catch (e) { /* 无高级接口时返回空 */ }
    }
  }
  return out;
}
function unmergeCell(sh, r, c, nr, nc) {
  sh = shape(sh);
  const t = sh.Table;
  let tr = r, tc = c, rows = nr, cols = nc;
  if (rows === undefined || cols === undefined) {
    const hit = mergedRanges(sh).find((m) => r >= m.r1 && r <= m.r2 && c >= m.c1 && c <= m.c2);
    if (!hit) fail('单元格 (' + r + ', ' + c + ') 当前未合并；如需强制拆分为多格，请显式传 rows 和 cols');
    tr = hit.r1; tc = hit.c1;
    rows = rows === undefined ? (hit.r2 - hit.r1 + 1) : rows;
    cols = cols === undefined ? (hit.c2 - hit.c1 + 1) : cols;
  }
  t.Cell(tr, tc).Split(rows, cols);
  touch(sh);
  return { id: sh.Id, r: tr, c: tc, rows: rows, cols: cols };
}
function rows(sh) {
  sh = shape(sh);
  const t = sh.Table;
  return {
    add: (before) => { if (before === undefined || before === 'end') t.Rows.Add(); else t.Rows.Add(before); return { rows: t.Rows.Count }; },
    del: (n) => { t.Rows.Item(n).Delete(); return { rows: t.Rows.Count }; },
    height: (n, h) => { t.Rows.Item(n).Height = h; return { row: n, height: round(t.Rows.Item(n).Height) }; },
  };
}
function cols(sh) {
  sh = shape(sh);
  const t = sh.Table;
  return {
    add: (before) => {
      if (before === undefined || before === 'end') {
        const n = t.Columns.Count;
        t.Columns.Add(n);
        for (let r = 1; r <= t.Rows.Count; r++) {
          const src = t.Cell(r, n + 1).Shape.TextFrame.TextRange;
          t.Cell(r, n).Shape.TextFrame.TextRange.Text = src.Text;
          src.Text = '';
        }
      } else {
        t.Columns.Add(before);
      }
      return { cols: t.Columns.Count };
    },
    del: (n) => { t.Columns.Item(n).Delete(); return { cols: t.Columns.Count }; },
    width: (n, w) => { t.Columns.Item(n).Width = w; return { col: n, width: round(t.Columns.Item(n).Width) }; },
  };
}
