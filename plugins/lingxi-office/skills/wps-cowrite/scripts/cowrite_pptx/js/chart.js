/* ---------- 已有图表查询与样式编辑（注意：不支持新建图表与修改底层数据） ---------- */
const CHART_TYPES = {
  column: 51, column_stacked: 52, column_100: 53,
  bar: 57, bar_stacked: 58, bar_100: 59,
  line: 4, line_stacked: 63, line_markers: 65,
  pie: 5, doughnut: -4120,
  area: 1, area_stacked: 76,
  scatter: -4169, scatter_lines: 74, radar: -4151,
};
const CHART_TYPE_NAME = {};
Object.keys(CHART_TYPES).forEach((k) => { CHART_TYPE_NAME[CHART_TYPES[k]] = k; });
const LINE_CHART_IDS = [4, 63, 64, 65, 66, 67, -4169, 72, 73, 74, 75, -4151];
const LEGEND_POS = { bottom: -4107, top: -4160, left: -4131, right: -4152, corner: 2 };
const LEGEND_POS_NAME = {};
Object.keys(LEGEND_POS).forEach((k) => { LEGEND_POS_NAME[LEGEND_POS[k]] = k; });
const LABEL_POS = { center: -4108, above: 0, below: 1, left: -4131, right: -4152, outside_end: 2, inside_end: 3, inside_base: 4, best_fit: 5 };
const TREND_TYPES = { linear: -4132, exponential: 5, logarithmic: -4133, polynomial: 3, power: 4, moving_avg: 6 };

function chartOf(sh) {
  sh = shape(sh);
  let has = false;
  try { has = on(sh.HasChart); } catch (e) { has = false; }
  if (!has) fail('形状 id=' + sh.Id + ' 不是图表');
  return { sh: sh, ch: sh.Chart };
}
function readSeriesValues(se) {
  try {
    const v = se.Values;
    if (Array.isArray(v) && v.length) return v;
  } catch (e) { /* 回退标签读取 */ }
  const out = [];
  try {
    const pts = se.Points();
    for (let i = 1; i <= pts.Count; i++) {
      const pt = pts.Item(i);
      let had = false;
      try { had = on(pt.HasDataLabel); } catch (e) { had = false; }
      if (!had) pt.ApplyDataLabels();
      const raw = String(pt.DataLabel.Text || '');
      out.push(raw);
      if (!had) { try { pt.DataLabel.Delete(); } catch (e) { /* 忽略清理 */ } }
    }
  } catch (e) { return null; }
  return out.length ? out : null;
}
function chartInfo(sh, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  const ct = ch.ChartType;
  const out = { id: pair.sh.Id, chartType: CHART_TYPE_NAME[ct] || ct, chartTypeId: ct };
  try {
    out.hasTitle = on(ch.HasTitle);
    if (out.hasTitle) out.title = String(ch.ChartTitle.Text || '');
  } catch (e) { /* 无标题 */ }
  try {
    out.hasLegend = on(ch.HasLegend);
    if (out.hasLegend) {
      const lp = ch.Legend.Position;
      out.legendPosition = LEGEND_POS_NAME[lp] || lp;
    }
  } catch (e) { /* 无图例 */ }
  const series = [];
  try {
    const sc = ch.SeriesCollection();
    for (let i = 1; i <= sc.Count; i++) {
      const se = ch.SeriesCollection(i);
      const item = { index: i };
      try { item.name = String(se.Name || ''); } catch (e) { /* 无名 */ }
      try { item.trendlines = se.Trendlines().Count; } catch (e) { /* 无趋势线 */ }
      if (o.values !== false) {
        const vals = readSeriesValues(se);
        if (vals) item.values = vals;
      }
      series.push(item);
    }
  } catch (e) { /* 无法枚举系列 */ }
  out.series = series;
  const axes = [];
  [1, 2].forEach((axType) => {
    try {
      if (!on(ch.HasAxis(axType))) return;
      const ax = ch.Axes(axType);
      const a = { axis: axType === 1 ? 'category' : 'value' };
      try { a.hasTitle = on(ax.HasTitle); if (a.hasTitle) a.title = String(ax.AxisTitle.Text || ''); } catch (e) { /* 跳过 */ }
      if (axType === 2) {
        try { a.min = ax.MinimumScale; a.max = ax.MaximumScale; } catch (e) { /* 跳过 */ }
      }
      try { a.majorGridlines = on(ax.HasMajorGridlines); } catch (e) { /* 跳过 */ }
      axes.push(a);
    } catch (e) { /* 无此轴 */ }
  });
  if (axes.length) out.axes = axes;
  return out;
}
function chartSetType(sh, ct) {
  const pair = chartOf(sh), ch = pair.ch;
  const val = isNum(ct) ? ct : CHART_TYPES[ct];
  if (val === undefined) fail('未知图表类型：' + ct);
  ch.ChartType = val;
  touch(pair.sh);
  return { id: pair.sh.Id, chartType: CHART_TYPE_NAME[ch.ChartType] || ch.ChartType, chartTypeId: ch.ChartType };
}
function chartSetSeries(sh, index, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  const count = ch.SeriesCollection().Count;
  if (index < 1 || index > count) fail('系列序号越界：' + index + '（共 ' + count + ' 个系列）');
  const se = ch.SeriesCollection(index);
  const isLine = LINE_CHART_IDS.indexOf(ch.ChartType) >= 0;
  if (o.color !== undefined) {
    const rgb = hex2rgb(o.color);
    if (isLine) {
      se.Format.Line.Visible = msoTrue;
      se.Format.Line.ForeColor.RGB = rgb;
    } else {
      se.Format.Fill.Visible = msoTrue;
      se.Format.Fill.Solid();
      se.Format.Fill.ForeColor.RGB = rgb;
    }
  }
  if (o.fillColor !== undefined) {
    se.Format.Fill.Visible = msoTrue;
    se.Format.Fill.Solid();
    se.Format.Fill.ForeColor.RGB = hex2rgb(o.fillColor);
  }
  if (o.lineColor !== undefined || o.lineWeight !== undefined) {
    se.Format.Line.Visible = msoTrue;
    if (o.lineColor !== undefined) se.Format.Line.ForeColor.RGB = hex2rgb(o.lineColor);
    if (o.lineWeight !== undefined) se.Format.Line.Weight = o.lineWeight;
  }
  touch(pair.sh);
  return { id: pair.sh.Id, series: index };
}
function setChartFontColor(f, hex) {
  const rgb = hex2rgb(hex);
  if (isObj(f.Color)) f.Color.RGB = rgb;
  else f.Color = rgb;
}
function chartSetTitle(sh, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  if (o.visible === false || o.text === null) {
    ch.HasTitle = false;
    touch(pair.sh);
    return { id: pair.sh.Id, visible: false };
  }
  ch.HasTitle = true;
  if (o.text !== undefined) ch.ChartTitle.Text = String(o.text);
  const f = ch.ChartTitle.Font;
  if (o.font !== undefined) f.Name = o.font;
  if (o.size !== undefined) f.Size = o.size;
  if (o.bold !== undefined) f.Bold = o.bold ? msoTrue : msoFalse;
  if (o.color !== undefined) setChartFontColor(f, o.color);
  touch(pair.sh);
  return { id: pair.sh.Id, visible: true, title: String(ch.ChartTitle.Text || '') };
}
function chartSetLegend(sh, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  if (o.visible === false) {
    ch.HasLegend = false;
    touch(pair.sh);
    return { id: pair.sh.Id, visible: false };
  }
  if (o.visible === true || o.position !== undefined || o.size !== undefined) ch.HasLegend = true;
  if (o.position !== undefined) {
    const pos = LEGEND_POS[o.position];
    if (pos === undefined) fail('图例位置须为 bottom/top/left/right/corner：' + o.position);
    ch.Legend.Position = pos;
  }
  if (o.size !== undefined) ch.Legend.Font.Size = o.size;
  touch(pair.sh);
  return { id: pair.sh.Id, visible: on(ch.HasLegend) };
}
function chartSetAxis(sh, axis, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  const axType = axis === 'category' ? 1 : 2;
  const ax = ch.Axes(axType);
  if (o.title === null) {
    ax.HasTitle = false;
  } else if (o.title !== undefined) {
    ax.HasTitle = true;
    ax.AxisTitle.Text = String(o.title);
  }
  if (o.min === 'auto') ax.MinimumScaleIsAuto = true;
  else if (o.min !== undefined) ax.MinimumScale = o.min;
  if (o.max === 'auto') ax.MaximumScaleIsAuto = true;
  else if (o.max !== undefined) ax.MaximumScale = o.max;
  if (o.majorUnit === 'auto') ax.MajorUnitIsAuto = true;
  else if (o.majorUnit !== undefined) ax.MajorUnit = o.majorUnit;
  if (o.majorGridlines !== undefined) ax.HasMajorGridlines = !!o.majorGridlines;
  if (o.minorGridlines !== undefined) ax.HasMinorGridlines = !!o.minorGridlines;
  if (o.reverse !== undefined) ax.ReversePlotOrder = !!o.reverse;
  touch(pair.sh);
  return { id: pair.sh.Id, axis: axis };
}
function chartSetDataLabels(sh, seriesSel, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  const count = ch.SeriesCollection().Count;
  const idxs = seriesSel === 'all' ? Array.apply(null, Array(count)).map((_, k) => k + 1) : arr(seriesSel);
  idxs.forEach((idx) => {
    if (idx < 1 || idx > count) fail('系列序号越界：' + idx + '（共 ' + count + ' 个系列）');
    const se = ch.SeriesCollection(idx);
    const pts = se.Points();
    for (let i = 1; i <= pts.Count; i++) {
      const pt = pts.Item(i);
      if (o.visible === false) {
        try { pt.DataLabel.Delete(); } catch (e) { /* 本无标签 */ }
        continue;
      }
      pt.ApplyDataLabels();
      const dl = pt.DataLabel;
      const anyFlag = o.value !== undefined || o.category !== undefined || o.percentage !== undefined || o.seriesName !== undefined;
      if (anyFlag) {
        dl.ShowValue = !!o.value;
        dl.ShowCategoryName = !!o.category;
        dl.ShowPercentage = !!o.percentage;
        dl.ShowSeriesName = !!o.seriesName;
      }
      if (o.position !== undefined) {
        const p = LABEL_POS[o.position];
        if (p === undefined) fail('未知数据标签位置：' + o.position);
        dl.Position = p;
      }
      if (o.numberFormat !== undefined) dl.NumberFormat = String(o.numberFormat);
      if (o.size !== undefined) dl.Font.Size = o.size;
      if (o.bold !== undefined) dl.Font.Bold = o.bold ? msoTrue : msoFalse;
      if (o.color !== undefined) setChartFontColor(dl.Font, o.color);
    }
  });
  touch(pair.sh);
  return { id: pair.sh.Id, series: idxs };
}
function chartAddTrendline(sh, seriesIdx, o) {
  o = o || {};
  const pair = chartOf(sh), ch = pair.ch;
  const count = ch.SeriesCollection().Count;
  if (seriesIdx < 1 || seriesIdx > count) fail('系列序号越界：' + seriesIdx + '（共 ' + count + ' 个系列）');
  const tt = TREND_TYPES[o.kind || 'linear'];
  if (tt === undefined) fail('未知趋势线类型：' + o.kind);
  const se = ch.SeriesCollection(seriesIdx);
  const tl = se.Trendlines().Add(tt);
  if (o.order !== undefined) tl.Order = o.order;
  if (o.period !== undefined) tl.Period = o.period;
  if (o.name !== undefined) tl.Name = String(o.name);
  if (o.displayEquation !== undefined) tl.DisplayEquation = !!o.displayEquation;
  if (o.displayRSquared !== undefined) tl.DisplayRSquared = !!o.displayRSquared;
  touch(pair.sh);
  return { id: pair.sh.Id, series: seriesIdx, count: se.Trendlines().Count };
}
function chartClearTrendlines(sh, seriesSel) {
  const pair = chartOf(sh), ch = pair.ch;
  const count = ch.SeriesCollection().Count;
  const idxs = seriesSel === 'all' ? Array.apply(null, Array(count)).map((_, k) => k + 1) : arr(seriesSel);
  let removed = 0;
  idxs.forEach((idx) => {
    if (idx < 1 || idx > count) fail('系列序号越界：' + idx + '（共 ' + count + ' 个系列）');
    const tls = ch.SeriesCollection(idx).Trendlines();
    for (let i = tls.Count; i >= 1; i--) { tls.Item(i).Delete(); removed++; }
  });
  touch(pair.sh);
  return { id: pair.sh.Id, removed: removed };
}
