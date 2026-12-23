const SLIDE_W = () => pres.PageSetup.SlideWidth;
const SLIDE_H = () => pres.PageSetup.SlideHeight;
const EPS = 0.5;
const ANCHOR = 'LX_ANCHOR';
/* 语义占位符：title = 标题/居中标题/竖排标题；body = 正文/副标题/竖排正文/对象 */
const PLACEHOLDERS = { title: [1, 3, 5], body: [2, 4, 6, 7] };

function fail(msg) { throw new Error(msg); }
function touch(sh) { try { __t[sh.Id] = true; } catch (e) { /* 忽略 */ } return sh; }
function warn(x) { __w.push(String(x)); }
function round(v) { return Math.round(v * 100) / 100; }
function isNum(v) { return typeof v === 'number' && isFinite(v); }
function arr(v) { return Array.isArray(v) ? v : [v]; }
/* JSAPI 对象是代理，typeof 为 'function'；不存在的属性读回 undefined */
function isObj(o) { return o !== null && o !== undefined && (typeof o === 'object' || typeof o === 'function'); }

/* ---------- 颜色：'#RRGGBB' <-> BGR 整数（Color.RGB 为 BGR 顺序） ---------- */
function hex2rgb(hex) {
  const m = /^#?([0-9a-fA-F]{6})$/.exec(String(hex || ''));
  if (!m) fail('颜色须为 #RRGGBB：' + hex);
  const n = parseInt(m[1], 16);
  const r = (n >> 16) & 255, g = (n >> 8) & 255, b = n & 255;
  return r + g * 256 + b * 65536;
}
function rgb2hex(v) {
  if (!isNum(v) || v < 0) return null;
  const r = v & 255, g = (v >> 8) & 255, b = (v >> 16) & 255;
  return '#' + [r, g, b].map((x) => ('0' + x.toString(16)).slice(-2)).join('').toUpperCase();
}

/* ---------- 定位（D6：Slides.Item(name) 不可用） ---------- */
function isSlide(o) { return isObj(o) && isNum(o.SlideID); }
/* Windows/macOS 本地 SlideID 只保留低 24 位，按 ID 找普通页时补回内核的 0x09 标记。 */
function findSlideById(id) {
  const all = pres.Slides;
  const candidates = __isLocal && Number.isInteger(id) && id >= 0 && id <= 0x00FFFFFF
    ? [0x09000000 | id, id]
    : [id];
  for (const candidate of candidates) {
    try {
      const s = all.FindBySlideID(candidate);
      if (isSlide(s)) return s;
    } catch (e) { /* 某些宿主未命中会抛错，继续尝试其余候选 ID。 */ }
  }
  return null;
}
function slide(ref) {
  if (isSlide(ref)) return ref;
  if (isNum(ref)) {
    const n = pres.Slides.Count;
    if (ref < 1 || ref > n || Math.floor(ref) !== ref) fail('页序号越界：' + ref + '（共 ' + n + ' 页）');
    return pres.Slides.Item(ref);
  }
  if (ref && isNum(ref.id)) {
    const s = findSlideById(ref.id);
    if (s) return s;
    if (ref.tag === undefined) fail('找不到 SlideID=' + ref.id + ' 的页（可能已被删除）');
  }
  if (ref && isNum(ref.index)) return slide(ref.index);
  if (ref && ref.tag !== undefined && ref.tag !== null) {
    for (let i = 1; i <= pres.Slides.Count; i++) {
      const s = pres.Slides.Item(i);
      if (String(s.Tags.Item(ANCHOR) || '') === String(ref.tag)) return s;
    }
    fail('找不到标记为「' + ref.tag + '」的页');
  }
  fail('页引用须为序号、{id}、{tag} 或 Slide 对象：' + JSON.stringify(ref));
}
function slides(sel) {
  if (sel === undefined || sel === null || sel === 'all') {
    const out = [], all = pres.Slides, n = all.Count;
    for (let i = 1; i <= n; i++) out.push(all.Item(i));
    return out;
  }
  return arr(sel).map(slide);
}
function sref(s) { s = slide(s); return { index: s.SlideIndex, id: s.SlideID }; }
function tag(ref, name) {
  const s = slide(ref);
  s.Tags.Add(ANCHOR, String(name));
  return { index: s.SlideIndex, id: s.SlideID, tag: String(name) };
}

function shapeList(s, deep) {
  s = slide(s);
  const out = [];
  const walk = (sh) => {
    out.push(sh);
    if (deep && sh.Type === msoGroup) {
      const g = sh.GroupItems, m = g.Count;
      for (let i = 1; i <= m; i++) walk(g.Item(i));
    }
  };
  const all = s.Shapes, n = all.Count;
  for (let i = 1; i <= n; i++) walk(all.Item(i));
  return out;
}
function slideOfShape(sh) {
  let p = sh.Parent;
  for (let i = 0; i < 4 && p; i++) {
    if (isSlide(p)) return p;
    p = p.Parent;
  }
  return null;
}
function shape(s, key) {
  if (s === null || s === undefined) fail('形状不存在（可能已被删除，或查找没有命中）');
  if (key === undefined && isObj(s) && !isSlide(s) && isNum(s.Id)) return s;
  const list = shapeList(s, true);
  let hit = null;
  if (isNum(key)) hit = list.find((sh) => sh.Id === key);
  else if (typeof key === 'string') hit = list.find((sh) => sh.Name === key);
  else if (typeof key === 'function') hit = list.find(key);
  else if (isObj(key) && isNum(key.Id)) hit = key;
  if (!hit) fail('第 ' + slide(s).SlideIndex + ' 页找不到形状：' + (typeof key === 'function' ? '<fn>' : JSON.stringify(key)));
  return hit;
}

/* ---------- 文本区域遍历：普通形状、组合内部、表格单元格 ---------- */
function hasText(sh) {
  try { return sh.HasTextFrame === msoTrue || sh.HasTextFrame === true || sh.HasTextFrame === -1; } catch (e) { return false; }
}
function isTable(sh) {
  try { return sh.HasTable === msoTrue || sh.HasTable === -1 || sh.HasTable === true; } catch (e) { return false; }
}
function eachTextShape(sh, fn) {
  if (sh.Type === msoGroup) {
    const g = sh.GroupItems;
    for (let i = 1; i <= g.Count; i++) eachTextShape(g.Item(i), fn);
    return;
  }
  if (isTable(sh)) {
    const t = sh.Table;
    for (let r = 1; r <= t.Rows.Count; r++) {
      for (let c = 1; c <= t.Columns.Count; c++) fn(t.Cell(r, c).Shape, { table: sh, r: r, c: c });
    }
    return;
  }
  if (hasText(sh)) fn(sh, null);
}
function targetShapes(target) {
  if (target === 'all' || target === undefined) return slides('all').reduce((a, s) => a.concat(shapeList(s, false)), []);
  const out = [];
  arr(target).forEach((t) => {
    if (isSlide(t) || isNum(t) || (isObj(t) && (isNum(t.id) || isNum(t.index)) && !isNum(t.Id))) out.push.apply(out, shapeList(slide(t), false));
    else if (isObj(t) && isNum(t.Id)) out.push(t);
    else fail('目标须为形状、页引用、数组或 \'all\'：' + JSON.stringify(t));
  });
  return out;
}
