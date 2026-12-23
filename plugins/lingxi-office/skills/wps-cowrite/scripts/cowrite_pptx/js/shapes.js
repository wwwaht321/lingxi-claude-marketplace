function addText(s, text, b, st) {
  s = slide(s);
  checkBox(b, 'addText');
  const sh = s.Shapes.AddTextbox(msoTextOrientationHorizontal, b.l, b.t, b.w, b.h);
  sh.TextFrame.WordWrap = msoTrue;
  sh.TextFrame.AutoSize = ppAutoSizeNone;
  sh.TextFrame.TextRange.Text = norm(text);
  if (st) applyStyle(sh.TextFrame.TextRange, st);
  if (st && st.inset) applyInset(sh, st.inset);
  sh.Height = b.h;
  touch(sh);
  fitText(sh, (st && st.fit) || 'none', st && st.minSize);
  return sh;
}
function addShape(s, type, b, o) {
  s = slide(s);
  o = o || {};
  checkBox(b, 'addShape');
  const sh = s.Shapes.AddShape(type, b.l, b.t, b.w, b.h);
  if (o.fill !== undefined) {
    if (o.fill === null) sh.Fill.Visible = msoFalse;
    else { sh.Fill.Visible = msoTrue; sh.Fill.Solid(); sh.Fill.ForeColor.RGB = hex2rgb(o.fill); }
  }
  if (o.line !== undefined) {
    if (o.line === null) sh.Line.Visible = msoFalse;
    else border(sh, o.line);
  }
  if (o.text !== undefined) {
    sh.TextFrame.TextRange.Text = norm(o.text);
    applyStyle(sh.TextFrame.TextRange, Object.assign({ color: '#262626' }, o.style || {}));
    if (o.style && o.style.inset) applyInset(sh, o.style.inset);
  }
  touch(sh);
  return sh;
}
function clamp(sh) {
  const W = SLIDE_W(), H = SLIDE_H();
  if (sh.Width > W || sh.Height > H) {
    const k = Math.min(W / sh.Width, H / sh.Height);
    sh.LockAspectRatio = msoTrue;
    sh.Width = sh.Width * k;
  }
  if (sh.Left < 0) sh.Left = 0;
  if (sh.Top < 0) sh.Top = 0;
  if (sh.Left + sh.Width > W) sh.Left = W - sh.Width;
  if (sh.Top + sh.Height > H) sh.Top = H - sh.Height;
}
/* ---------- 图片处理 ---------- */
function crop(sh, c) {
  sh = shape(sh);
  const pf = sh.PictureFormat;
  if (c.l !== undefined) pf.CropLeft = c.l;
  if (c.t !== undefined) pf.CropTop = c.t;
  if (c.r !== undefined) pf.CropRight = c.r;
  if (c.b !== undefined) pf.CropBottom = c.b;
  return { id: sh.Id, box: box(sh) };
}
function border(sh, o) {
  sh = shape(sh);
  o = o || {};
  const ln = sh.Line;
  if (o.visible === false) { ln.Visible = msoFalse; return { id: sh.Id }; }
  ln.Visible = msoTrue;
  if (o.color !== undefined) ln.ForeColor.RGB = hex2rgb(o.color);
  if (o.weight !== undefined) ln.Weight = o.weight;
  return { id: sh.Id };
}
function roundCorner(sh) {
  sh = shape(sh);
  sh.AutoShapeType = msoShapeRoundedRectangle;
  return { id: sh.Id };
}
const GRAD_STYLE = { horizontal: 1, vertical: 2, diagonal_up: 3, diagonal_down: 4 };
const DASH_STYLE = { solid: 1, square_dot: 2, round_dot: 3, dash: 4, dash_dot: 5, long_dash: 7, long_dash_dot: 8, long_dash_dot_dot: 9 };
const ARROW_STYLE = { none: 1, triangle: 2, open: 3, stealth: 4, diamond: 5, oval: 6 };
const CONN_TYPE = { straight: 1, elbow: 2, curve: 3 };
function applyFillFormat(f, spec) {
  if (spec.kind === 'none') {
    f.Visible = msoFalse;
    return;
  }
  f.Visible = msoTrue;
  if (spec.kind === 'solid') {
    f.Solid();
    f.ForeColor.RGB = hex2rgb(spec.color);
    if (spec.transparency !== undefined) f.Transparency = spec.transparency;
  } else if (spec.kind === 'gradient') {
    const st = GRAD_STYLE[spec.style || 'horizontal'];
    if (st === undefined) fail('未知渐变方向：' + spec.style);
    f.TwoColorGradient(st, spec.variant || 1);
    f.ForeColor.RGB = hex2rgb(spec.from);
    f.BackColor.RGB = hex2rgb(spec.to);
  } else if (spec.kind === 'picture') {
    f.UserPicture(spec.src);
  } else {
    fail('未知填充类型：' + spec.kind);
  }
}
function shapeFill(sh, spec) {
  sh = shape(sh);
  applyFillFormat(sh.Fill, spec);
  touch(sh);
  return { id: sh.Id };
}
function applyLineStyle(ln, o) {
  o = o || {};
  ln.Visible = msoTrue;
  if (o.color !== undefined) ln.ForeColor.RGB = hex2rgb(o.color);
  if (o.weight !== undefined) ln.Weight = o.weight;
  if (o.dash !== undefined) {
    const d = DASH_STYLE[o.dash];
    if (d === undefined) fail('未知线型：' + o.dash);
    ln.DashStyle = d;
  }
  if (o.beginArrow !== undefined) {
    const a = ARROW_STYLE[o.beginArrow];
    if (a === undefined) fail('未知起点箭头样式：' + o.beginArrow);
    ln.BeginArrowheadStyle = a;
  }
  if (o.endArrow !== undefined) {
    const a = ARROW_STYLE[o.endArrow];
    if (a === undefined) fail('未知终点箭头样式：' + o.endArrow);
    ln.EndArrowheadStyle = a;
  }
}
function renameShape(sh, name) {
  sh = shape(sh);
  sh.Name = String(name);
  return { id: sh.Id, name: sh.Name };
}
function rotateShape(sh, angle) {
  sh = shape(sh);
  const l = sh.Left, t = sh.Top;
  sh.Rotation = angle;
  sh.Left = l;
  sh.Top = t;
  touch(sh);
  return { id: sh.Id, rot: round(sh.Rotation) };
}
function dupShape(sh, dst, o) {
  o = o || {};
  sh = shape(sh);
  const srcSlide = slideOfShape(sh);
  const targetSlide = dst ? slide(dst) : srcSlide;
  if (!targetSlide) fail('找不到复制的目标页');
  const b0 = box(sh);
  const sameSlide = srcSlide && srcSlide.SlideID === targetSlide.SlideID;
  sh.Copy();
  const pasted = targetSlide.Shapes.Paste();
  const copy = pasted && pasted.Item ? pasted.Item(1) : pasted;
  if (!copy || !isNum(copy.Id)) fail('复制形状失败：剪贴板粘贴未返回新形状');
  const dx = o.offset ? o.offset[0] : (sameSlide ? 16 : 0);
  const dy = o.offset ? o.offset[1] : (sameSlide ? 16 : 0);
  copy.Left = b0.l + dx;
  copy.Top = b0.t + dy;
  if (o.name !== undefined) copy.Name = String(o.name);
  touch(copy);
  return copy;
}
function groupShapes(ref, list, o) {
  o = o || {};
  const s = slide(ref);
  const ids = arr(list).map((x) => shape(x).Id);
  if (ids.length < 2) fail('group 至少需要 2 个形状');
  const indices = [];
  const all = s.Shapes;
  for (let i = 1; i <= all.Count; i++) {
    if (ids.indexOf(all.Item(i).Id) >= 0) indices.push(i);
  }
  if (indices.length !== ids.length) fail('group 要求全部形状均为本页的顶层形状');
  const g = all.Range(indices).Group();
  if (o.name !== undefined) g.Name = String(o.name);
  touch(g);
  return g;
}
function ungroupShape(sh) {
  sh = shape(sh);
  if (sh.Type !== msoGroup) fail('形状 id=' + sh.Id + ' 不是组合，无法取消组合');
  const rng = sh.Ungroup();
  const out = [];
  if (rng && isNum(rng.Count)) {
    for (let i = 1; i <= rng.Count; i++) {
      const it = rng.Item(i);
      touch(it);
      out.push(info(it, { text: true }));
    }
  }
  return out;
}
function addLine(ref, p1, p2, o) {
  o = o || {};
  const s = slide(ref);
  const ln = s.Shapes.AddLine(p1[0], p1[1], p2[0], p2[1]);
  applyLineStyle(ln.Line, o);
  if (o.name !== undefined) ln.Name = String(o.name);
  touch(ln);
  return ln;
}
function autoConnSites(a, b) {
  const acx = a.l + a.w / 2, acy = a.t + a.h / 2;
  const bcx = b.l + b.w / 2, bcy = b.t + b.h / 2;
  const dx = bcx - acx, dy = bcy - acy;
  if (Math.abs(dx) >= Math.abs(dy)) return dx >= 0 ? [4, 2] : [2, 4];
  return dy >= 0 ? [3, 1] : [1, 3];
}
function addConnector(ref, src, dst, o) {
  o = o || {};
  const s = slide(ref);
  const a = shape(src), b = shape(dst);
  const ct = CONN_TYPE[o.kind || 'elbow'];
  if (ct === undefined) fail('连接符类型须为 straight/elbow/curve：' + o.kind);
  const cx = s.Shapes.AddConnector(ct, 0, 0, 100, 100);
  const sites = autoConnSites(box(a), box(b));
  const s1 = o.srcSite !== undefined ? o.srcSite : sites[0];
  const s2 = o.dstSite !== undefined ? o.dstSite : sites[1];
  cx.ConnectorFormat.BeginConnect(a, s1);
  cx.ConnectorFormat.EndConnect(b, s2);
  if (o.reroute === true || (o.reroute === undefined && o.srcSite === undefined && o.dstSite === undefined)) {
    try { cx.RerouteConnections(); } catch (e) { /* 忽略重路由异常 */ }
  }
  applyLineStyle(cx.Line, o);
  if (o.name !== undefined) cx.Name = String(o.name);
  touch(cx);
  return cx;
}
function replaceColor(target, oldHex, newHex, scope) {
  const oldVal = hex2rgb(oldHex), newVal = hex2rgb(newHex);
  const want = {};
  (scope === 'all' || !scope ? ['fill', 'text', 'line', 'background'] : arr(scope)).forEach((k) => { want[k] = true; });
  let count = 0;
  if (want.background) {
    const bgSlides = target === 'all' || target === undefined ? slides('all')
      : arr(target).filter((t) => isSlide(t) || isNum(t) || (isObj(t) && (isNum(t.id) || isNum(t.index)) && !isNum(t.Id))).map(slide);
    bgSlides.forEach((s) => {
      try {
        if (!on(s.FollowMasterBackground)) {
          const bf = s.Background.Fill;
          if (bf.Type === 1 && Number(bf.ForeColor.RGB) === oldVal) { bf.ForeColor.RGB = newVal; count++; }
        }
      } catch (e) { /* 跳过无纯色背景 */ }
    });
  }
  const walk = (sh) => {
    if (sh.Type === msoGroup) {
      const g = sh.GroupItems;
      for (let i = 1; i <= g.Count; i++) walk(g.Item(i));
      return;
    }
    if (isTable(sh)) {
      const t = sh.Table;
      for (let r = 1; r <= t.Rows.Count; r++) {
        for (let c = 1; c <= t.Columns.Count; c++) walk(t.Cell(r, c).Shape);
      }
      return;
    }
    if (want.fill) {
      try {
        const f = sh.Fill;
        if (on(f.Visible) && f.Type === 1 && Number(f.ForeColor.RGB) === oldVal) { f.ForeColor.RGB = newVal; count++; }
      } catch (e) { /* 跳过 */ }
    }
    if (want.line) {
      try {
        const ln = sh.Line;
        if (on(ln.Visible) && Number(ln.ForeColor.RGB) === oldVal) { ln.ForeColor.RGB = newVal; count++; }
      } catch (e) { /* 跳过 */ }
    }
    if (want.text && hasText(sh)) {
      try {
        const tr = sh.TextFrame.TextRange;
        if (String(tr.Text || '').length) {
          const rn = tr.Runs().Count;
          if (rn > 0 && rn <= 240) {
            for (let i = 1; i <= rn; i++) {
              const r = tr.Runs(i);
              try { if (Number(r.Font.Color.RGB) === oldVal) { r.Font.Color.RGB = newVal; count++; } } catch (e) { /* 跳过 */ }
            }
          } else if (Number(tr.Font.Color.RGB) === oldVal) {
            tr.Font.Color.RGB = newVal; count++;
          }
        }
      } catch (e) { /* 跳过 */ }
    }
  };
  targetShapes(target).forEach(walk);
  return { count: count };
}
function uniform(list, o) {
  o = o || {};
  list = arr(list).map((x) => shape(x));
  const ref = box(list[0]);
  const w = o.w === undefined ? ref.w : o.w, h = o.h === undefined ? ref.h : o.h;
  list.forEach((sh) => {
    const b = box(sh);
    const cx = b.l + b.w / 2, cy = b.t + b.h / 2;
    sh.LockAspectRatio = msoFalse;
    if (o.fit === 'stretch') { sh.Width = w; sh.Height = h; }
    else { const k = Math.min(w / b.w, h / b.h); sh.Width = b.w * k; sh.Height = b.h * k; }
    sh.Left = cx - sh.Width / 2; sh.Top = cy - sh.Height / 2;
    sh.LockAspectRatio = msoTrue;
    clamp(sh);
    touch(sh);
  });
  return { ids: list.map((s) => s.Id), boxes: list.map(box) };
}

/* ---------- 插入图片：模型只写本地路径或链接。站内短链交给引擎直接取；其余来源由执行器在发送前
   上传换成站内短链，放在 __IMG.ok 里（失败原因在 __IMG.err），这里按原字符串查表。
   AddPicture 的宽高一律传 -1（原尺寸），尺寸插入后再改：实测传具体数值时引擎会出错 ---------- */
function insertPic(s, src, label, l, t) {
  const r = { src: src, label: label || src };
  try { return s.Shapes.AddPicture(r.src, msoFalse, msoTrue, l, t, -1, -1); } catch (e) {
    const why = String((e && e.message) || e).split('\n').pop().trim();
    /* [LX_PIC] 标记交给 Python 判断：引擎插图会暂时失败一段时间，按间隔重试 */
    fail('[LX_PIC] 文档引擎没能插入这张图片：' + r.label + '（' + why + '）');
  }
}
const ALIGN_X = { left: 0, center: 0.5, right: 1 };
const ALIGN_Y = { top: 0, middle: 0.5, bottom: 1 };
/* 按原尺寸插入后再定尺寸：contain 等比放进区域，cover 等比铺满并裁掉多余部分，stretch 拉伸 */
function fitPicture(sh, b, o) {
  const mode = o.fit === undefined ? 'contain' : o.fit;
  if (['contain', 'cover', 'stretch'].indexOf(mode) < 0) fail('图片的 fit 须为 contain、cover 或 stretch：' + mode);
  const ax = ALIGN_X[o.align === undefined ? 'center' : o.align], ay = ALIGN_Y[o.valign === undefined ? 'middle' : o.valign];
  if (ax === undefined || ay === undefined) fail('图片的 align 须为 left/center/right，valign 须为 top/middle/bottom');
  const w0 = sh.Width, h0 = sh.Height;
  const res = {};
  sh.LockAspectRatio = msoFalse;
  if (mode === 'stretch') { sh.Width = b.w; sh.Height = b.h; }
  else if (mode === 'contain') {
    let k = Math.min(b.w / w0, b.h / h0);
    if (o.upscale === false) k = Math.min(1, k);
    sh.Width = w0 * k; sh.Height = h0 * k;
    res.scale = round(k);
  } else {
    /* 裁剪量按原尺寸计：先在 1:1 时裁掉多出的部分，再缩放到区域大小；align/valign 决定保留哪一侧 */
    const k = Math.max(b.w / w0, b.h / h0);
    const cx = w0 - b.w / k, cy = h0 - b.h / k;
    const pf = sh.PictureFormat;
    if (cx > 0.5) { pf.CropLeft = cx * ax; pf.CropRight = cx * (1 - ax); }
    if (cy > 0.5) { pf.CropTop = cy * ay; pf.CropBottom = cy * (1 - ay); }
    sh.Width = b.w; sh.Height = b.h;
    res.scale = round(k);
    res.crop = { l: round(cx * ax), r: round(cx * (1 - ax)), t: round(cy * ay), b: round(cy * (1 - ay)) };
  }
  sh.LockAspectRatio = msoTrue;
  sh.Left = b.l + (b.w - sh.Width) * ax;
  sh.Top = b.t + (b.h - sh.Height) * ay;
  return res;
}
function addPicture(ref, src, b, o) {
  o = o || {};
  const s = slide(ref);
  if (b !== undefined && b !== null) checkBox(b, 'addPicture');
  const sh = insertPic(s, src, o.label, b ? b.l : 0, b ? b.t : 0);
  /* 省略 box 时放在本页安全区中央，保持原尺寸，放不下才等比缩小 */
  const fit = b ? fitPicture(sh, b, o) : fitPicture(sh, area(s), Object.assign({ upscale: false }, o, { fit: 'contain' }));
  if (o.name) sh.Name = o.name;
  touch(sh);
  return sh;
}
/* 换图：新图占用旧图的位置、层级、名称和动画，默认 cover 铺满原图框 */
function replacePicture(old, src, o) {
  o = o || {};
  old = shape(old);
  const s = slideOfShape(old);
  if (!s) fail('找不到形状 id=' + old.Id + ' 所在的页');
  const b = box(old);
  const name = old.Name;
  const sh = insertPic(s, src, o.label, b.l, b.t);
  const fit = fitPicture(sh, b, Object.assign({ fit: 'cover' }, o));
  /* 层级：后移到紧贴旧图之上，删掉旧图后正好占用它的位置 */
  for (let guard = 0; guard < 500 && sh.ZOrderPosition > old.ZOrderPosition + 1; guard++) sh.ZOrder(ORDER.backward);
  /* 动画：在旧图每条动画前插入同样的动画，删掉旧图后序号不变 */
  const fx = effectsOf(s).filter((e) => e.shape === old.Id);
  fx.forEach((e, j) => {
    const opt = { exit: e.kind === 'exit', trigger: e.trigger === 'shape' ? 'click' : e.trigger, at: e.i + j };
    if (e.duration !== undefined) opt.duration = e.duration;
    if (e.delay) opt.delay = e.delay;
    if (e.repeat) opt.repeat = e.repeat;
    if (isNum(ANIM_DIR[e.direction])) opt.direction = e.direction;
    animAdd(sh, e.effectId, opt);
  });
  old.Delete();
  sh.Name = name;
  touch(sh);
  return sh;
}
