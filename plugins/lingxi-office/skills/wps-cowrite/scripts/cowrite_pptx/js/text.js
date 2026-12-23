/* ---------- 文本（D4：\n 不分段；D5：Replace 只替换首处且未命中抛错） ---------- */
function norm(t) { return arr(t).map((x) => String(x)).join('\r').replace(/\r\n|\n/g, '\r'); }
function overflow(sh) {
  try {
    if (!hasText(sh)) return 0;
    const tf = sh.TextFrame;
    const need = tf.TextRange.BoundHeight + tf.MarginTop + tf.MarginBottom;
    return need - sh.Height > 2 ? round(need - sh.Height) : 0;
  } catch (e) { return 0; }
}
/* 各 run 的字号；整段读 Font.Size 在字号混排时只返回首个 run 的值，不能用来判断是否统一 */
function runSizes(tr) {
  const out = [];
  let n = 0;
  try { n = tr.Runs().Count; } catch (e) { n = 0; }
  if (!n || n > 240) {
    const size = tr.Font.Size > 0 ? tr.Font.Size : tr.Characters(1, 1).Font.Size;
    return [{ r: tr, size: size }];
  }
  for (let i = 1; i <= n; i++) {
    const r = tr.Runs(i);
    const size = r.Font.Size;
    if (size > 0) out.push({ r: r, size: size });
  }
  return out;
}
function scaleRuns(runs, k, minSize) {
  runs.forEach((x) => { x.r.Font.Size = Math.max(minSize, Math.round(x.size * k * 2) / 2); });
}
function fitText(sh, mode, minSize) {
  let over = overflow(sh);
  if (!over || mode === 'none') {
    if (over) warn('形状 id=' + sh.Id + ' 文本溢出约 ' + over + 'pt');
    return over;
  }
  if (mode === 'grow') {
    const maxH = SLIDE_H() - sh.Top;
    sh.TextFrame.AutoSize = ppAutoSizeNone;
    sh.Height = Math.min(sh.Height + over, maxH);
  } else {
    /* 缩字：各 run 按同一比例缩小，标题与正文的字号层级不变 */
    minSize = isNum(minSize) ? minSize : 10;
    const tf = sh.TextFrame;
    const runs = runSizes(tf.TextRange);
    const avail = sh.Height - tf.MarginTop - tf.MarginBottom;
    const floor = runs.length ? minSize / Math.max.apply(null, runs.map((x) => x.size)) : 1;
    let k = Math.min(0.97, Math.sqrt(Math.max(avail, 1) / Math.max(tf.TextRange.BoundHeight, 1)));
    for (let i = 0; i < 14 && over; i++) {
      scaleRuns(runs, k, minSize);
      over = overflow(sh);
      if (k <= floor) break;
      k = Math.max(floor, k * 0.95);
    }
  }
  over = overflow(sh);
  if (over) warn('形状 id=' + sh.Id + ' 调整后仍溢出约 ' + over + 'pt');
  return over;
}
/* 保格式局部改写：裁剪公共前后缀后用「首字锚点 InsertAfter + Delete」，
   避免 TextRange.Text= / Replace 注入宋体或在清空整段时继承 endParaRPr；
   注意云端 InsertAfter 返回「锚点+新文本」，删除偏移须用 subNew.length */
function patchRange(tr, start, len, to, oldText) {
  const next = String(to);
  const prev = oldText !== undefined ? String(oldText) : (len > 0 ? String(tr.Characters(start, len).Text || '') : '');
  let pre = 0;
  let suf = 0;
  if (prev.length === len) {
    const lim = Math.min(len, next.length);
    while (pre < lim && prev.charCodeAt(pre) === next.charCodeAt(pre)) pre++;
    const rem = lim - pre;
    while (suf < rem && prev.charCodeAt(len - 1 - suf) === next.charCodeAt(next.length - 1 - suf)) suf++;
  }
  const subStart = start + pre;
  const subOld = len - pre - suf;
  const subNew = next.slice(pre, next.length - suf);
  if (!subOld && !subNew.length) return next.length;
  if (!subOld) {
    if (pre > 0) tr.Characters(subStart - 1, 1).InsertAfter(subNew);
    else tr.Characters(subStart, 1).InsertBefore(subNew);
    return next.length;
  }
  if (!subNew.length) {
    tr.Characters(subStart, subOld).Delete();
    return next.length;
  }
  tr.Characters(subStart, 1).InsertAfter(subNew);
  if (subOld > 1) tr.Characters(subStart + 1 + subNew.length, subOld - 1).Delete();
  tr.Characters(subStart, 1).Delete();
  return next.length;
}
/* 逐段保格式写入：未变段落跳过，变更段落走 patchRange，避免整框赋值抹平多段混排样式或注入宋体 */
function writeTextKeepFormat(tr, text) {
  const next = norm(text);
  const cur = String(tr.Text || '');
  if (cur === next) return;
  if (!cur.length || !next.length) {
    tr.Text = next;
    return;
  }
  const lines = next.split('\r');
  const oldN = tr.Paragraphs().Count;
  if (!oldN) {
    tr.Text = next;
    return;
  }
  const common = Math.min(oldN, lines.length);
  for (let i = 1; i <= common; i++) {
    const p = tr.Paragraphs(i);
    const raw = String(p.Text || '');
    const hasCr = raw.length > 0 && raw.charCodeAt(raw.length - 1) === 13;
    const body = hasCr ? raw.slice(0, -1) : raw;
    const want = lines[i - 1];
    if (body === want) continue;
    if (body.length > 0) {
      patchRange(tr, p.Start, body.length, want, body);
    } else if (want.length > 0) {
      if (hasCr) tr.Characters(p.Start, 1).InsertBefore(want);
      else p.InsertAfter(want);
    }
  }
  if (oldN > lines.length) {
    for (let i = oldN; i > lines.length; i--) {
      const dp = tr.Paragraphs(i);
      if (dp.Length > 0) dp.Delete();
    }
    const lastP = tr.Paragraphs(lines.length);
    const lastRaw = String(lastP.Text || '');
    if (lastRaw.length > 0 && lastRaw.charCodeAt(lastRaw.length - 1) === 13) {
      tr.Characters(lastP.Start + lastP.Length - 1, 1).Delete();
    }
  } else if (lines.length > oldN) {
    const tail = lines.slice(oldN).join('\r');
    tr.Paragraphs(oldN).InsertAfter('\r' + tail);
  }
}
function setText(sh, text, opts) {
  opts = opts || {};
  sh = shape(sh);
  if (!hasText(sh)) fail('形状 id=' + sh.Id + ' 不含文本框');
  writeTextKeepFormat(sh.TextFrame.TextRange, text);
  touch(sh);
  const over = fitText(sh, opts.fit || 'none', opts.minSize);
  return { id: sh.Id, overflow: over };
}
function bullets(sh, items, opts) {
  opts = opts || {};
  sh = shape(sh);
  const list = arr(items).map((it) => (isObj(it) ? it : { text: String(it) }));
  sh.TextFrame.TextRange.Text = list.map((it) => String(it.text).replace(/\r\n|\n/g, ' ')).join('\r');
  const ps = sh.TextFrame.TextRange.Paragraphs();
  const n = Math.min(ps.Count, list.length);
  for (let i = 1; i <= n; i++) {
    const p = sh.TextFrame.TextRange.Paragraphs(i);
    p.ParagraphFormat.Bullet.Visible = msoTrue;
    p.ParagraphFormat.Bullet.Type = opts.numbered ? ppBulletNumbered : ppBulletUnnumbered;
    const lv = list[i - 1].level || opts.level || 1;
    p.IndentLevel = lv;
    try {
      const pf2 = sh.TextFrame2.TextRange.Paragraphs(i).ParagraphFormat;
      pf2.LeftIndent = 18 * lv;
      pf2.FirstLineIndent = -18;
    } catch (e) { /* 部分形状不支持 TextFrame2，保留 IndentLevel */ }
  }
  return { id: sh.Id, paragraphs: n, overflow: fitText(sh, opts.fit || 'none', opts.minSize) };
}
function replaceIn(tr, from, to, matchCase) {
  const repl = norm(to);
  let count = 0;
  let after = 0;
  for (let guard = 0; guard < 2000; guard++) {
    let f = null;
    try { f = tr.Find(from, after, matchCase ? msoTrue : msoFalse); } catch (e) { f = null; }
    if (!f || !f.Length) break;
    const start = f.Start;
    const len = f.Length;
    const actual = matchCase ? from : String(f.Text || '');
    patchRange(tr, start, len, repl, actual);
    count++;
    after = start - 1 + repl.length;
  }
  return count;
}
function replace(target, from, to, opts) {
  opts = opts || {};
  if (!from) fail('replace 的查找文本不能为空');
  let count = 0;
  targetShapes(target).forEach((sh) => eachTextShape(sh, (tsh) => {
    const tr = tsh.TextFrame.TextRange;
    if (String(tr.Text).indexOf(from) < 0 && !(!opts.matchCase && String(tr.Text).toLowerCase().indexOf(String(from).toLowerCase()) >= 0)) return;
    count += replaceIn(tr, from, to, opts.matchCase);
  }));
  return { count: count };
}
function fill(target, map) {
  const out = {};
  Object.keys(map || {}).forEach((k) => { out[k] = replace(target, '{{' + k + '}}', String(map[k]), { matchCase: true }).count; });
  return out;
}

/* ---------- 样式（D2：LineRuleWithin setter 反转；D3：西文字体名不影响中文） ---------- */
const ALIGN = { left: ppAlignLeft, center: ppAlignCenter, right: ppAlignRight, justify: ppAlignJustify, distribute: ppAlignDistribute };
function setLineRule(pf, wantMultiple) {
  const want = wantMultiple ? -1 : 0;
  if (pf.LineRuleWithin === want) return;
  pf.LineRuleWithin = wantMultiple ? msoTrue : msoFalse;
  if (pf.LineRuleWithin !== want) pf.LineRuleWithin = wantMultiple ? msoFalse : msoTrue;
}
function applyStyle(tr, o) {
  const f = tr.Font;
  if (o.font !== undefined) {
    f.Name = o.font;
    if (o.eaFont === undefined) f.NameFarEast = o.font;
  }
  if (o.eaFont !== undefined) f.NameFarEast = o.eaFont;
  if (o.size !== undefined) f.Size = o.size;
  if (o.bold !== undefined) f.Bold = o.bold ? msoTrue : msoFalse;
  if (o.italic !== undefined) f.Italic = o.italic ? msoTrue : msoFalse;
  if (o.underline !== undefined) f.Underline = o.underline ? msoTrue : msoFalse;
  if (o.color !== undefined) f.Color.RGB = hex2rgb(o.color);
  const pf = tr.ParagraphFormat;
  if (o.align !== undefined) {
    if (ALIGN[o.align] === undefined) fail('align 须为 left/center/right/justify/distribute：' + o.align);
    pf.Alignment = ALIGN[o.align];
  }
  if (o.lineSpacing !== undefined) {
    const m = /^([\d.]+)\s*pt$/.exec(String(o.lineSpacing));
    if (m) { setLineRule(pf, false); pf.SpaceWithin = parseFloat(m[1]); }
    else if (isNum(o.lineSpacing)) { setLineRule(pf, true); pf.SpaceWithin = o.lineSpacing; }
    else fail('lineSpacing 须为倍数（如 1.5）或 \'20pt\'：' + o.lineSpacing);
  }
  if (o.spaceBefore !== undefined) pf.SpaceBefore = o.spaceBefore;
  if (o.spaceAfter !== undefined) pf.SpaceAfter = o.spaceAfter;
}
/* 文本框内边距：文字离框边的距离。默认左右 7.2、上下 3.6，各模板不一，混用时同一 l 的文字会错开 */
function applyInset(sh, v) {
  const tf = sh.TextFrame;
  if (v.l !== undefined) tf.MarginLeft = v.l;
  if (v.t !== undefined) tf.MarginTop = v.t;
  if (v.r !== undefined) tf.MarginRight = v.r;
  if (v.b !== undefined) tf.MarginBottom = v.b;
}
function style(target, o) {
  if (!o || typeof o !== 'object') fail('style 须传样式对象');
  let n = 0;
  targetShapes(target).forEach((sh) => eachTextShape(sh, (tsh) => {
    if (o.inset) applyInset(tsh, o.inset);
    const tr = tsh.TextFrame.TextRange;
    if (String(tr.Text).length) applyStyle(tr, o);
    else if (!o.inset) return;
    n++;
  }));
  return { ranges: n };
}
function stylePart(sh, sel, o) {
  sh = shape(sh);
  if (!hasText(sh)) fail('形状 id=' + sh.Id + ' 不含文本框，无法设置局部文字样式');
  if (o.inset) applyInset(sh, o.inset);
  const tr = sh.TextFrame.TextRange;
  const bases = [];
  if (sel.paragraphs && sel.paragraphs.length) {
    const pn = tr.Paragraphs().Count;
    sel.paragraphs.forEach((idx) => {
      if (idx < 1 || idx > pn) fail('段落号越界：' + idx + '（共 ' + pn + ' 段）');
      bases.push(tr.Paragraphs(idx));
    });
  } else {
    bases.push(tr);
  }
  const targets = [];
  if (sel.match !== undefined) {
    const needle = sel.matchCase ? String(sel.match) : String(sel.match).toLowerCase();
    const nlen = String(sel.match).length;
    bases.forEach((b) => {
      const raw = String(b.Text || '');
      const hay = sel.matchCase ? raw : raw.toLowerCase();
      const bStart = b.Start;
      const hits = [];
      let pos = 0;
      while (pos <= hay.length - nlen) {
        const idx = hay.indexOf(needle, pos);
        if (idx < 0) break;
        hits.push(tr.Characters(bStart + idx, nlen));
        pos = idx + nlen;
      }
      if (sel.occurrence === 'all' || sel.occurrence === undefined) {
        hits.forEach((h) => targets.push(h));
      } else {
        if (sel.occurrence < 1 || sel.occurrence > hits.length) fail('未找到第 ' + sel.occurrence + ' 处「' + sel.match + '」（共匹配 ' + hits.length + ' 处）');
        targets.push(hits[sel.occurrence - 1]);
      }
    });
    if (!targets.length) fail('形状 id=' + sh.Id + ' 中未找到「' + sel.match + '」');
  } else if (sel.range !== undefined) {
    const start = sel.range[0], len = sel.range[1];
    bases.forEach((b) => {
      const total = b.Length;
      if (start < 1 || start + len - 1 > total) fail('字符区间 (' + start + ', ' + len + ') 越界（共 ' + total + ' 字符）');
      targets.push(tr.Characters(b.Start + start - 1, len));
    });
  } else {
    bases.forEach((b) => targets.push(b));
  }
  const hasFontOrPara = Object.keys(o).some((k) => k !== 'inset');
  if (hasFontOrPara) targets.forEach((t) => applyStyle(t, o));
  touch(sh);
  return { id: sh.Id, ranges: targets.length };
}
function replaceFont(from, to) {
  pres.Fonts.Replace(from, to);
  return { from: from, to: to };
}
