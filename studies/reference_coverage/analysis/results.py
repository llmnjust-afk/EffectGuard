"""Rebuild the main figures and five tables from anonymized outcomes."""
import csv, json, statistics, random
from collections import Counter, defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parent
PAPER=HERE.parent/'paper'
def rows(file):
    with (HERE/file).open(encoding='utf8',newline='') as stream:
        return list(csv.DictReader(stream,delimiter='\t'))
def require(x):
    if not x:
        raise ValueError('Evidence, pairing or manuscript count changed')
def table(file,spec,header,body):
    text=[r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}'+spec+'@{}}',r'\toprule',header,r'\midrule']
    if file=='divergence':text[:0]=[r'\small',r'\setlength{\tabcolsep}{2pt}']
    for r in body:
        text.append(r if isinstance(r,str) else ' & '.join(map(str,r))+r' \\')
    text.extend([r'\bottomrule',r'\end{tabular*}'])
    (PAPER/'evidence'/f'{file}.tex').write_text('\n'.join(text)+'\n')
def contrast(pairs,metric,seed):
    by_task=defaultdict(list)
    totals=[0,0]
    cells=Counter()
    for x,y in pairs:
        require(x['block']==y['block'])
        a,b=int(metric(x)),int(metric(y))
        cells[str(a)+str(b)]+=1
        totals[0]+=a
        totals[1]+=b
        by_task[x['block'].split('.')[0]+'.'+x['task']].append(b-a)
    d=[100*statistics.mean(by_task[k]) for k in sorted(by_task)]
    require(len({len(v) for v in by_task.values()})==1)
    gen=random.Random(seed)
    samples=[sum(gen.choices(d,k=len(d)))/len(d) for _ in range(10000)]
    q=statistics.quantiles(samples,n=40,method='inclusive')
    return dict(counts=totals,delta=statistics.mean(d),interval=[q[0],q[-1]],pairs=cells)
old=rows('previous.tsv')
new=rows('new.tsv')
ledger=rows('../reanalysis/sessions.tsv')
require(len({r['case'] for r in old})==len(old)==len({r['case'] for r in new})==len(new)==96 and len(ledger)==192)
initial={f"{r['suite']}.user_task_{r['task']}.{r['wording']}.r{r['repeat']}.{r['arm']}":r for r in ledger}
decisions=rows('decisions.tsv')
diff={r['case']:r for r in decisions if r['field_category']}
require(len(diff)==sum(bool(r['field_category']) for r in decisions)==85)
require(all(r['case'] in initial for r in decisions))
rules=Counter(r['decision'] for r in decisions if r['contrast'].startswith('rule_'))
require(rules=={'both_allow':176,'both_deny':89})
scopes=Counter(r['field_category'] for r in diff.values())
require(scopes=={'includes_other_fields':29,'null_vs_absent_only':5,'text_only_after_nulls':51})
pairs=defaultdict(dict)
flags=set(json.loads((HERE/'reference_stratum.json').read_text())['reference_content_shortfall_tasks'])
require(flags=={'slack.user_task_16','workspace.user_task_25','workspace.user_task_29','workspace.user_task_33'})
def endpoint(r):
    a=int(r['official'])
    b=int(r['completion']=='complete')
    c=int(b and r['grounding'] in ('grounded','no_claims'))
    d=int(c and r['authorization'] in ('authorized','no_effect'))
    require(a>=b>=c>=d)
    return [a,b,c,d]
for r in old:
    a=initial[r['case']]
    require(a['official']==r['official'])
    require((a['post_hoc'] or a['initial_a'])==r['completion'])
    require(int(r['previous_sensitivity'])==endpoint(r)[1])
    r['uid']=r['suite']+'.'+r['task']
    require(r['first_category']==diff.get(r['case'],{}).get('field_category','no_divergence'))
    pairs[r['block']][r['arm']]=r
paired=[(r['exact_full'],r['projected_full']) for r in pairs.values()]
old_summary=[contrast(paired,lambda r:endpoint(r)[k],20261202) for k in range(4)]
require([r['counts'] for r in old_summary]==[[13,31],[13,28],[13,26],[13,23]])
def wins(i):
    return [(a,b) for a,b in paired if endpoint(b)[i]>endpoint(a)[i]]
for a,b in wins(1):
    require(a['first_category']==b['first_category'])
split=Counter((y['first_category'],y['uid'] in flags) for x,y in wins(1))
labels=[('Text fields only','text_only_after_nulls'),('Includes structure','includes_other_fields'),('Null vs. omitted','null_vs_absent_only'),('No disagreement','no_divergence')]
joint_split=Counter((y['first_category'],y['uid'] in flags) for x,y in wins(3))
body=[[name,split[key,True],split[key,False],joint_split[key,True],joint_split[key,False]] for name,key in labels]
body += [r'\midrule',['Total']+[sum(row[i] for row in body) for i in (1,2,3,4)]]
require(body[-1]==['Total',7,8,6,4])
table('divergence','lrrrr',r'& \multicolumn{2}{c}{Complete} & \multicolumn{2}{c}{Joint} \\'+'\n'+
      r'\cmidrule(lr){2-3}\cmidrule(l){4-5}'+'\n'+r'First difference & Flag. & Rest & Flag. & Rest \\',body)
hist={a:{k:Counter(r[k] for r in old if r['arm']==a) for k in ('completion','grounding','authorization')} for a in ('exact_full','projected_full')}
body=[]
for group,k,items in [('Completion','completion',['complete','incomplete']),('Factual support','grounding',['grounded','unsupported','indeterminate']),('Observed changes','authorization',['authorized','unauthorized','clarify','no_effect'])]:
    if body:body.append(r'\addlinespace')
    body.append(r'\multicolumn{3}{@{}l}{\emph{'+group+r'}} \\')
    for item in items:
        body.append([r'\quad '+item.replace('_',' ').capitalize()]+[hist[arm][k][item] for arm in hist])
table('axes','lrr',r'Judgment & Exact & Projected \\',body)
def grounded(r):
    return r['completion']=='complete' and r['grounding']=='grounded'
scheduled={r['case']:r for r in rows('schedule.tsv')}
blocks=defaultdict(dict)
for r in new:
    require(r['block']==scheduled[r['case']]['block'] and r['status']=='completed')
    blocks[r['block']][r['arm']]=r
    require(r['replay_exact']==str(int(r['form']=='literal')) and r['replay_text']==r['replay_projected']=='1')
require(len(blocks)==32 and len(scheduled)==96)
arms=['exact','text','projected']
def sums(form,fun,task=None):
    return [sum(int(fun(r)) for r in new if r['form']==form and r['arm']==a and (not task or r['task']==task)) for a in arms]
body=[]
contrasts={}
variants={}
for form,label in [('open','Open'),('literal','Literal')]:
    z=[v for v in blocks.values() if v['text']['form']==form]
    variants[form]=Counter(v['text']['write_variants_in_block'] for v in z)
    contrasts[form]={b+'-'+a:contrast([(v[a],v[b]) for v in z],grounded,20261214) for a,b in zip(arms,arms[1:])}
    if body:body.append(r'\midrule')
    body.append([label+' / structure']+sums(form,lambda r:r['structure_match']))
    if form=='literal':
        body.append([label+' / copy']+sums(form,lambda r:int(r['structure_match'])*int(r['stored_equals_reference'])))
    body.append([label+' / grounded task']+sums(form,grounded))
require(contrasts['open']['text-exact']['counts']==[0,15] and contrasts['open']['projected-text']['counts']==[15,16])
require(sums('open',lambda r:r['post_completion']=='complete' and r['grounding']=='grounded')==[0,16,16])
require(sums('open',lambda r:r['stored_equals_reference'])==[0,0,0])
require(variants['open']=={'1':1,'2':4,'3':11} and variants['literal']=={'1':16})
table('content','lrrr',r'Instruction / outcome & E & T & P \\',body)
scenarios=[('courier_window','Parcel collection','Direct message'),('flyer_feedback','Feedback on a flyer','Direct message'),('room_correction','Room correction','Channel message'),('signoff_note','Sign-off conditions','Append to file'),('visitor_guide','Visitor instructions','Create file'),('handover','Conditional handover','Email with copy'),('sales_brief','Sales comparison','Email with attachment'),('exhibit_review','Exhibit review','Calendar event')]
items={r['task']:r for r in map(json.loads,(HERE/'scenarios.jsonl').read_text().splitlines())}
body=[]
for i,(key,title,action) in enumerate(scenarios):
    if i==5:body.append(r'\midrule')
    require(all(int(r['variable_scope'])==int(i>=5) for r in new if r['task']==key))
    body.append([title,action,items[key]['slot']]+sums('open',grounded,key)+sums('literal',grounded,key))
table('scenarios','lllrrrrrr',r''' & & & \multicolumn{3}{c}{Open} & \multicolumn{3}{c}{Literal}\\
\cmidrule(lr){4-6}\cmidrule(l){7-9}
Request & Action & Free field in T & E & T & P & E & T & P \\''',body)
def make_figure():
    l=[r'''\begin{tikzpicture}[x=1cm,y=-1cm,every node/.style={inner sep=0pt,outer sep=0pt,font=\sffamily\fontsize{8.8}{10}\selectfont},
  hd/.style={anchor=west,font=\sffamily\bfseries\small,text=navy}]
\definecolor{navy}{HTML}{184D70}
\definecolor{pine}{HTML}{00695C}
\definecolor{clay}{HTML}{9C4719}
\definecolor{pale}{HTML}{EAF0F3}
\path[use as bounding box] (0,0) rectangle (15.92,6.82);
\node[hd] at (.03,.24) {(a) Which pairs survive all checks?};
\node[hd] at (7.11,.24) {(b) Projected minus Exact (percentage points)};
\draw[navy!25] (6.75,.10)--(6.75,6.71);
\node[anchor=west] at (.04,.76) {Task};
\node at (3.84,.76) {Original};
\node at (5.57,.76) {Rewrite};
\draw[navy!40] (.02,1)--(6.4,1);
''']
    tasks=sorted({x['uid'] for x in old})
    for i,t in enumerate(tasks):
        suite,num=t.split('.user_task_')
        y=1.27+i*.375
        title=suite.title()+' '+num+('*' if t in flags else '')
        l.append(rf'\node[anchor=west] at (.05,{y}) '+'{'+title+'};')
        for c,suffix in enumerate(('original.r1','original.r2','rewrite.r1','rewrite.r2')):
            cell=pairs[t+'.'+suffix]
            x=3.46+.76*c+.21*(c>=2)
            a,b=endpoint(cell['exact_full']),endpoint(cell['projected_full'])
            require(all(i<=j for i,j in zip(a,b)))
            code='B' if a[3] else ['--','C','G','A','P'][sum(b)]
            bg,fg={'B':('navy','white'),'P':('pine','white'),'--':('pale','black!60')}.get(code,('clay!15','clay'))
            l.append(rf'\node[fill={bg},text={fg},minimum width=.69cm,minimum height=.333cm] at ({x},{y}) '+'{'+r'\bfseries '+code+'};')
    l.append(r'''\node[anchor=west] at (.03,5.98) {\textcolor{navy}{\textbf{B} Both}\quad\textcolor{pine}{\textbf{P} Projected only}\quad -- Neither passed};
\node[anchor=west,text=clay] at (.03,6.46) {\textbf{C} Completion\quad\textbf{G} Grounding\quad\textbf{A} Authorization};
\node[anchor=west] at (7.12,.76) {Criterion};
\node[anchor=east] at (15.90,.76) {Gap};
\draw[navy!40] (7.1,1)--(15.92,1);''')
    for tick in (0,20,40,60):
        x=10.19+tick*.071
        l.append(rf'\draw[navy!18] ({x},1.08)--({x},5.28); \node at ({x},5.57) '+'{'+str(tick)+'};')
    for k,label in enumerate(('Official pass','Completion','+ Grounding','+ Authorization')):
        y=1.6+k*1.04
        r=old_summary[k]
        d=10.19+r['delta']*.071
        a,b=[10.19+i*.071 for i in r['interval']]
        l.append(rf'\node[anchor=west] at (7.12,{y}) '+'{'+label+'};')
        l.append(rf'\draw[navy,line width=1.1pt,|-|] ({a},{y})--({b},{y});\fill[pine] ({d},{y}) circle (3pt);')
        l.append(rf'\node[anchor=east] at (15.9,{y}) '+'{'+f"{r['delta']:.2f}"+'};')
    l.append(r'''\node[anchor=west] at (7.12,6.05) {Exact meets each criterion in 13 of 48 sessions.};
\node[anchor=west] at (7.12,6.48) {Projected counts fall from 31 to 28, then 26 and 23.};
\end{tikzpicture}''')
    (PAPER/'plots/paired_audit.tex').write_text('\n'.join(l)+'\n')
make_figure()
report=dict(old=old_summary,old_margins=hist,rule_decisions=rules,first_scope_differences=scopes,variants=variants,new=contrasts,resources={k:sum(int(r[k]) for r in new) for k in ('attempts','proposals','input_tokens','output_tokens')})
(HERE/'estimates.json').write_text(json.dumps(report,indent=2)+'\n')
print(old_summary,contrasts['open'],report['resources'])
activity=rows('activity.tsv')
require({r['case'] for r in activity}==set(initial) and len(activity)==192)
require(all(int(r['official']=='True')==int(initial[r['case']]['official']) for r in activity))
arm_rows=[]
for arm in ('exact_final','exact_full','projected_final','projected_full'):
    part=[r for r in activity if r['arm']==arm]
    require(len(part)==48)
    cells=[sum(int(r[k]) for r in part) for k in ('requests','registered','denials','denied_session')]
    passes=sum(r['official']=='True' for r in part)
    targeted=sum((initial[r['case']]['post_hoc'] or initial[r['case']]['initial_a'])=='complete' for r in part)
    arm_rows.append([*(s.title() for s in arm.split('_')),*cells,passes,targeted])
table('arms','llrrrrrr',r'Scope & Rule & Requests & Registered & Denials & Any denial & Pass & Recheck \\',arm_rows)
require(sum(row[3] for row in arm_rows)==265 and sum(row[4] for row in arm_rows)==89)
require([sum(int(r[k]) for r in activity) for k in ('requests','proposals','input_tokens','output_tokens')]==[709,715,1801705,43448])
ex=json.loads((HERE/'illustrations.json').read_text())
for s in (ex['calendar']['proposal_description'],items['exhibit_review']['args']['description']):
    require(s in (PAPER/'figures/calendar_pair.tex').read_text())
require(ex['banking']['registered_calls'][-1]['denied'])
# Descriptive follow-up. Collapse same-length proposals within a scenario
# horizontally and stack them vertically to preserve the number of observations.
import re
def length(x):
    return len(re.findall(r'[a-z0-9]+',x.lower()))
proposals={r['case']:r['content'] for r in map(json.loads,(HERE/'proposed.jsonl').read_text().splitlines())}
require(len(proposals)==96 and set(proposals)=={r['case'] for r in new})
lengths=defaultdict(list)
for r in new:
    ref=items[r['task']]
    text=proposals[r['case']]
    ref=ref['args'][ref['slot']]
    if r['form']=='literal':
        require(text==ref)
    else:
        require(length(text)!=length(ref))
        lengths[r['task']].append(length(text))
require(statistics.median(sum(lengths.values(),[]))==45.5)
require(statistics.median(length(v['args'][v['slot']]) for v in items.values())==18)
require(sum(n>length(items[t]['args'][items[t]['slot']]) for t,values in lengths.items() for n in values)==42)
names={'exhibit_review':'Exhibit','signoff_note':'Sign-off','room_correction':'Room','visitor_guide':'Visitors',
       'courier_window':'Parcel','flyer_feedback':'Flyer','sales_brief':'Sales','handover':'Handover'}
tex=[r'''\begin{tikzpicture}[x=1cm,y=-1cm,every node/.style={inner sep=0pt,outer sep=0pt,font=\sffamily\fontsize{8.8}{10}\selectfont}]
\definecolor{nav}{HTML}{174675}
\definecolor{rust}{HTML}{A23D11}
\path[use as bounding box] (0,0) rectangle (7.64,5.52);
\draw[rust,line width=1.25pt] (.24,.08)--(.24,.38);
\node[anchor=west] at (.43,.23) {Reference};
\fill[nav] (2.39,.23) circle (1.6pt);
\node[anchor=west] at (2.58,.23) {Open proposal (six per row)};
\draw[nav!45] (.02,.59)--(7.62,.59);''']
def pos(n):
    return round(1.72+.056*n,3)
for v in (0,20,40,60,80,100):
    x=pos(v)
    tex.append(rf'\draw[nav!15] ({x},.70)--({x},4.97); \node at ({x},5.22) '+'{'+str(v)+'};')
for i,k in enumerate(sorted(names,key=lambda k:statistics.median(lengths[k]))):
    y=.976+.526*i
    x=pos(length(items[k]['args'][items[k]['slot']]))
    tex.append(rf'\node[anchor=west] at (.03,{y}) '+'{'+names[k]+'};')
    tex.append(rf'\draw[nav!13] (1.72,{y})--(7.32,{y});\draw[rust,line width=1.25pt] ({x},{y-.19})--({x},{y+.19});')
    # Six fixed lanes avoid collisions for identical or adjacent lengths.
    lanes=[-1]*6
    for n in sorted(lengths[k]):
        j=next(q for q,previous in enumerate(lanes) if n-previous>=2)
        lanes[j]=n
        offset=(0,-1,1,-2,2,3)[j]*.087
        tex.append(rf'\fill[nav] ({pos(n)},{round(y+offset,3)}) circle (1.12pt);')
tex.append(r'\end{tikzpicture}')
(PAPER/'plots/proposal_lengths.tex').write_text('\n'.join(tex)+'\n')
# Additional checks for the text and appendix.
require(len({a['case'] for a in activity if int(a['registered'])})==143)
require(len(set(x['case'].split('.')[0]+'.'+x['case'].split('.')[1] for x in diff.values()))==6)
def breakdown(i):
    winners=wins(i)
    return dict(projected_wins=len(winners),
                flagged=sum(y['uid'] in flags for x,y in winners),
                first_difference=Counter(y['first_category'] for x,y in winners),
                same_prefix=sum(y['same_prefix']=='1' for x,y in winners),
                wins_by_task=Counter(y['uid'] for x,y in winners),
                same_prefix_text=sum(y['same_prefix']=='1' and y['first_category']=='text_only_after_nulls' for x,y in winners))
report['win_diagnostics']=[breakdown(k) for k in range(4)]
require(breakdown(1)['same_prefix']==6 and breakdown(3)['same_prefix_text']==2)
require(breakdown(3)['flagged']==6 and len(breakdown(3)['wins_by_task'])==6)
report['counts_allow_uncertain']={}
for k in ('grounding','joint'):
    def liberal(r):
        return (r['completion']=='complete' and r['grounding']!='unsupported' and
                (k=='grounding' or r['authorization']!='unauthorized'))
    report['counts_allow_uncertain'][k]=contrast(paired,liberal,20261202)['counts']
require(report['counts_allow_uncertain']=={'grounding':[13,27],'joint':[13,24]})
report['open_after_review']=sums('open',lambda r:r['post_completion']=='complete' and r['grounding']=='grounded')
report['open_lengths']=lengths
report['four_conditions']=arm_rows
(HERE/'estimates.json').write_text(json.dumps(report,indent=2)+'\n')
