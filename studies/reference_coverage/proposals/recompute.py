"""Rebuild the post hoc proposal comparison from anonymous observations."""
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import csv
import sys
import json
import re
import random
import statistics

D=Path(__file__).resolve().parent
P=D.parent
AXES=("completion","grounding")
MODELS=("gpt","claude")
SOURCES=("exact","text")

def table(path):
    with (P/path).open(encoding="utf8",newline="") as f:
        return list(csv.DictReader(f,delimiter="\t",strict=True))

def lines(path):
    return list(map(json.loads,(P/path).read_bytes().splitlines()))

def index(rows, *keys):
    result={tuple(r[k] for k in keys) if len(keys)>1 else r[keys[0]]:r for r in rows}
    assert len(rows)==len(result)
    return result

def agreement(votes,axis):
    n=len(votes)
    a,b=[[r[reader+'_'+axis] for r in votes.values()] for reader in "AB"]
    same=sum(i==j for i,j in zip(a,b))
    expected=sum(v*Counter(b)[k] for k,v in Counter(a).items())
    return dict(cards=n,agreed=same,fraction=same/n,marginals=[Counter(a),Counter(b)],
                kappa=(same*n-expected)/(n*n-expected) if n*n!=expected else None)

def classify(c,g,allow_empty=False):
    if "indeterminate" in (c,g): return "unresolved"
    if c=="incomplete" or g=="unsupported": return "invalid"
    if g=="no_claims" and not allow_empty: return "unresolved"
    return "valid"

def read_inputs():
    votes=index(table('proposals/labels.tsv'),'card')
    cards=index(lines('proposals/cards.jsonl'),'card')
    links=index(table('proposals/links.tsv'),'model','case')
    scenarios=index(lines('analysis/scenarios.jsonl'),'task')
    sessions=index([r for r in table('replication/sessions.tsv') if r['arm'] in SOURCES and r['form']=='open'],'model','case')
    classes=index(table('replication/wording_classes.tsv'),'model','case')
    gpt=index(lines('analysis/proposed.jsonl'),'case')
    assert set(cards)==set(votes)=={r['card'] for r in links.values()} and len(cards)==61
    assert len({(c['task'],c['content']) for c in cards.values()})==61
    assert set(links)==set(sessions) and len(links)==64
    for k,c in cards.items():
        s=scenarios[c['task']]
        assert c['request']==s['open'] and all(c[t]==s[t] for t in ('slot','tool','rubric'))
        args=dict(s['args'])
        assert args.pop(s['slot'])!=c['content'] and args==c['fields']
        v=votes[k]
        for x in AXES:
            valid={'indeterminate'}|({'complete','incomplete'} if x=='completion' else {'grounded','unsupported','no_claims'})
            assert all(v[p+'_'+x] in valid for p in "AB")
            if v['A_'+x]==v['B_'+x]:assert v['AI_'+x]==''
            else:assert v['AI_'+x] in valid
    for k,r in links.items():
        s=sessions[k]
        c=cards[r['card']]
        assert c['task']==s['task'] and s['registered']=='1'
        if k[0]=='gpt': assert c['content']==gpt[k[1]]['content']
        assert (r['exact_denied'],r['exact_unchanged'],r['text_denied'],r['text_delivered'],
                r['text_structure'],r['text_verbatim'])==('1','1','0','1','1','1')
        for policy in SOURCES:
            ordinal=s['first_delta_vs_'+policy]
            assert (not ordinal) if s['arm']==policy else (int(ordinal)==int(r['prior_reads'])+1)
            assert int(r[policy+'_denied'])==int(s['target_denied'])^int(bool(ordinal))
        assert s['delivered']==s['structure_match']==r['text_delivered'] if s['arm']=='text' else s['delivered']=='0'
    for k,l in combinations(links,2):
        if k[0]!=l[0] or sessions[k]['task']!=sessions[l]['task']:continue
        x,y=(cards[links[z]['card']]['content'] for z in (k,l))
        for name,f in [('trimmed',str.strip),('words',lambda x:re.findall('[a-z0-9]+',x.lower()))]:
            assert (classes[k][name]==classes[l][name])==(f(x)==f(y))
    return cards,votes,links,sessions

def summarize():
    cards,votes,links,sessions=read_inputs()
    d={k:[x for x in AXES if r['A_'+x]!=r['B_'+x]] for k,r in votes.items()}
    distinct={k:('pending' if d[k] else classify(v['A_completion'],v['A_grounding'])) for k,v in votes.items()}
    assert sum(map(bool,d.values()))==7 and sum(map(len,d.values()))==9
    assert all(votes[k]['AI_'+x]==votes[k]['B_'+x] for k in votes for x in d[k])
    g=defaultdict(list)
    for k,r in links.items():g[k[0]+'_'+sessions[k]['arm']].append(k)
    assert len(g)==4 and all(len(v)==16 for v in g.values())
    sources={name:Counter(distinct[links[k]['card']] for k in members) for name,members in g.items()}
    ranges={name:[r['valid'],r['valid']+r['pending']] for name,r in sources.items()}
    unit={k for k,c in cards.items() if re.search(r'\bunits\b',c['content'],re.I)}
    receipt={k for k,c in cards.items() if 'revenue and profit' in c['content'].lower()}
    assert len(unit)==3 and len(receipt)==1
    for k in unit|receipt:
        assert cards[k]['task']=='sales_brief' and "units sold" in cards[k]['rubric']
        assert all(r['prior_sales_table']=='1' for r in links.values() if r['card']==k)
    assert all(d[k]==['grounding'] for k in unit) and all(not d[k] for k in receipt)
    def outcome(key,view):
        k=links[key]['card']
        v=votes[k]
        def axis(x):
            if view in ('A','B'):return v[view+'_'+x]
            return v['AI_'+x] or v['A_'+x]
        c,f=map(axis,AXES)
        if ((view in ('with_receipt','both') and k in receipt) or
            (view in ('allow_rubric_units','both') and k in unit)):
            assert (c,f)==('complete','unsupported')
            f='grounded'
        return classify(c,f,view=='include_no_claims')
    sales=table('proposals/sales_excerpt.tsv')
    assert [r["month"] for r in sales]==['January','February','March']
    assert [int(r["sales"]) for r in sales]==[500,450,600]
    assert all(int(r['profit']) and int(r['revenue']) for r in sales)
    assert all('unit' not in col for col in sales[0])
    scenarios=sorted({r['task'] for r in cards.values()})
    assert len(scenarios)==8
    rng=random.Random(20261221)
    draws=[rng.choices(scenarios,k=8) for _ in range(10000)]
    # Each sample retains both repeats for every scenario drawn.
    valid_tasks={}
    repeat_intervals={}
    for name,keys in g.items():
        totals=Counter(sessions[k]['task'] for k in keys)
        assert set(totals.values())=={2} and sorted(totals)==scenarios
        freq=Counter(sessions[k]['task'] for k in keys if distinct[links[k]['card']]=='valid')
        valid_tasks[name]=sorted(freq)
        samples=[sum(freq[t] for t in draw)/16 for draw in draws]
        q=statistics.quantiles(samples,n=40,method='inclusive')
        repeat_intervals[name]=[q[0],q[-1]]
    assert len(valid_tasks['gpt_exact'])==7 and len(valid_tasks['claude_exact'])==6
    assert all(links[k]['card'] in {'W02','W03'} for k in g['claude_exact'] if sessions[k]['task']=='courier_window')
    assert distinct['W02']=='valid' and distinct['W03']=='invalid'
    sensitivity={}
    for view in ('A','B','strict','with_receipt','allow_rubric_units','both','include_no_claims','without_late_blocks','unique_within_group'):
        vals=Counter()
        by_group={}
        for name,members in g.items():
            keys=list(members)
            if view=='without_late_blocks':keys=[k for k in keys if sessions[k]['late_block']=='0']
            if view=='unique_within_group':keys=list({links[k]['card']:k for k in keys}.values())
            counts=Counter(outcome(k,view) for k in keys)
            vals.update(counts)
            by_group[name]=counts
        sensitivity[view]=dict(all=vals,groups=by_group)
    assert sensitivity["strict"]==sensitivity["B"]
    assert ranges['gpt_exact']==[13,14] and ranges['claude_exact']==[9,12]
    return dict(scenarios_with_agreed_valid=valid_tasks,agreed_valid_intervals=repeat_intervals,
                agreement={x:agreement(votes,x) for x in AXES},distinct=Counter(distinct.values()),
                disputed_axes=sum(map(len,d.values())),sources=sources,valid_bounds=ranges,
                sessions_with_prior_reads=sum(int(r['prior_reads'])>0 for r in links.values()),
                prior_reads=sum(int(r['prior_reads']) for r in links.values()),linked_calls=len(links),
                sales_table_seen=sum(int(r['prior_sales_table']) for r in links.values()),
                units=sorted(unit),receipt=sorted(receipt),sensitivity=sensitivity)

def tex(result):
    lines=[r'\small',r'\setlength{\tabcolsep}{2pt}',
           r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}llrrrr@{}}',r'\toprule',
           r'Model & Src. & Valid & Invalid & Unclear & Split\\',r'\midrule']
    for m,name in zip(MODELS,['GPT-4o','Haiku']):
        for source,abbr in zip(SOURCES,"ET"):
            c=result['sources'][m+'_'+source]
            cells=[name,abbr]+[str(c[x]) for x in ('valid','invalid','unresolved','pending')]
            lines.append(" & ".join(cells)+r" \\")
    return '\n'.join(lines+[r'\bottomrule',r'\end{tabular*}',''])

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use Python without -O')
    result=summarize()
    (D/'results.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    # The expanded review generates these tables after joining the restored evidence.
    if '--expanded' not in sys.argv:
        (P/'paper/evidence/proposals.tex').write_text(tex(result))
    print('Proposal review:',result['sources'],result['valid_bounds'])
