/* ---------- 排版诊断与重排 ---------- */
/* 形状类型 → 类别。7/10/12 是嵌入对象（公式、Visio、Excel 等），27 是加载项；它们没有文字和填充，
   不能当成空形状，删除后也无法用接口重新生成 */
const KIND = { 3: 'chart', 6: 'group', 7: 'ole', 9: 'line', 10: 'ole', 11: 'picture', 12: 'ole', 13: 'picture', 16: 'media',
  20: 'group', 22: 'picture', 24: 'diagram', 26: 'media', 27: 'ole', 28: 'picture', 29: 'picture', 30: 'picture' };
/* 只有这几类普通形状才可能是「空形状」：自选图形、任意多边形、文本框 */
const PLAIN_TYPES = [1, 5, 17];
function on(v) { return v === -1 || v === true || v === 1; }
/* 形状快照：诊断、校验在一次请求里反复用到同一批属性，而 AirScript 每次读属性都是一次远程调用，这里每个属性只读一次。
   只在不改文档的读取里用 */
function cached(o) {
  const c = {};
  const get = (k) => (Object.prototype.hasOwnProperty.call(c, k) ? c[k] : (c[k] = o[k]));
  get.raw = o;
  return get;
}
function facts(sh) {
  const type = sh.Type, table = isTable(sh), h = sh.Height;
  const x = { sh: sh, id: sh.Id, type: type, height: h, box: { l: round(sh.Left), t: round(sh.Top), w: round(sh.Width), h: round(h) },
    ph: null, text: '', tf: null, tr: null };
  if (type === msoPlaceholder) { try { x.ph = sh.PlaceholderFormat.Type; } catch (e) { /* 读不到占位符类型 */ } }
  if (!table && !KIND[type] && hasText(sh)) {
    x.tf = cached(sh.TextFrame);
    x.tr = cached(x.tf('TextRange'));
    x.text = String(x.tr('Text') || '').replace(/\r/g, '\n');
  }
  x.kind = table ? 'table' : KIND[type] || (x.text.trim() ? 'text' : 'shape');
  if (x.kind === 'text' || x.kind === 'shape') {
    x.fill = filled(sh);
    x.framed = x.fill || lined(sh);  // 有底色或边框：可见范围就是形状框
  }
  return x;
}
function kindOf(sh) {
  if (isTable(sh)) return 'table';
  const k = KIND[sh.Type];
  if (k) return k;
  return hasText(sh) && textOf(sh).trim() ? 'text' : 'shape';
}
function filled(sh) {
  try { const f = sh.Fill; return on(f.Visible) && !(f.Transparency > 0.5); } catch (e) { return false; }
}
function lined(sh) { try { return on(sh.Line.Visible); } catch (e) { return false; } }
/* 会挡住下层内容的形状：图片、图表、媒体，以及有实色填充的形状和表格 */
function opaque(x) {
  const kind = x.kind;
  if (kind === 'picture' || kind === 'chart' || kind === 'media' || kind === 'ole') return true;
  if (kind === 'table') { try { return filled(x.sh.Table.Cell(1, 1).Shape); } catch (e) { return false; } }
  if (kind === 'text' || kind === 'shape') return x.fill;
  return false;
}

/* 退场过的形状按「是否同时在场」分组：同组的形状在某一帧同时可见，不同组的形状轮流出现 */
function revealGroups(f) {
  const exits = {};
  f.frames.forEach((x) => (x.out || []).forEach((id) => { exits[id] = true; }));
  const ids = Object.keys(exits).map(Number);
  const together = {};
  f.frames.forEach((x) => {
    const v = x.visible.filter((id) => exits[id]);
    v.forEach((a) => v.forEach((b) => { together[a + ',' + b] = true; }));
  });
  const seen = {};
  const groups = [];
  ids.forEach((id) => {
    if (seen[id]) return;
    const g = [];
    const stack = [id];
    while (stack.length) {
      const x = stack.pop();
      if (seen[x]) continue;
      seen[x] = true;
      g.push(x);
      ids.forEach((y) => { if (!seen[y] && together[x + ',' + y]) stack.push(y); });
    }
    groups.push(g);
  });
  return groups;
}

function fontRange(sh, tr) {
  let lo = 0, hi = 0;
  try {
    tr = tr || sh.TextFrame.TextRange;
    const n = Math.min(tr.Paragraphs().Count, 40);
    for (let i = 1; i <= n; i++) {
      const sz = tr.Paragraphs(i).Font.Size;
      if (!(sz > 0)) continue;
      lo = lo ? Math.min(lo, sz) : sz;
      hi = Math.max(hi, sz);
    }
  } catch (e) { /* 读不到则不报 */ }
  return lo ? [lo, hi] : null;
}
/* 文字实际占的区域：文本框往往比文字高，按垂直锚点取文字高度，避免把空白边框算成遮挡或越界 */
function inkBox(sh, b) {
  try {
    const tf = sh.TextFrame;
    const need = tf.TextRange.BoundHeight + tf.MarginTop + tf.MarginBottom;
    if (!(need > 0) || Math.abs(need - b.h) <= 2) return b;
    const anchor = tf.VerticalAnchor;
    const t = anchor === 3 ? b.t + (b.h - need) / 2 : anchor === 4 ? b.t + b.h - need : b.t;
    return { l: b.l, t: round(t), w: b.w, h: round(need) };
  } catch (e) { return b; }
}
/* 可见范围：形状框只是容器，判断重叠、越界要看真正画出来的东西。
   无底色无边框的文字 → 文字实际占的区域；无底色无边框的图表 → 标题、图例、绘图区（含数据标签、坐标轴、数据表）；
   无底色无边框也无文字的形状 → null（看不见）；其余（图片、表格、有底色或边框的形状）→ 形状框 */
function solidFill(f) {
  try { return on(f.Visible) && f.Transparency >= 0 && f.Transparency < 0.5; } catch (e) { return false; }
}
function solidLine(ln) {
  try { return on(ln.Visible) && ln.Weight > 0 && ln.Transparency >= 0 && ln.Transparency < 0.5; } catch (e) { return false; }
}
function unionBox(bs) {
  const l = Math.min.apply(null, bs.map((b) => b.l)), t = Math.min.apply(null, bs.map((b) => b.t));
  const r = Math.max.apply(null, bs.map((b) => b.l + b.w)), btm = Math.max.apply(null, bs.map((b) => b.t + b.h));
  return { l: l, t: t, w: r - l, h: btm - t };
}
function clipBox(a, b) {
  const l = Math.max(a.l, b.l), t = Math.max(a.t, b.t);
  const r = Math.min(a.l + a.w, b.l + b.w), btm = Math.min(a.t + a.h, b.t + b.h);
  return r > l && btm > t ? { l: round(l), t: round(t), w: round(r - l), h: round(btm - t) } : null;
}
function textInk(x, b) {
  try {
    const tr = x.tr;
    const v = { l: tr('BoundLeft'), t: tr('BoundTop'), w: tr('BoundWidth'), h: tr('BoundHeight') };
    if ([v.l, v.t, v.w, v.h].every(isNum) && v.w > 0 && v.h > 0) return { l: round(v.l), t: round(v.t), w: round(v.w), h: round(v.h) };
  } catch (e) { /* 读不到则按锚点估算 */ }
  return inkBox(x.sh, b);
}
/* 同 overflow(sh)，用快照里已读到的高度和文字框属性 */
function overflowOf(x) {
  try {
    if (!x.tf) return 0;
    const need = x.tr('BoundHeight') + x.tf('MarginTop') + x.tf('MarginBottom');
    return need - x.height > 2 ? round(need - x.height) : 0;
  } catch (e) { return 0; }
}
const PIE_TYPES = [5, 69, -4102, 70, 68, 71, -4120, 80];
function chartInk(sh, b) {
  try {
    const c = sh.Chart;
    if (solidFill(c.ChartArea.Format.Fill) || solidLine(c.ChartArea.Format.Line)) return b;
    const parts = [];
    const add = (l, t, w, h) => { if ([l, t, w, h].every(isNum) && w > 0 && h > 0) parts.push({ l: b.l + l, t: b.t + t, w: w, h: h }); };
    const p = c.PlotArea;
    const pie = PIE_TYPES.indexOf(c.ChartType) >= 0;
    /* 数据标签：引擎给不出标签位置，只给得出尺寸；饼图标签在外侧时按整个标签宽高外扩，其余按半个 */
    let lw = 0, lh = 0, outside = false;
    const ns = Math.min(c.SeriesCollection().Count, 10);
    for (let i = 1; i <= ns; i++) {
      const se = c.SeriesCollection(i);
      let has = false;
      try { has = on(se.HasDataLabels); } catch (e) { /* 没有标签 */ }
      if (!has) continue;
      try { outside = outside || [2, 5].indexOf(se.DataLabels().Position) >= 0; } catch (e) { /* 位置未知 */ }
      const np = Math.min(se.Points().Count, 30);
      for (let k = 1; k <= np; k++) {
        try { const dl = se.Points(k).DataLabel; lw = Math.max(lw, dl.Width || 0); lh = Math.max(lh, dl.Height || 0); } catch (e) { /* 单个点读不到 */ }
      }
    }
    const fx = pie && outside ? lw : lw / 2, fy = pie && outside ? lh : lh / 2;
    let ax = 0, ay = 0;
    try { if (!pie && on(c.HasAxis(1))) ay = 18; } catch (e) { /* 无坐标轴 */ }
    try { if (!pie && on(c.HasAxis(2))) ax = 36; } catch (e) { /* 无坐标轴 */ }
    add(p.InsideLeft - Math.max(fx, ax), p.InsideTop - fy, p.InsideWidth + 2 * fx + Math.max(0, ax - fx), p.InsideHeight + fy + Math.max(fy, ay));
    try {
      if (on(c.HasTitle)) {
        const ti = c.ChartTitle;
        const sz = (ti.Format && ti.Format.TextFrame2 && ti.Format.TextFrame2.TextRange.Font.Size) || 14;
        const w = isNum(ti.Width) && ti.Width > 0 ? ti.Width : String(ti.Text || '').length * sz;
        const h = isNum(ti.Height) && ti.Height > 0 ? ti.Height : sz * 1.5;
        add(ti.Left, ti.Top, w, h);
      }
    } catch (e) { /* 标题读不到 */ }
    try { if (on(c.HasLegend)) add(c.Legend.Left, c.Legend.Top, c.Legend.Width, c.Legend.Height); } catch (e) { /* 图例读不到 */ }
    try { if (on(c.HasDataTable)) add(0, p.InsideTop + p.InsideHeight, b.w, b.h - p.InsideTop - p.InsideHeight); } catch (e) { /* 无数据表 */ }
    if (!parts.length) return b;
    return clipBox(unionBox(parts), b) || b;
  } catch (e) { return b; }
}
function visualBox(x) {
  const b = x.box;
  if (x.kind === 'chart') return chartInk(x.sh, b);
  if (x.kind !== 'text' && x.kind !== 'shape') return b;
  if (x.framed) return b;
  if (x.text.trim()) return textInk(x, b);
  return null;
}
/* 可见范围一定落在形状框内（图表裁到框内，其余就是形状框），可以先拿形状框粗筛 */
function inBox(x) { return (x.kind !== 'text' && x.kind !== 'shape') || x.framed; }
/* 文字左缘：左对齐（含两端、分散）的文字从 box.l + 左内边距开始；居中、右对齐的文字左缘随内容变化，不参与左缘比较 */
function textLeft(x) {
  const b = x.box;
  try {
    const al = x.tr.raw.Paragraphs(1).ParagraphFormat.Alignment;
    const m = x.tf('MarginLeft');
    if (al === 2 || al === 3) return { x: null, align: al === 2 ? 'center' : 'right', inset: m };
    return { x: round(b.l + m), align: 'left', inset: m };
  } catch (e) { return { x: b.l, align: null, inset: 0 }; }
}
const WEIGHT = { occluded: 0, overflow: 5, outside: 0, overlap: 3, reveal: 4, smallText: 1, misaligned: 0.5, empty: 0.5 };
function score(issues) {
  let n = 0;
  issues.forEach((x) => {

    if (x.type === 'occluded') n += Math.min(10, Math.max(x.pct / 10, (x.lines || 0) * 1.5));
    else if (x.type === 'outside') n += x.of === 'slide' ? 5 : Math.max(0.5, Math.min(5, (x.depth || 0) / 15));
    else n += WEIGHT[x.type] || 0;
  });
  return Math.round(n * 10) / 10;
}
function auditSlide(s, o) {
  const mode = o.mode === undefined ? 'show' : o.mode;
  if (mode !== 'show' && mode !== 'static') fail('audit 的 mode 须为 show（按放映逐帧判断）或 static（打印、导出 PDF 等静态画面）');
  const W = SLIDE_W(), H = SLIDE_H();
  const xs = shapeList(s, false).map(facts);
  const a = area(s, {}, xs);
  const minSize = isNum(o.minSize) ? o.minSize : Math.round(H / 540 * 12);
  const effs = effectsOf(s, true);
  const fr = animFrames(s, effs, xs);
  const animCount = {};
  effs.forEach((e) => { if (e.shape !== null) animCount[e.shape] = (animCount[e.shape] || 0) + 1; });
  /* 每个形状在哪些帧可见；没有动画的页只有一帧 */
  const seen = {};
  if (fr && mode === 'show') fr.frames.forEach((f, k) => f.visible.forEach((id) => { (seen[id] = seen[id] || []).push(k); }));
  const last = fr ? fr.frames.length - 1 : 0;
  let rotations = 0;
  const issues = [];
  /* 放映中由动画带出来的遮挡（单击后弹出的图片、说明等）是作者有意安排的讲解方式，只记录不计分 */
  const covers = [];
  const items = xs.map((x, i) => {
    const kind = x.kind;
    const it = { id: x.id, name: x.sh.Name, kind: kind, box: x.box, z: i + 1 };
    it._opaque = opaque(x);
    /* 只有铺满整页的图片、色块算背景；铺满整页的表格、文字仍是内容 */
    it._bg = (kind === 'picture' || kind === 'shape') && isBackground(it.box, W * H);
    it._title = PLACEHOLDERS.title.indexOf(x.ph) >= 0;
    it._content = kind !== 'shape' && kind !== 'line';
    it._ink = visualBox(x) || it.box;
    if (it._ink !== it.box && ['l', 't', 'w', 'h'].some((k) => Math.abs(it._ink[k] - it.box[k]) >= 1)) it.ink = it._ink;
    it._tl = kind === 'text' ? textLeft(x) : { x: it.box.l, align: null, inset: 0 };
    if (it._tl.x !== null && Math.abs(it._tl.x - it.box.l) >= 0.5) it.textL = it._tl.x;
    if (kind === 'shape' && PLAIN_TYPES.indexOf(x.type) >= 0 && !x.framed && !animCount[x.id]) { it.empty = true; issues.push({ type: 'empty', id: x.id }); }
    /* 有非空文字的形状一定归为 text */
    if (kind === 'text') {
      const t = x.text.trim();
      it.chars = t.length;
      const fr = fontRange(x.sh, x.tr.raw);
      if (fr) { it.fontSize = fr[0] === fr[1] ? fr[0] : fr; it._fs = fr[1]; if (fr[0] < minSize) issues.push({ type: 'smallText', id: x.id, size: fr[0] }); }
      const over = overflowOf(x);
      if (over) { it.overflow = over; issues.push({ type: 'overflow', id: x.id, over: over }); }
    }
    return it;
  });
  const body = items.filter((it) => it._content && !it._bg);
  /* 越界：超出页面，或压进页眉/页脚/边距 */
  const ae = edges(a);
  body.forEach((it) => {
    const e = edges(it._ink);
    const out = [];
    const tol = 2;
    if (e.l < -tol) out.push('left'); if (e.t < -tol) out.push('top');
    if (e.r > W + tol) out.push('right'); if (e.b > H + tol) out.push('bottom');
    if (out.length) { issues.push({ type: 'outside', id: it.id, of: 'slide', edges: out }); return; }
    /* 整体落在页眉带内的是标题，不算越界 */
    if (it._title || e.b <= ae.t + tol) { it.role = 'title'; return; }
    /* 单击后才弹出的形状（放映模式）可以临时压住页眉、边距，属于讲解安排 */
    if (fr && mode === 'show' && (seen[it.id] || [])[0] !== 0) return;
    if (e.l < ae.l - tol) out.push('left'); if (e.t < ae.t - tol) out.push('top');
    if (e.r > ae.r + tol) out.push('right'); if (e.b > ae.b + tol) out.push('bottom');
    if (out.length) {
      const depth = Math.max(ae.l - e.l, ae.t - e.t, e.r - ae.r, e.b - ae.b);
      issues.push({ type: 'outside', id: it.id, of: 'area', edges: out, depth: round(depth) });
    }
  });
  /* 遮挡与叠放：上层不透明 → occluded；上层透明（如文字压在图上）→ overlap */
  for (let i = 0; i < items.length; i++) {
    const lo = items[i];
    if (!lo._content || lo._bg) continue;
    for (let j = i + 1; j < items.length; j++) {
      const up = items[j];
      if (up._bg || up.empty || up.kind === 'line') continue;
      const ov = overlapArea(lo._ink, up._ink);
      if (ov <= 4) continue;
      /* 放映模式：只比较同一帧里同时可见的形状。从不同时出现的是轮换，不算问题 */
      let when = null, common = null;
      if (fr && mode === 'show') {
        const fa = seen[lo.id] || [], fb = seen[up.id] || [];
        common = fa.filter((k) => fb.indexOf(k) >= 0);
        if (!common.length) { rotations++; continue; }
        when = common[0] === 0 ? 'static' : common.indexOf(last) >= 0 ? 'stay' : 'popup';
        /* 弹出后不退场：之后这一页还有别的动画（继续讲别的内容）才算问题，否则讲完就翻页 */
        if (when === 'stay') {
          const busy = fr.frames.slice(common[0] + 1).some((f) => ['in', 'out', 'emphasis', 'moved'].some((k) => (f[k] || []).some((id) => id !== up.id && id !== lo.id)));
          if (!busy) when = 'final';
        }
      }
      const isCover = when === 'popup' || when === 'stay' || when === 'final';
      const tagWhen = (x) => {
        if (when && when !== 'static') { x.when = when; x.frames = common; }
        if (isCover) { covers.push(x); return null; }
        return x;
      };
      const push = (x) => { const y = tagWhen(x); if (y) issues.push(y); };
      const loA = Math.max(lo._ink.w * lo._ink.h, 1), upA = Math.max(up._ink.w * up._ink.h, 1);
      if (up._opaque) {
        const pct = Math.round(ov / loA * 100);
        /* 文字按被盖住的行数判断：大段文字只被压住一两行时，面积占比很小，但那几行已经读不了 */
        let lines = 0;
        if (lo._fs) {
          const a = lo._ink, b = up._ink;
          const oh = Math.min(a.t + a.h, b.t + b.h) - Math.max(a.t, b.t);
          const ow = Math.min(a.l + a.w, b.l + b.w) - Math.max(a.l, b.l);
          if (ow >= a.w * 0.15) lines = Math.floor(oh / (lo._fs * 1.2) + 0.3);
        }
        if (pct >= 10 || lines >= 1) {
          const x = { type: 'occluded', id: lo.id, by: up.id, pct: pct };
          if (lines) x.lines = lines;
          push(x);
        }
      } else if (up._content) {
        if (lo._opaque && lo.kind === 'shape') continue;
        const pct = Math.round(ov / Math.min(loA, upA) * 100);
        if (pct >= 10) push({ type: 'overlap', ids: [lo.id, up.id], pct: pct });
      }
    }
  }
  /* 差一点没对齐：左缘或上缘相差 1～6 磅 */
  for (let i = 0; i < body.length; i++) {
    for (let j = i + 1; j < body.length; j++) {
      /* 放映模式只看一开始就在场的形状；弹出的形状位置由讲解需要决定 */
      if (fr && mode === 'show' && ((seen[body[i].id] || [])[0] !== 0 || (seen[body[j].id] || [])[0] !== 0)) continue;
      const x = body[i].box, y = body[j].box, p = body[i]._tl, q = body[j]._tl;
      const ids = [body[i].id, body[j].id];
      /* 左缘比的是文字实际起点：两个文本框 l 相同、内边距不同（常见于模板原有框和新建框混排），文字照样错开 */
      if (p.x !== null && q.x !== null) {
        const dl = Math.abs(p.x - q.x);
        if (dl >= 1 && dl <= 10) {
          const it = { type: 'misaligned', ids: ids, edge: 'left', delta: round(dl) };
          if (Math.abs(p.inset - q.inset) >= 1) it.insets = [round(p.inset), round(q.inset)];
          issues.push(it);
        }
      } else if (Math.abs(x.l - y.l) < 1 && p.align !== q.align && !body[i]._title && !body[j]._title
                 && Math.abs(x.w - y.w) <= Math.max(x.w, y.w) * 0.2 && gapV(x, y) < 40) {
        /* 同一列上下相邻、框左缘相同，却一个左对齐一个居中/右对齐：文字看起来没对齐 */
        issues.push({ type: 'misaligned', ids: ids, edge: 'align', aligns: [p.align || 'left', q.align || 'left'] });
      }
      const dt = Math.abs(x.t - y.t);
      if (dt >= 1 && dt <= 6) issues.push({ type: 'misaligned', ids: ids, edge: 'top', delta: round(dt) });
    }
  }
  const groups = fr ? revealGroups(fr) : [];
  /* 静态模式：靠动画轮流出现的内容在静态画面上会叠在一起 */
  if (mode === 'static' && groups.length) {
    const moving = {};
    groups.forEach((g) => g.forEach((id) => { moving[id] = true; }));
    issues.push({ type: 'reveal', steps: fr.steps, base: body.filter((it) => !moving[it.id]).map((it) => it.id), groups: groups });
  }
  const r = { index: s.SlideIndex, id: s.SlideID, score: score(issues), area: a, issues: issues };
  if (body.length) {
    const bs = body.filter((it) => it.role !== 'title').map((it) => it._ink);
    if (!bs.length) bs.push(body[0]._ink);
    const l = Math.min.apply(null, bs.map((b) => b.l)), t = Math.min.apply(null, bs.map((b) => b.t));
    const rr = Math.max.apply(null, bs.map((b) => b.l + b.w)), bb = Math.max.apply(null, bs.map((b) => b.t + b.h));
    r.content = { box: { l: round(l), t: round(t), w: round(rr - l), h: round(bb - t) }, fill: Math.round((rr - l) * (bb - t) / Math.max(a.w * a.h, 1) * 100) };
  }
  if (fr) {
    r.animation = { effects: fr.effects, steps: fr.steps };
    if (groups.length) r.animation.groups = groups;
    if (rotations) r.animation.rotations = rotations;
    if (covers.length) r.animation.covers = covers;
    if (fr.onDemand) r.animation.onDemand = fr.onDemand;
  }
  r.shapes = items.map((it) => {
    const x = {};
    Object.keys(it).forEach((k) => { if (k.charAt(0) !== '_') x[k] = it[k]; });
    return x;
  });
  return r;
}
function audit(sel, o) {
  o = o || {};
  const out = slides(sel).map((s) => auditSlide(s, o));
  if (!o.brief) return out;
  return out.filter((r) => r.issues.length).map((r) => {
    const c = {};
    r.issues.forEach((x) => { c[x.type] = (c[x.type] || 0) + 1; });
    return { index: r.index, id: r.id, score: r.score, issues: c };
  }).sort((x, y) => y.score - x.score);
}
function gapV(a, b) { return Math.max(0, Math.max(a.t, b.t) - Math.min(a.t + a.h, b.t + b.h)); }
function edges(b) { return { l: b.l, t: b.t, r: b.l + b.w, b: b.t + b.h }; }
