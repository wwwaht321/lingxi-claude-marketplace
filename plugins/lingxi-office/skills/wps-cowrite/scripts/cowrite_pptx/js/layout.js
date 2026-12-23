/* ---------- 排版（D8：AutoSize 覆盖高度；D15：视觉组跟随移动） ---------- */
function contains(a, b) {
  return b.l >= a.l - EPS && b.t >= a.t - EPS && b.l + b.w <= a.l + a.w + EPS && b.t + b.h <= a.t + a.h + EPS;
}
/* wh：页面面积。循环里调用时由调用方先算好传入，避免每次都读页面尺寸 */
function isBackground(b, wh) { return b.w * b.h >= (wh === undefined ? SLIDE_W() * SLIDE_H() : wh) * 0.9; }
function companions(sh) {
  const s = slideOfShape(sh);
  if (!s) return [];
  const b0 = box(sh);
  return shapeList(s, false).filter((o) => o.Id !== sh.Id && !isBackground(box(o)) && contains(b0, box(o)));
}
function setBox(sh, b, opts) {
  opts = opts || {};
  sh = shape(sh);
  const before = box(sh);
  const group = opts.group === false ? [] : companions(sh);
  if (b.h !== undefined && hasText(sh)) { try { sh.TextFrame.AutoSize = ppAutoSizeNone; } catch (e) { /* 非文本框 */ } }
  if (b.w !== undefined) sh.Width = b.w;
  if (b.h !== undefined) sh.Height = b.h;
  if (b.l !== undefined) sh.Left = b.l;
  if (b.t !== undefined) sh.Top = b.t;
  const dx = sh.Left - before.l, dy = sh.Top - before.t;
  group.forEach((g) => { g.Left = g.Left + dx; g.Top = g.Top + dy; touch(g); });
  touch(sh);
  return { id: sh.Id, box: box(sh), moved: group.map((g) => g.Id) };
}
function bounds(list) {
  const bs = list.map(box);
  const l = Math.min.apply(null, bs.map((b) => b.l)), t = Math.min.apply(null, bs.map((b) => b.t));
  const r = Math.max.apply(null, bs.map((b) => b.l + b.w)), btm = Math.max.apply(null, bs.map((b) => b.t + b.h));
  return { l: l, t: t, w: r - l, h: btm - t };
}
function align(list, dir, opts) {
  opts = opts || {};
  list = arr(list).map((x) => shape(x));
  if (!list.length) fail('align 至少需要 1 个形状');
  const ref = opts.to === 'slide' || list.length === 1 ? { l: 0, t: 0, w: SLIDE_W(), h: SLIDE_H() } : bounds(list);
  list.forEach((sh) => {
    const b = box(sh);
    const nb = {};
    if (dir === 'left') nb.l = ref.l;
    else if (dir === 'center') nb.l = ref.l + (ref.w - b.w) / 2;
    else if (dir === 'right') nb.l = ref.l + ref.w - b.w;
    else if (dir === 'top') nb.t = ref.t;
    else if (dir === 'middle') nb.t = ref.t + (ref.h - b.h) / 2;
    else if (dir === 'bottom') nb.t = ref.t + ref.h - b.h;
    else fail('align 方向须为 left/center/right/top/middle/bottom：' + dir);
    setBox(sh, nb, opts);
  });
  return { aligned: list.map((s) => s.Id), dir: dir };
}
function distribute(list, axis, opts) {
  opts = opts || {};
  list = arr(list).map((x) => shape(x));
  if (list.length < 2) fail('distribute 至少需要 2 个形状');
  const h = axis === 'h';
  if (!h && axis !== 'v') fail('distribute 方向须为 \'h\' 或 \'v\'');
  const P = h ? 'l' : 't', S = h ? 'w' : 'h';
  list.sort((a, b) => box(a)[P] - box(b)[P]);
  const sizes = list.map((s) => box(s)[S]);
  const total = sizes.reduce((a, b) => a + b, 0);
  let start, gap;
  if (isNum(opts.gap)) {
    gap = opts.gap;
    start = opts.to === 'slide' ? ((h ? SLIDE_W() : SLIDE_H()) - total - gap * (list.length - 1)) / 2 : box(list[0])[P];
  } else if (opts.to === 'slide') {
    gap = ((h ? SLIDE_W() : SLIDE_H()) - total) / (list.length + 1);
    start = gap;
  } else {
    const first = box(list[0]), last = box(list[list.length - 1]);
    start = first[P];
    gap = (last[P] + last[S] - first[P] - total) / (list.length - 1);
  }
  let pos = start;
  list.forEach((sh, i) => {
    const nb = {}; nb[P] = pos;
    setBox(sh, nb, opts);
    pos += sizes[i] + gap;
  });
  return { distributed: list.map((s) => s.Id), gap: round(gap) };
}
function grid(rows, cols, opts) {
  opts = opts || {};
  const gap = opts.gap === undefined ? 16 : opts.gap;
  let a = opts.area;
  if (a) checkBox(a, 'grid 的 area');
  else {
    const m = opts.margin === undefined ? 36 : opts.margin;
    const top = opts.top === undefined ? m : opts.top;
    const bottom = opts.bottom === undefined ? m : opts.bottom;
    a = { l: m, t: top, w: SLIDE_W() - 2 * m, h: SLIDE_H() - top - bottom };
  }
  const w = (a.w - gap * (cols - 1)) / cols;
  const hh = (a.h - gap * (rows - 1)) / rows;
  const out = [];
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) out.push({ l: round(a.l + c * (w + gap)), t: round(a.t + r * (hh + gap)), w: round(w), h: round(hh) });
  return out;
}
/* 把一个区域沿水平（'h'，得到左右各栏）或垂直（'v'，得到上下各行）方向按权重切开 */
function divide(b, dir, parts, gap) {
  checkBox(b, 'divide');
  const h = dir === 'h';
  if (!h && dir !== 'v') fail('divide 方向须为 \'h\'（左右分栏）或 \'v\'（上下分行）');
  const ps = (isNum(parts) ? Array.apply(null, Array(parts)).map(() => 1) : arr(parts)).map((x) => {
    if (isObj(x) && isNum(x.pt) && x.pt >= 0) return { fixed: x.pt };
    const m = /^([\d.]+)\s*pt$/.exec(String(x));
    if (m) return { fixed: parseFloat(m[1]) };
    if (!isNum(x) || x <= 0) fail('divide 的 parts 须为份数、权重数组或含固定尺寸的数组，如 3、[3, 2]、[1, \'84pt\']');
    return { weight: x };
  });
  if (!ps.length) fail('divide 至少要 1 份');
  gap = gap === undefined ? 16 : gap;
  const total = ps.reduce((x, y) => x + (y.weight || 0), 0);
  const avail = (h ? b.w : b.h) - gap * (ps.length - 1) - ps.reduce((x, y) => x + (y.fixed || 0), 0);
  if (avail < 0 || (total > 0 && avail <= 0)) fail('divide 的区域放不下这 ' + ps.length + ' 份（间距 ' + gap + '）');
  let pos = h ? b.l : b.t;
  return ps.map((x) => {
    const len = x.fixed !== undefined ? x.fixed : avail * x.weight / total;
    const o = h ? { l: round(pos), t: b.t, w: round(len), h: b.h } : { l: b.l, t: round(pos), w: b.w, h: round(len) };
    pos += len + gap;
    return o;
  });
}

/* ---------- 插入 ---------- */
function checkBox(b, what) {
  if (!b || !isNum(b.l) || !isNum(b.t) || !isNum(b.w) || !isNum(b.h)) fail(what + ' 需要 box {l,t,w,h}（磅）');
}

/* ---------- 校验 ---------- */
function overlapArea(a, b) {
  const w = Math.min(a.l + a.w, b.l + b.w) - Math.max(a.l, b.l);
  const h = Math.min(a.t + a.h, b.t + b.h) - Math.max(a.t, b.t);
  return w > 0 && h > 0 ? w * h : 0;
}
function board(x) { const k = x.kind; return k === 'shape' || k === 'picture' || k === 'group'; }
function verify(sel, o) {
  o = o || {};
  const W = SLIDE_W(), H = SLIDE_H();
  const out = [];
  const all = o.all === true || !Object.keys(__t).length;
  slides(sel === undefined ? 'all' : sel).forEach((s) => {
    const xs = shapeList(s, false).map(facts);
    const focus = xs.map((x) => all || __t[x.id] === true);
    const bg = xs.map((x) => isBackground(x.box, W * H));
    /* 重叠看可见内容：形状框只是容器，框相交而文字、图表本身没碰到的不算。可见范围用到时才算（图表要读很多属性） */
    const vs = [];
    const ink = (i) => (vs[i] === undefined ? (vs[i] = visualBox(xs[i])) : vs[i]);
    const r = { index: s.SlideIndex, id: s.SlideID, outOfBounds: [], overlaps: [], overlapBoxes: [], overflowText: [] };
    xs.forEach((x, i) => {
      if (!focus[i]) return;
      const b = x.box;
      if (b.l < -EPS || b.t < -EPS || b.l + b.w > W + EPS || b.t + b.h > H + EPS) r.outOfBounds.push(x.id);
      const over = overflowOf(x);
      if (over) r.overflowText.push({ id: x.id, over: over });
    });
    for (let i = 0; i < xs.length; i++) {
      if (bg[i]) continue;
      for (let j = i + 1; j < xs.length; j++) {
        if ((!focus[i] && !focus[j]) || bg[j]) continue;
        const bi = xs[i].box, bj = xs[j].box;
        /* 整个落在底板（色块、卡片、图片）上的是有意叠放；落在图表、文字、表格上的照样算重叠 */
        if ((contains(bi, bj) && board(xs[i])) || (contains(bj, bi) && board(xs[j]))) continue;
        /* 粗筛：可见范围落在框内的一方先用形状框比，不相交就不用再算可见范围 */
        const ai = inBox(xs[i]) ? bi : ink(i), aj = inBox(xs[j]) ? bj : ink(j);
        if (!ai || !aj || !clipBox(ai, aj)) continue;
        const vi = ink(i), vj = ink(j);
        if (!vi || !vj) continue;
        const ov = clipBox(vi, vj);
        if (ov && ov.w >= 1.5 && ov.h >= 1.5 && ov.w * ov.h > 4) {
          r.overlaps.push([xs[i].id, xs[j].id]);
          r.overlapBoxes.push(ov);
        }
      }
    }
    if (!r.overlapBoxes.length) delete r.overlapBoxes;
    if (r.outOfBounds.length || r.overlaps.length || r.overflowText.length) out.push(r);
  });
  out.forEach((r) => {
    if (r.outOfBounds.length) warn('第 ' + r.index + ' 页越界形状 id=' + r.outOfBounds.join(','));
    if (r.overlaps.length) warn('第 ' + r.index + ' 页可见内容重叠 ' + r.overlaps.map((p, k) => p.join('&') + '（约 ' + Math.round(r.overlapBoxes[k].w) + '×' + Math.round(r.overlapBoxes[k].h) + ' 磅）').join('，')
      + '；图表、文字的可见范围是估算的，请截图复核，以视觉上重叠为准');
    if (r.overflowText.length) warn('第 ' + r.index + ' 页文本溢出 id=' + r.overflowText.map((x) => x.id).join(','));
  });
  return { ok: !out.length, issues: out };
}

/* 内容安全区：页面去掉边距，再避开母版/版式上的页眉、页脚装饰和本页标题 */
function area(ref, o, xs) {
  o = o || {};
  const s = slide(ref);
  const W = SLIDE_W(), H = SLIDE_H();
  const m = o.margin === undefined ? Math.round(Math.min(W, H) * 0.045) : o.margin;
  const gap = o.gap === undefined ? 8 : o.gap;
  let top = m, bottom = H - m, left = m, right = W - m;
  const avoid = [];
  const deco = [];
  const collect = (shapes) => {
    const n = shapes.Count;
    for (let i = 1; i <= n; i++) {
      const sh = shapes.Item(i);
      if (sh.Type === msoPlaceholder) continue;
      const b = box(sh);
      if (isBackground(b, W * H)) continue;
      if (b.w < 16 && b.h < 16) continue;
      deco.push(b);
    }
  };
  let showMaster = true;
  try { showMaster = on(s.DisplayMasterShapes); } catch (e) { showMaster = true; }
  if (showMaster) { try { collect(s.Master.Shapes); } catch (e) { /* 无母版形状 */ } }
  try { collect(s.CustomLayout.Shapes); } catch (e) { /* 无版式形状 */ }
  deco.forEach((b) => {
    const e = edges(b);
    if (e.b <= H * 0.25) top = Math.max(top, e.b + gap);
    else if (e.t >= H * 0.8 && b.w >= W * 0.5) bottom = Math.min(bottom, e.t - gap);
    else if (e.r <= W * 0.12 && b.h >= H * 0.5) left = Math.max(left, e.r + gap);
    else if (e.l >= W * 0.88 && b.h >= H * 0.5) right = Math.min(right, e.l - gap);
    else avoid.push(b);
  });
  if (o.title !== false) {
    /* xs：调用方已读好的形状快照（audit），省得再读一遍 */
    const titles = xs ? xs.filter((x) => PLACEHOLDERS.title.indexOf(x.ph) >= 0 && x.text.trim()).map((x) => x.box)
      : shapeList(s, false).filter((sh) => PLACEHOLDERS.title.indexOf(placeholderType(sh)) >= 0 && textOf(sh).trim()).map(box);
    titles.forEach((b) => {
      const e = edges(b);
      if (e.b <= H * 0.4) top = Math.max(top, e.b + gap);
    });
  }
  return { l: round(left), t: round(top), w: round(right - left), h: round(bottom - top), avoid: avoid };
}

/* 把形状放进指定区域：图片/组合/图表保持比例缩放并居中，文本框设为该区域并按需缩字 */
function place(sh, b, o) {
  o = o || {};
  sh = shape(sh);
  checkBox(b, 'place');
  const kind = kindOf(sh);
  const res = { id: sh.Id, kind: kind };
  const H = { left: 0, center: 0.5, right: 1 }, V = { top: 0, middle: 0.5, bottom: 1 };
  const ax = H[o.align === undefined ? 'center' : o.align], ay = V[o.valign === undefined ? 'middle' : o.valign];
  if (ax === undefined || ay === undefined) fail('place 的 align 须为 left/center/right，valign 须为 top/middle/bottom');
  if (kind === 'text' || (kind === 'shape' && hasText(sh) && o.fit !== 'contain')) {
    const tf = sh.TextFrame;
    try { tf.AutoSize = ppAutoSizeNone; tf.WordWrap = msoTrue; } catch (e) { /* 保持原设置 */ }
    sh.Left = b.l; sh.Top = b.t; sh.Width = b.w; sh.Height = b.h;
    const mode = o.fit === undefined ? 'shrink' : o.fit;
    if (['shrink', 'grow', 'none'].indexOf(mode) < 0) fail('文本的 fit 须为 shrink/grow/none：' + mode);
    res.overflow = fitText(sh, mode, o.minSize);
    const fr = fontRange(sh);
    if (fr) res.fontSize = fr[0] === fr[1] ? fr[0] : fr;
    res.ink = inkBox(sh, box(sh));
  } else if (kind === 'table') {
    sh.Width = b.w;
    if (sh.Height > b.h + 2) { try { sh.Height = b.h; } catch (e) { /* 行高由内容决定 */ } }
    sh.Left = b.l + (b.w - sh.Width) * ax;
    sh.Top = b.t + Math.max(0, b.h - sh.Height) * ay;
    if (sh.Height > b.h + 2) { res.over = round(sh.Height - b.h); warn('表格 id=' + sh.Id + ' 高度超出区域约 ' + res.over + 'pt（行高由内容决定，可缩小字号或加宽）'); }
  } else {
    const mode = o.fit === undefined ? 'contain' : o.fit;
    if (mode !== 'contain' && mode !== 'stretch') fail('图片/形状的 fit 须为 contain 或 stretch：' + mode);
    const w0 = sh.Width, h0 = sh.Height;
    let lock = null;
    try { lock = sh.LockAspectRatio; sh.LockAspectRatio = msoFalse; } catch (e) { lock = null; }
    if (mode === 'stretch' || !(w0 > 0) || !(h0 > 0)) { sh.Width = b.w; sh.Height = b.h; }
    else {
      const k = Math.min(b.w / w0, b.h / h0);
      sh.Width = w0 * k; sh.Height = h0 * k;
      res.scale = round(k);
    }
    if (lock !== null) { try { sh.LockAspectRatio = lock; } catch (e) { /* 保持解锁 */ } }
    sh.Left = b.l + (b.w - sh.Width) * ax;
    sh.Top = b.t + (b.h - sh.Height) * ay;
  }
  touch(sh);
  res.box = box(sh);
  return res;
}
/* MsoZOrderCmd 取数值，避免依赖服务端是否注入了全部常量 */
const ORDER = { front: 0, back: 1, forward: 2, backward: 3 };
function order(sh, where) {
  sh = shape(sh);
  if (ORDER[where] === undefined) fail('order 须为 front/back/forward/backward：' + where);
  sh.ZOrder(ORDER[where]);
  touch(sh);
  return { id: sh.Id, z: sh.ZOrderPosition };
}
/* 这个形状在本页主动画序列里有几个效果 */
function animated(sh) {
  try {
    const q = slideOfShape(sh).TimeLine.MainSequence;
    let n = 0;
    for (let i = 1; i <= q.Count; i++) { try { if (q.Item(i).Shape.Id === sh.Id) n++; } catch (e) { /* 跳过读不到的效果 */ } }
    return n;
  } catch (e) { return 0; }
}
/* 删除保护：这些对象删了无法用接口重新生成（嵌入对象的内容、图表数据、SmartArt 结构、动画设置都会丢） */
function keepWhy(sh) {
  const k = kindOf(sh);
  if (k === 'ole') return '嵌入对象，如公式';
  if (k === 'chart') return '图表';
  if (k === 'diagram') return 'SmartArt';
  const n = animated(sh);
  return n ? '带 ' + n + ' 个动画效果' : null;
}
function remove(list, o) {
  o = o || {};
  const shapes = arr(list).map((x) => shape(x));
  if (!o.force) {
    const kept = shapes.map((sh) => { const why = keepWhy(sh); return why ? 'id=' + sh.Id + '（' + why + '）' : null; }).filter((x) => x);
    if (kept.length) {
      fail('没有删除：' + kept.join('、') + '。这类对象删除后无法重新生成；只想挪开就用 set_box/place 移动或缩放。'
        + '确认要删除时传 force=True');
    }
  }
  const ids = shapes.map((sh) => { const id = sh.Id; sh.Delete(); return id; });
  return { removed: ids };
}
