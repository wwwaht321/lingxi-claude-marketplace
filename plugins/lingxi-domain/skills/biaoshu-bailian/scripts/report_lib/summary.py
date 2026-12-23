"""Factual summaries based only on fields returned for this report."""
from datetime import datetime, timezone, timedelta
import math
import re

from .common import _clean_text, _group_rows, _risk_bucket, _RISK_LABEL, _pct, _DUP_RISK_LABEL


def deadline_note(value):
    # A date without a time is only considered past on the following day.
    m = re.fullmatch(r'(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})日?\s*(?:(上午|下午)?\s*(\d{1,2})[:：](\d{2})(?:[:：](\d{2}))?)?\s*(?:[（(]?北京时间[）)]?)?',value)
    if not m:
        return '请按招标文件和最新澄清公告核实截止时间。'
    y,mo,d,period,h,mi,s=m.groups()
    clock=timezone(timedelta(hours=8))
    try:
        hour=int(h or 23)
        if period:
            if not 1 <= hour <= 12:
                raise ValueError
            hour=hour%12+(12 if period=='下午' else 0)
        deadline=datetime(int(y),int(mo),int(d),hour,int(mi or 59),int(s or (0 if h else 59)),tzinfo=clock)
    except ValueError:
        return '截止时间待核实。'
    if deadline < datetime.now(clock):
        return '按报告生成时的北京时间，文件所列递交截止时间已过。请核对延期或变更公告。'
    return '请以最新招标文件和澄清公告为准。'


def interpretation_overview(r, data, info, scores):
    fields={_clean_text(x.get('field_name')):_clean_text(x.get('field_value')) for x in info if isinstance(x,dict)}
    def first(*names):
        return next((fields[k] for k in names if fields.get(k)), '待核实')
    deadline=first('文件递交截止时间','投标截止时间','投标文件递交截止时间','响应文件递交截止时间','递交截止时间')
    r.h2('项目速览')
    r.facts([('采购单位',first('采购人','招标人','采购单位','招标单位','招标/采购人')),
             ('采购预算',first('预算金额','采购预算','项目预算','预算')),
             ('最高限价',first('最高限价','最高投标限价')),
             ('递交截止时间',deadline)])
    r.callout(deadline_note(deadline))
    checks=_group_rows(data.get('compliance'),['category'],'requirement_text')
    reds=_group_rows(data.get('disqualification'),['type','category'],'requirement_text')
    r.metrics([('资格及合标要求',sum(len(v) for _,v in checks) or '待核实','ok'),
               ('废标红线',sum(len(v) for _,v in reds) or '待核实','high'),
               ('评分细则',len(scores) or '待核实','tip')])
    if scores:
        r.h3('评分构成')
        try:
            points=[float(re.sub(r'\s*分$', '', str(x['score']))) for x in scores]
            total=sum(points)
            if not math.isfinite(total) or total<=0 or min(points)<0:
                raise ValueError
        except ValueError:
            r.p('部分分值不明确，请查阅评分细则并核对原文。')
        else:
            totals={}
            for rec,pt in zip(scores,points):
                key=rec['component']
                totals[key]=totals.get(key,0)+pt
            ordered=sorted(totals.items(),key=lambda x:-x[1])
            r.meters([(k,v/total) for k,v in ordered], include_word=False)
            r.table(['评分维度','分值','占比'],[(k,f'{v:g} 分',_pct(v/total)) for k,v in ordered],[52,24,24])
            r.p(f'按已列明的 {total:g} 分计算占比。涉及分包、可选项或另计权重时，请按原文分别核算。')
            r.h3('优先核对的高分项')
            for i in sorted(range(len(scores)),key=lambda i:-points[i])[:3]:
                row=scores[i]
                page=f"（第{row['page']}页）" if row['page'] else ''
                r.bullet(f"{row['item'] or row['component']}　{points[i]:g} 分{page}")
    if reds:
        r.h3('废标红线分类')
        r.table(['类别','数量'],[(name,len(rows)) for name,rows in reds],[80,20])
    absent=[label for key,label in [('key_requirements','关键要求'),('business_terms','商务条款'),('pricing','报价要求')] if not data.get(key)]
    if absent:
        r.p('、'.join(absent)+'未提供独立明细，需回查招标原文。')


def count(value):
    if type(value) is int and value>=0:
        return value
    if isinstance(value,str) and value.isdecimal() and len(value)<10:
        return int(value)
    return None


def review_overview(r,comp,summary,issues,sims,manual):
    groups=['high','review','tip']
    actual=[sum(_risk_bucket(x.get('risk_level'))==k for x in issues) for k in groups]
    reported=[count(summary.get(k+'_count')) for k in groups]
    consistent=all(n is None or n==a for n,a in zip(reported,actual))
    sem=summary.get("semantic_review") or {}
    phase=summary.get("conclusion_phase")
    state=sem.get("state") if isinstance(sem,dict) else None
    complete={'full','completed','complete','done'}
    partial = comp.get('partial_summary')
    ready = not isinstance(partial,dict) or partial.get('overview_ready') is not False
    valid=(ready and consistent and (phase in complete or state in complete) and
           all(s in complete or not s for s in (phase,state)) and summary.get("overview_ready") is not False
           and not comp.get('partial') and isinstance(comp.get('issues'),list)
           and sum(actual)==len(comp['issues']) and reported[0] is not None)
    numbers=[n if n is not None else a if a else None for n,a in zip(reported,actual)]
    if not valid:
        r.callout('检查结果待核实。'+('汇总数量与问题明细不一致，请重新获取完整报告。' if not consistent
                               else '检查尚未确认完整，仅展示已返回的内容。'))
    if all(n is not None for n in numbers) and consistent:
        r.risk_bar(*numbers)
    metrics=[(_RISK_LABEL[k],v if v is not None else '待核实',k) for k,v in zip(groups,numbers)]
    for key,label,items in [('similarity_count','多文件雷同',sims),('manual_unchecked_count','手动待确认',[m for m in manual if not m.get('is_checked')])]:
        n=count(summary.get(key))
        metrics.append((label,n if n is not None else len(items) or '待核实','ok'))
    r.metrics(metrics)
    if valid and summary.get('conclusion'):
        r.callout(_clean_text(summary['conclusion']))
    return valid


def actions(r,issues):
    if not issues:
        return
    r.h2('整改清单')
    r.p('优先核对高风险问题。勾选仅对本次阅读有效，可导出当前筛选结果。')
    r.html.append("""<div class="toolbar"><label>风险等级 <select id="riskFilter">
      <option value="">全部</option><option>高风险</option><option>待复核</option>
      <option>提示</option><option>其他</option></select></label>
      <button id="saveActions">导出整改清单 CSV</button></div><div id="actions">""")
    rows=[]
    for item in issues:
        level=_risk_bucket(item.get('risk_level'))
        rows.append((_RISK_LABEL[level],item.get('bid_filename') or '待核实',item.get('title') or item.get('description') or '待核实',
                     item.get('suggestion') or '对照原文核实'))
    r.table(['等级','投标文件','问题','修改建议'],rows,[14,18,25,33],checklist=True)
    r.html.append('</div>')


def pair_overview(r,pairs):
    if not pairs:
        return
    r.h3('文件组合优先核查顺序')
    values={}
    files={}
    rows=[]
    for p in pairs:
        a,b=p.get('file_a_name') or '文件A',p.get('file_b_name') or '文件B'
        for name in (a,b):
            files.setdefault(name,str(len(files)+1))
        label=_DUP_RISK_LABEL.get(p.get('risk_level'),'待核实')
        rate=_pct(p.get('combined_text_rate'))
        values[frozenset((a,b))]=rate
        rows.append((f'{a} ↔ {b}',label,rate))
    r.table(['文件组合','风险等级','综合重复率'],rows,[55,20,25])
    if 2 <= len(files)<=8 and len(values)==len(pairs) and all(len(k)==2 for k in values):
        r.h3('重复率对照矩阵')
        r.table(['文件',*files.values()],[[f'{i} {a}', *[values.get(frozenset((a,b)),'—') for b in files]] for a,i in files.items()],
                [3]+[1]*len(files))
    r.p('请结合原文区分招标文件的共同表述与投标人自行撰写的内容。横线表示无可比数据。')
