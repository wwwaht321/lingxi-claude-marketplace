/* ---------- 动画（MainSequence；实测：AddEffect 返回值可读、MoveTo 位置准确、按段落添加会逐段生成效果；
   单击指定形状触发、三维效果在云端写入失败；AnimationSettings 是旧接口，不会写出时间线） ---------- */
/* 进入/退出 1～53、强调 54～82、媒体 83～85/150、动作路径 86～149 */
const EFFECT_EN = ('appear fly blinds box checkerboard circle crawl diamond dissolve fade flashOnce peek plus randomBars spiral split stretch strips '
  + 'swivel wedge wheel wipe zoom random boomerang bounce colorReveal credits easeIn float growAndTurn lightSpeed pinwheel riseUp swish thinLine '
  + 'unfold whip ascend centerRevolve fadedSwivel descend sling spinner stretchySqueeze zip arcUp fadedZoom glide expand flip shimmer fold '
  + 'changeFillColor changeFont changeFontColor changeFontSize changeFontStyle growShrink changeLineColor spin transparency boldFlash blast '
  + 'boldReveal brushOnColor brushOnUnderline colorBlend colorWave complementaryColor complementaryColor2 contrastingColor darken desaturate '
  + 'flashBulb flicker growWithColor lighten styleEmphasis teeter verticalGrow wave mediaPlay mediaPause mediaStop').split(' ');
const EFFECT_CN = ('出现 飞入 百叶窗 盒状 棋盘 圆形扩展 缓慢移入 菱形 溶解 淡化 闪烁一次 切入 十字形扩展 随机线条 螺旋飞入 劈裂 拉伸 阶梯状 旋转 楔入 轮子 擦除 缩放 随机效果 '
  + '回旋 弹跳 颜色打字机 字幕式 渐入 浮动 放大及旋转 光速 玩具风车 上升 挥鞭式 线形 展开 挥舞 上升2 中心旋转 渐变式回旋 下降 投掷 回旋2 伸缩 压缩 曲线向上 '
  + '渐变缩放 滑翔 展开2 翻转 闪烁 折叠 填充颜色 字体 字体颜色 字号 字形 放大/缩小 线条颜色 陀螺旋转 透明 加粗闪烁 爆炸 加粗展示 彩色底纹 下划线 彩色延伸 '
  + '彩色波浪 补色 补色2 对比色 加深 去饱和 闪烁灯泡 闪烁2 彩色放大 变淡 样式强调 跷跷板 垂直放大 波浪 播放 暂停 停止 '
  + '路径:圆形 路径:直角三角形 路径:菱形 路径:六边形 路径:五角星 路径:月牙 路径:正方形 路径:梯形 路径:心形 路径:八边形 路径:六角星 路径:足球 路径:等边三角形 '
  + '路径:平行四边形 路径:五边形 路径:四角星 路径:八角星 路径:泪滴 路径:尖角星 路径:弯曲正方形 路径:弯曲X 路径:垂直8字 路径:弯曲星 路径:环形 路径:锯齿 '
  + '路径:水平8字 路径:花生 路径:8字 路径:中子 路径:嗖嗖 路径:豆形 路径:十字形 路径:倒三角形 路径:倒正方形 路径:向左 路径:向右转 路径:弧形向下 路径:之字形 '
  + '路径:S曲线2 路径:正弦波 路径:弹跳向左 路径:向下 路径:向上转 路径:弧形向上 路径:心跳 路径:右螺旋 路径:波浪 路径:弯曲向左 路径:对角线向右下 路径:向右下转 '
  + '路径:弧形向左 路径:漏斗 路径:弹簧 路径:弹跳向右 路径:左螺旋 路径:对角线向右上 路径:向右上转 路径:弧形向右 路径:S曲线1 路径:衰减波 路径:弯曲向右 '
  + '路径:阶梯向下 路径:向上 路径:向右').split(' ');
const PATH_EN = { pathLeft: 120, pathRight: 149, pathUp: 148, pathDown: 127, pathArcUp: 129, pathArcDown: 122, pathArcLeft: 136, pathArcRight: 143,
  pathCircle: 86, pathDiagonalDownRight: 134, pathDiagonalUpRight: 141, pathTurnDown: 135, pathTurnUp: 128, pathTurnRight: 121, pathZigzag: 123,
  pathSineWave: 125, pathWave: 132, pathSpring: 138, pathStairsDown: 147, pathHeart: 94, pathSquare: 92 };
const EFFECT_ALIAS = { '淡出': 10, '缩放退出': 23, '放大缩小': 59, '陀螺旋': 61, '加粗': 65, '变色': 56 };
const ANIM_TRIGGER = { click: 1, with: 2, after: 3 };
const TRIGGER_NAME = { 1: 'click', 2: 'with', 3: 'after', 4: 'shape' };
const ANIM_DIR = { up: 1, right: 2, down: 3, left: 4, upLeft: 6, upRight: 7, downRight: 8, downLeft: 9, top: 10, bottom: 11, topLeft: 12,
  topRight: 13, bottomRight: 14, bottomLeft: 15, horizontal: 16, vertical: 17, across: 18, in: 19, out: 20, clockwise: 21, counterclockwise: 22,
  center: 28, inSlightly: 29, inCenter: 30, inBottom: 31, outSlightly: 32, outCenter: 33 };
const DIR_NAME = {};
Object.keys(ANIM_DIR).forEach((k) => { DIR_NAME[ANIM_DIR[k]] = k; });
const BY = { paragraph: 2, char: 1, word: 2 };

function effectName(id) {
  if (id >= 1 && id <= EFFECT_EN.length) return EFFECT_EN[id - 1];
  const p = Object.keys(PATH_EN).find((k) => PATH_EN[k] === id);
  return p || (id === 150 ? 'mediaPlayFromBookmark' : id);
}
function effectLabel(id) { return (id >= 1 && id <= EFFECT_CN.length ? EFFECT_CN[id - 1] : '').replace(/\d$/, ''); }
function effectKind(id, exit) {
  if (exit) return 'exit';
  if (id >= 1 && id <= 53) return 'entrance';
  if (id >= 54 && id <= 82) return 'emphasis';
  if (id >= 86 && id <= 149) return 'path';
  if ((id >= 83 && id <= 85) || id === 150) return 'media';
  return 'other';
}
function effectId(name) {
  if (isNum(name)) return name;
  const k = String(name || '');
  let i = EFFECT_EN.indexOf(k);
  if (i >= 0) return i + 1;
  if (PATH_EN[k] !== undefined) return PATH_EN[k];
  if (EFFECT_ALIAS[k] !== undefined) return EFFECT_ALIAS[k];
  i = EFFECT_CN.indexOf(k);
  if (i < 0) i = EFFECT_CN.indexOf('路径:' + k.replace(/^路径[:：]?/, ''));
  if (i >= 0) return i + 1;
  if (/^[A-Za-z0-9]+$/.test(k)) {
    /* 其余 MsoAnimEffect 常量按名称查找，如 'pathFunnel' → msoAnimEffectPathFunnel */
    let v;
    try { v = eval('msoAnimEffect' + k.charAt(0).toUpperCase() + k.slice(1)); } catch (e) { v = undefined; }
    if (isNum(v) && v > 0) return v;
  }
  fail('未知动画效果：' + name + '。可用英文名（如 fade、fly、wipe、zoom、growShrink、pathRight）、中文名（如 淡化、飞入、擦除）或 MsoAnimEffect 数值');
}
function dirValue(d) {
  if (isNum(d)) return d;
  if (ANIM_DIR[d] === undefined) fail('动画方向须为 ' + Object.keys(ANIM_DIR).join('/') + '：' + d);
  return ANIM_DIR[d];
}
function seqOf(s) { return slide(s).TimeLine.MainSequence; }
/* D18：页的时间线未初始化时，直接 AddEffect 会让引擎崩溃（InternalServerError）。
 * 先用旧接口在任一形状上触发一次时间线初始化，再清空这条临时效果，之后 AddEffect 才正常。 */
function readySeq(s, sh) {
  let q = s.TimeLine.MainSequence;
  if (q.Count > 0) return q;
  try { const a = sh.AnimationSettings; a.EntryEffect = 1793; a.Animate = -1; } catch (e) { /* 初始化失败时让后面的 AddEffect 报错 */ }
  q = s.TimeLine.MainSequence;
  while (q.Count > 0) { try { q.Item(q.Count).Delete(); } catch (e) { break; } }
  return s.TimeLine.MainSequence;
}
/* lite：只读推演放映帧要用的字段（形状、类别、触发方式、段落），诊断用 */
function effRead(e, i, lite) {
  const o = { i: i, shape: null };
  try { o.shape = e.Shape.Id; } catch (err) { o.shape = null; }
  let id = 0, ex = false;
  try { id = e.EffectType; } catch (err) { id = 0; }
  try { ex = on(e.Exit); } catch (err) { ex = false; }
  o.effect = effectName(id);
  o.effectId = id;
  o.label = effectLabel(id);
  o.kind = effectKind(id, ex);
  try { o.trigger = TRIGGER_NAME[e.Timing.TriggerType] || e.Timing.TriggerType; } catch (err) { o.trigger = 'click'; }
  if (lite) {
    try { const p = e.Paragraph; if (p > 0) o.paragraph = p; } catch (err) { /* 整体动画 */ }
    return o;
  }
  try { o.duration = round(e.Timing.Duration); } catch (err) { /* 无时长 */ }
  try { const d = e.Timing.TriggerDelayTime; if (d) o.delay = round(d); } catch (err) { /* 无延迟 */ }
  try { const n = e.Timing.RepeatCount; if (n > 1 || n === -1) o.repeat = n; } catch (err) { /* 不重复 */ }
  try { const p = e.Paragraph; if (p > 0) o.paragraph = p; } catch (err) { /* 整体动画 */ }
  try { const d = e.EffectParameters.Direction; if (d) o.direction = DIR_NAME[d] || d; } catch (err) { /* 无方向 */ }
  try { const u = e.EffectInformation.TextUnitEffect; if (u === 1) o.by = 'char'; else if (u === 2) o.by = 'word'; } catch (err) { /* 整段 */ }
  return o;
}
function effectsOf(s, lite) {
  const out = [];
  let q = null, n = 0;
  try { q = seqOf(s); n = q.Count; } catch (e) { n = 0; }
  for (let i = 1; i <= n; i++) out.push(effRead(q.Item(i), i, lite));
  return out;
}
/* 单击指定形状触发的动画（InteractiveSequences）：只读出目标形状，云端无法新建 */
function onDemand(s) {
  const ids = [];
  try {
    const qs = slide(s).TimeLine.InteractiveSequences;
    for (let i = 1; i <= qs.Count; i++) {
      const q = qs.Item(i);
      for (let j = 1; j <= q.Count; j++) {
        try { const id = q.Item(j).Shape.Id; if (ids.indexOf(id) < 0) ids.push(id); } catch (e) { /* 读不到目标 */ }
      }
    }
  } catch (e) { /* 无交互序列 */ }
  return ids;
}
function uniq(a) { return a.filter((x, i) => a.indexOf(x) === i); }
/* 按点击推演每一帧的可见形状。第 0 帧是放映开始、尚未点击时的画面 */
/* xs：调用方已读好的顶层形状快照（{sh, id, type}），省得再读一遍 */
function animFrames(s, list, xs) {
  s = slide(s);
  list = list || effectsOf(s);
  const extra = onDemand(s);
  if (!list.length && !extra.length) return null;
  const vis = {};
  const owner = {};
  const tops = xs || shapeList(s, false).map((sh) => ({ sh: sh, id: sh.Id, type: sh.Type }));
  tops.forEach((x) => { vis[x.id] = true; });
  /* 组合内部形状的效果归到所在的顶层组合 */
  tops.forEach((x) => {
    if (x.type !== msoGroup) return;
    const walk = (g) => {
      const items = g.GroupItems, n = items.Count;
      for (let i = 1; i <= n; i++) { const c = items.Item(i); owner[c.Id] = x.id; if (c.Type === msoGroup) walk(c); }
    };
    try { walk(x.sh); } catch (e) { /* 读不到组合内部 */ }
  });
  const top = (id) => (vis[id] !== undefined ? id : owner[id] !== undefined ? owner[id] : null);
  /* 形状一开始是否可见，看它第一条进入或退出效果：先进入的一开始隐藏。
     逐段进入时，没有进入效果的段落（如标题行）一开始就显示，整个形状按可见处理 */
  const first = {}, paras = {};
  list.forEach((e) => {
    const id = top(e.shape);
    if (id === null || (e.kind !== 'entrance' && e.kind !== 'exit')) return;
    if (first[id] === undefined) first[id] = e;
    if (e.kind === 'entrance' && e.paragraph) (paras[id] = paras[id] || {})[e.paragraph] = true;
  });
  Object.keys(first).forEach((id) => {
    if (first[id].kind !== 'entrance') return;
    if (first[id].paragraph) {
      let total = 0;
      try {
        const hit = tops.find((x) => x.id === Number(id));
        const tr = (hit ? hit.sh : shape(s, Number(id))).TextFrame.TextRange;
        const n = tr.Paragraphs().Count;
        for (let i = 1; i <= n; i++) if (String(tr.Paragraphs(i).Text).replace(/\s/g, '')) total++;
      } catch (e) { total = 0; }
      if (Object.keys(paras[id] || {}).length < total) return;
    }
    vis[id] = false;
  });
  extra.forEach((id) => { const t = top(id); if (t !== null && first[t] === undefined) vis[t] = false; });
  const frames = [];
  let cur = { step: 0, in: [], out: [], emphasis: [], moved: [] };
  const close = () => {
    const f = { step: cur.step, visible: Object.keys(vis).filter((k) => vis[k]).map(Number) };
    ['in', 'out', 'emphasis', 'moved'].forEach((k) => { if (cur[k].length) f[k] = uniq(cur[k]); });
    frames.push(f);
  };
  list.forEach((e) => {
    if (e.trigger === 'shape') return;
    if (e.trigger === 'click') { close(); cur = { step: cur.step + 1, in: [], out: [], emphasis: [], moved: [] }; }
    const id = top(e.shape);
    if (id === null) return;
    if (e.kind === 'entrance') { vis[id] = true; cur.in.push(id); }
    else if (e.kind === 'exit') { vis[id] = false; cur.out.push(id); }
    else if (e.kind === 'emphasis') cur.emphasis.push(id);
    else if (e.kind === 'path') cur.moved.push(id);
  });
  close();
  const out = { effects: list.length, steps: frames.length - 1, frames: frames };
  if (extra.length) out.onDemand = extra;
  return out;
}
function animList(sel) {
  return slides(sel).map((s) => {
    const list = effectsOf(s);
    const o = { index: s.SlideIndex, id: s.SlideID, effects: list, transition: transitionOf(s) };
    const f = animFrames(s, list);
    if (f) { o.steps = f.steps; if (f.onDemand) o.onDemand = f.onDemand; }
    return o;
  });
}
function applyAnim(e, o) {
  if (o.effect !== undefined) e.EffectType = effectId(o.effect);
  if (o.exit !== undefined) e.Exit = o.exit ? msoTrue : msoFalse;
  if (o.trigger !== undefined) {
    if (ANIM_TRIGGER[o.trigger] === undefined) fail('trigger 须为 click（单击时）、with（与上一动画同时）或 after（上一动画之后）；云端不支持单击指定形状触发');
    e.Timing.TriggerType = ANIM_TRIGGER[o.trigger];
  }
  if (o.duration !== undefined) e.Timing.Duration = o.duration;
  if (o.delay !== undefined) e.Timing.TriggerDelayTime = o.delay;
  if (o.repeat !== undefined) e.Timing.RepeatCount = o.repeat;
  if (o.direction !== undefined) e.EffectParameters.Direction = dirValue(o.direction);
  if (o.scale !== undefined) {
    const b = e.Behaviors.Item(1);
    const sx = isNum(o.scale) ? o.scale : o.scale.x, sy = isNum(o.scale) ? o.scale : o.scale.y;
    b.ScaleEffect.ByX = sx;
    b.ScaleEffect.ByY = sy;
  }
}
function animAdd(sh, effect, o) {
  o = o || {};
  sh = shape(sh);
  const s = slideOfShape(sh);
  if (!s) fail('找不到形状 id=' + sh.Id + ' 所在的页');
  const id = effectId(effect);
  if (id >= 151 && id <= 154) fail('云端不支持三维动画');
  const kind = effectKind(id, false);
  if (o.exit && kind !== 'entrance') fail('退出动画只能用进入类效果（1～53），' + effect + ' 是' + kind);
  const trig = o.trigger === undefined ? 'click' : o.trigger;
  if (ANIM_TRIGGER[trig] === undefined) fail('trigger 须为 click（单击时）、with（与上一动画同时）或 after（上一动画之后）；云端不支持单击指定形状触发');
  if (o.by !== undefined && BY[o.by] === undefined) fail('by 须为 paragraph（逐段）、word（逐词）或 char（逐字）');
  if (o.by !== undefined && !hasText(sh)) fail('形状 id=' + sh.Id + ' 没有文字，不能按 ' + o.by + ' 播放');
  const q = readySeq(s, sh);
  const n0 = q.Count;
  if (o.at !== undefined && (!isNum(o.at) || o.at < 1 || o.at > n0 + 1)) fail('at 须在 1..' + (n0 + 1) + '：' + o.at);
  const at = o.at === undefined ? -1 : o.at;
  q.AddEffect(sh, id, o.by === 'paragraph' ? BY.paragraph : 0, ANIM_TRIGGER[trig], at);
  const added = q.Count - n0;
  if (added < 1) fail('动画没有写入时间线：形状 id=' + sh.Id + '，效果 ' + effect);
  const from = at === -1 ? n0 + 1 : at;
  const rest = Object.assign({}, o);
  delete rest.trigger;
  for (let i = from; i < from + added; i++) {
    const e = q.Item(i);
    applyAnim(e, rest);
    /* 逐段播放时，第 2 段起按 paraTrigger 衔接（默认每段单击一次） */
    if (o.by === 'paragraph' && i > from && o.paraTrigger !== undefined) applyAnim(e, { trigger: o.paraTrigger });
  }
  if (o.by === 'char' || o.by === 'word') q.ConvertToTextUnitEffect(q.Item(from), BY[o.by]);
  return { slide: s.SlideIndex, at: from, count: added, effects: effectsOf(s).slice(from - 1, from - 1 + added) };
}
function pickEffects(s, sel) {
  const list = effectsOf(s);
  const n = list.length;
  let idx;
  if (sel === 'all' || sel === undefined) idx = list.map((e) => e.i);
  else if (sel === 'exit' || sel === 'entrance' || sel === 'emphasis' || sel === 'path') idx = list.filter((e) => e.kind === sel).map((e) => e.i);
  else if (isObj(sel) && sel.shape !== undefined) {
    const ids = arr(sel.shape).map((k) => (isObj(k) && isNum(k.Id) ? k.Id : isNum(k) ? k : shape(s, k).Id));
    idx = list.filter((e) => ids.indexOf(e.shape) >= 0).map((e) => e.i);
  } else idx = arr(sel);
  idx.forEach((i) => { if (!isNum(i) || i < 1 || i > n) fail('动画序号须在 1..' + n + '：' + i); });
  return uniq(idx).sort((a, b) => a - b);
}
function animSet(ref, sel, o) {
  const s = slide(ref);
  if (!o || typeof o !== 'object') fail('anim.set 须传修改项，如 { trigger: \'after\', duration: 0.5 }');
  const idx = pickEffects(s, sel);
  const q = seqOf(s);
  idx.forEach((i) => applyAnim(q.Item(i), o));
  return { slide: s.SlideIndex, changed: idx, effects: effectsOf(s).filter((e) => idx.indexOf(e.i) >= 0) };
}
function animDel(ref, sel) {
  const s = slide(ref);
  const idx = pickEffects(s, sel);
  const q = seqOf(s);
  for (let k = idx.length - 1; k >= 0; k--) q.Item(idx[k]).Delete();
  return { slide: s.SlideIndex, removed: idx.length, count: q.Count };
}
function animMove(ref, from, to) {
  const s = slide(ref);
  const q = seqOf(s);
  const n = q.Count;
  if (!isNum(from) || from < 1 || from > n) fail('动画序号须在 1..' + n + '：' + from);
  if (to === 'end') to = n;
  if (!isNum(to) || to < 1 || to > n) fail('目标位置须在 1..' + n + '：' + to);
  q.Item(from).MoveTo(to);
  return { slide: s.SlideIndex, effects: effectsOf(s) };
}
/* 按形状重排：同一形状的效果保持相对顺序，形状之间按 by 排序 */
function animSort(ref, by) {
  const s = slide(ref);
  const q = seqOf(s);
  const n = q.Count;
  if (n < 2) return { slide: s.SlideIndex, effects: effectsOf(s) };
  const pos = {};
  shapeList(s, false).forEach((sh) => { pos[sh.Id] = box(sh); });
  let key;
  if (Array.isArray(by)) {
    const ids = by.map((k) => (isObj(k) && isNum(k.Id) ? k.Id : isNum(k) ? k : shape(s, k).Id));
    key = (id) => { const i = ids.indexOf(id); return i < 0 ? 1e6 : i; };
  } else if (by === 'left') key = (id) => (pos[id] ? pos[id].l * 1e4 + pos[id].t : 1e9);
  else if (by === 'top' || by === 'reading' || by === undefined) key = (id) => (pos[id] ? Math.round(pos[id].t / 12) * 1e6 + pos[id].l : 1e12);
  else fail('anim.sort 的 by 须为 \'reading\'（从上到下、从左到右）、\'left\'（从左到右）或形状 id 数组');
  const refs = [];
  for (let i = 1; i <= n; i++) { const e = q.Item(i); let id = null; try { id = e.Shape.Id; } catch (err) { id = null; } refs.push({ e: e, id: id, i: i }); }
  const order = refs.slice().sort((a, b) => (key(a.id) - key(b.id)) || (a.i - b.i));
  order.forEach((x, k) => { if (x.e.Index !== k + 1) x.e.MoveTo(k + 1); });
  return { slide: s.SlideIndex, effects: effectsOf(s) };
}
/* 动画刷：把源形状的全部效果按原顺序追加到目标形状上 */
function animCopy(src, targets, o) {
  o = o || {};
  src = shape(src);
  const s = slideOfShape(src);
  const list = effectsOf(s).filter((e) => e.shape === src.Id);
  if (!list.length) fail('源形状 id=' + src.Id + ' 没有动画');
  const out = [];
  arr(targets).forEach((t, k) => {
    const sh = shape(isObj(t) && isNum(t.Id) ? t : shape(s, t));
    list.forEach((e, j) => {
      const opt = { exit: e.kind === 'exit', trigger: j === 0 && k > 0 && o.trigger ? o.trigger : e.trigger === 'shape' ? 'click' : e.trigger, duration: e.duration };
      if (e.delay) opt.delay = e.delay;
      if (e.repeat) opt.repeat = e.repeat;
      if (isNum(ANIM_DIR[e.direction])) opt.direction = e.direction;
      if (e.paragraph === undefined && e.by) opt.by = e.by;
      if (e.paragraph !== undefined) { if (e.paragraph > 1) return; opt.by = 'paragraph'; }
      out.push(animAdd(sh, e.effectId, opt).at);
    });
  });
  return { from: src.Id, added: out.length, effects: effectsOf(s) };
}

/* ---------- 切换效果 ---------- */
const TRANSITION = { none: 0, cut: 257, fade: 1793, fadeSmoothly: 3849, dissolve: 1537, random: 513, wipeLeft: 2817, wipeUp: 2818, wipeRight: 2819,
  wipeDown: 2820, pushLeft: 3853, pushUp: 3855, pushRight: 3854, pushDown: 3852, coverLeft: 1281, coverUp: 1282, coverRight: 1283, coverDown: 1284,
  uncoverLeft: 2049, uncoverRight: 2051, splitHorizontalOut: 3585, splitVerticalOut: 3587, boxIn: 3074, boxOut: 3073, zoomIn: 3345, zoomOut: 3347,
  blindsHorizontal: 769, blindsVertical: 770, checkerboard: 1025, wheel: 3857, flyFromLeft: 3329, cubeLeft: 3914, flipLeft: 3905, morph: 3954,
  reveal: 3894, honeycomb: 3898, curtains: 3938, vortex: 3863, ripple: 3867, gallery: 3880, ferrisWheel: 3899, flashbulb: 3909, shred: 3910,
  conveyor: 3882, pan: 3930, prestige: 3941, fracture: 3942, crush: 3943, pageCurl: 3948, airplane: 3950, origami: 3952 };
const TRANSITION_NAME = {};
Object.keys(TRANSITION).forEach((k) => { TRANSITION_NAME[TRANSITION[k]] = k; });
const SPEED = { slow: 1, medium: 2, fast: 3 };
function transitionOf(s) {
  const t = slide(s).SlideShowTransition;
  const o = {};
  try { const e = t.EntryEffect; o.effect = TRANSITION_NAME[e] || e; } catch (err) { o.effect = null; }
  if (o.effect === 'none' || o.effect === null) return o.effect === null ? null : { effect: 'none' };
  try { o.duration = round(t.Duration); } catch (err) { /* 无时长 */ }
  try { if (on(t.AdvanceOnTime)) o.advanceAfter = round(t.AdvanceTime); } catch (err) { /* 手动换片 */ }
  try { if (!on(t.AdvanceOnClick)) o.advanceOnClick = false; } catch (err) { /* 默认单击换片 */ }
  return o;
}
function transition(sel, o) {
  const list = slides(sel === undefined ? 'all' : sel);
  if (o === undefined) return list.map((s) => Object.assign({ index: s.SlideIndex, id: s.SlideID }, transitionOf(s) || {}));
  if (!o || typeof o !== 'object') fail('transition 的第二个参数须为对象，如 { effect: \'fade\', duration: 0.7 }');
  let fx;
  if (o.effect !== undefined) {
    fx = isNum(o.effect) ? o.effect : TRANSITION[o.effect];
    if (fx === undefined) fail('未知切换效果：' + o.effect + '。可用：' + Object.keys(TRANSITION).join('、'));
  }
  if (o.speed !== undefined && SPEED[o.speed] === undefined) fail('speed 须为 slow/medium/fast');
  list.forEach((s) => {
    const t = s.SlideShowTransition;
    if (fx !== undefined) t.EntryEffect = fx;
    if (o.speed !== undefined) t.Speed = SPEED[o.speed];
    if (o.duration !== undefined) t.Duration = o.duration;
    if (o.advanceAfter !== undefined) {
      if (o.advanceAfter === null || o.advanceAfter === false) t.AdvanceOnTime = msoFalse;
      else { t.AdvanceOnTime = msoTrue; t.AdvanceTime = o.advanceAfter; }
    }
    if (o.advanceOnClick !== undefined) t.AdvanceOnClick = o.advanceOnClick ? msoTrue : msoFalse;
  });
  return list.map((s) => Object.assign({ index: s.SlideIndex, id: s.SlideID }, transitionOf(s) || {}));
}

const FRAME_TAG = 'lx-frame-';
function dropTagged(prefix) {
  let n = 0;
  for (let i = pres.Slides.Count; i >= 1; i--) {
    const s = pres.Slides.Item(i);
    if (String(s.Tags.Item(ANCHOR) || '').indexOf(prefix) === 0) { s.Delete(); n++; }
  }
  return n;
}
/* 分帧截图：每一帧临时复制一页放到文末，只留这一帧可见的形状并去掉动画；截图后由 Python 侧再发一次请求删除 */
function frameSlides(sel, frames, token) {
  const list = slides(sel === undefined ? 'all' : sel);
  dropTagged(FRAME_TAG);
  token = token || (FRAME_TAG + Date.now());
  const made = [];
  list.forEach((s) => {
    const f = animFrames(s);
    if (!f) { made.push({ id: s.SlideID, src: s.SlideID, frame: null }); return; }
    let pick = f.frames.map((x, k) => k);
    if (Array.isArray(frames)) pick = frames.filter((k) => isNum(k) && k >= 0 && k < f.frames.length);
    if (pick.length > 30) { warn('第 ' + s.SlideIndex + ' 页共 ' + pick.length + ' 帧，只截前 30 帧；可用 frames=[0, 5, 9] 指定帧'); pick = pick.slice(0, 30); }
    pick.forEach((k) => {
      const keep = {};
      f.frames[k].visible.forEach((id) => { keep[id] = true; });
      const c = s.Duplicate().Item(1);
      c.Tags.Add(ANCHOR, token);
      for (let j = c.Shapes.Count; j >= 1; j--) { const sh = c.Shapes.Item(j); if (!keep[sh.Id]) sh.Delete(); }
      clearAnimOn(c, 'all');
      move({ id: c.SlideID }, 'end');
      made.push({ id: c.SlideID, src: s.SlideID, frame: k });
    });
  });
  const page = (id) => { const s = findSlideById(id); return s ? s.SlideIndex : null; };
  return { token: token, items: made.map((m) => ({ at: page(m.id), page: page(m.src), frame: m.frame })) };
}
