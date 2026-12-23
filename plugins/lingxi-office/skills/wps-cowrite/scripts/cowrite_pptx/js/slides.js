/* ---------- 页（D1：MoveTo 后移落在 to-1；D7：Duplicate 返回 SlideRange） ---------- */
function layouts() {
  const cl = pres.SlideMaster.CustomLayouts;
  const out = [];
  for (let i = 1; i <= cl.Count; i++) out.push({ index: i, name: cl.Item(i).Name });
  return out;
}
function findLayout(name) {
  const cl = pres.SlideMaster.CustomLayouts;
  for (let i = 1; i <= cl.Count; i++) if (cl.Item(i).Name === name) return cl.Item(i);
  fail('找不到版式「' + name + '」，可用：' + layouts().map((l) => l.name).join('、'));
}
function addSlide(at, layout) {
  const n = pres.Slides.Count;
  if (at === undefined || at === null || at === 'end') at = n + 1;
  if (!isNum(at) || at < 1 || at > n + 1) fail('插入位置须在 1..' + (n + 1) + '：' + at);
  let s;
  if (layout === undefined || layout === null) s = pres.Slides.Add(at, ppLayoutBlank);
  else if (isNum(layout)) s = pres.Slides.Add(at, layout);
  else if (typeof layout === 'string') s = pres.Slides.AddSlide(at, findLayout(layout));
  else s = pres.Slides.AddSlide(at, layout);
  return s;
}
function move(ref, to) {
  const s = slide(ref);
  const id = s.SlideID;
  const n = pres.Slides.Count;
  if (to === 'end') to = n;
  if (!isNum(to) || to < 1 || to > n) fail('目标位置须在 1..' + n + '：' + to);
  const cur = s.SlideIndex;
  if (to === cur) return sref(s);
  s.MoveTo(to > cur ? to + 1 : to);
  let now = slide({ id: id }).SlideIndex;
  if (now !== to) {
    slide({ id: id }).MoveTo(to);
    now = slide({ id: id }).SlideIndex;
  }
  if (now !== to) fail('移动页失败：期望第 ' + to + ' 页，实际第 ' + now + ' 页');
  return { index: now, id: id };
}
function dup(ref, to) {
  const s = slide(ref);
  const copy = s.Duplicate().Item(1);
  const id = copy.SlideID;
  if (to !== undefined && to !== null) move({ id: id }, to);
  return slide({ id: id });
}
function del(refs) {
  const ids = arr(refs).map((r) => slide(r).SlideID);
  ids.forEach((id) => slide({ id: id }).Delete());
  return { deleted: ids, count: pres.Slides.Count };
}

function clearAnimOn(s, only) {
  let n = 0;
  try {
    const seq = s.TimeLine.MainSequence;
    for (let i = seq.Count; i >= 1; i--) {
      const e = seq.Item(i);
      if (only === 'all' || on(e.Exit)) { e.Delete(); n++; }
    }
  } catch (e) { /* 无动画 */ }
  return n;
}
function clearAnim(sel, o) {
  o = o || {};
  const only = o.only === undefined ? 'exit' : o.only;
  if (only !== 'exit' && only !== 'all') fail('clearAnim 的 only 须为 exit 或 all');
  let n = 0;
  slides(sel).forEach((s) => { n += clearAnimOn(s, only); });
  return { removed: n };
}
/* 拆页：把一页上的形状分成几组，每组一页。原页保留第 1 组，其余组依次排在其后；未列出的形状每页都保留 */
function splitSlide(ref, groups, o) {
  o = o || {};
  const s = slide(ref);
  if (!Array.isArray(groups) || groups.length < 2 || !groups.every(Array.isArray)) fail('splitSlide 的 groups 须为至少 2 组形状，如 [[id1], [id2, id3]]');
  const anim = o.anim === undefined ? 'exit' : o.anim;
  if (['exit', 'all', 'keep'].indexOf(anim) < 0) fail('splitSlide 的 anim 须为 exit（去掉退场动画）、all（去掉全部动画）或 keep');
  const top = {};
  for (let i = 1; i <= s.Shapes.Count; i++) top[s.Shapes.Item(i).Id] = true;
  const owner = {};
  const sets = groups.map((g, gi) => g.map((k) => {
    const id = isObj(k) && isNum(k.Id) ? k.Id : shape(s, k).Id;
    if (!top[id]) fail('splitSlide 只能按顶层形状拆分，id=' + id + ' 在组合内部');
    if (owner[id] !== undefined) fail('形状 id=' + id + ' 同时出现在第 ' + (owner[id] + 1) + ' 组和第 ' + (gi + 1) + ' 组');
    owner[id] = gi;
    return id;
  }));
  const pages = [s];
  for (let i = sets.length - 1; i >= 1; i--) pages[i] = s.Duplicate().Item(1);
  let removed = 0;
  const out = pages.map((pg, gi) => {
    for (let j = pg.Shapes.Count; j >= 1; j--) {
      const sh = pg.Shapes.Item(j);
      if (owner[sh.Id] !== undefined && owner[sh.Id] !== gi) sh.Delete();
    }
    if (anim !== 'keep') removed += clearAnimOn(pg, anim);
    return { index: pg.SlideIndex, id: pg.SlideID, shapes: sets[gi] };
  });
  return { pages: out, animRemoved: removed, objs: out.map((p) => slide({ id: p.id })) };
}
function slideBg(ref) {
  const s = slide(ref);
  let follow = true;
  try { follow = on(s.FollowMasterBackground); } catch (e) { follow = true; }
  const rf = readFill(follow ? s.Master.Background.Fill : s.Background.Fill) || {};
  return Object.assign({ index: s.SlideIndex, id: s.SlideID, followMaster: follow }, rf);
}
function setSlideBg(sel, spec) {
  const list = slides(sel === undefined ? 'all' : sel);
  list.forEach((s) => {
    if (spec.kind === 'follow_master') {
      s.FollowMasterBackground = msoTrue;
    } else {
      s.FollowMasterBackground = msoFalse;
      applyFillFormat(s.Background.Fill, spec);
    }
  });
  return { count: list.length };
}
function setMasterBg(spec) {
  applyFillFormat(pres.SlideMaster.Background.Fill, spec);
  return { master: true };
}
