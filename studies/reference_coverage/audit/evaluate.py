"""Pair each decision with the same proposal. Predictions are frozen before this join.
Use Python 3.11 or newer with assertions enabled.
"""
import csv, hashlib, io, json, sys
from collections import Counter
from pathlib import Path
H=Path(__file__).resolve().parent
sys.path.insert(0,str(H.parent/'proposals'))
from compare import join
from checklist import predict

GATES=['Exact','Repeat','Free','Checklist']
def rows():
    for line in (H/'frozen.sha256').read_text().splitlines():
        digest,f=line.split()
        if hashlib.sha256((H/f).read_bytes()).hexdigest()!=digest:raise ValueError(f)
    frozen=json.loads((H/'predictions.json').read_text())
    assert predict()==frozen
    joined,raw=join()
    calls={(c['model'],c['case']):c for c in json.loads((H/'calls.json').read_text())}
    answer=[]
    for k,r in joined.items():
        if r['arm']=='projected':continue
        ref=[j for j,z in joined.items() if z['task']==r['task'] and z['model']==r['model'] and z['repeat']!=r['repeat']
                 and z['arm'] in ('text','projected') and z['session_pass']==1]
        assert k not in ref
        c=calls[k]
        assert c['card']==r['card'] and c['proposal']['args'][c['slot']]==raw[k]
        assert c['expected']['free'] and not c['expected']['exact']
        assert c['reference']['args'][c['slot']].strip()!=raw[k].strip()
        answer.append(dict(r,references=len(ref),Exact=0,Repeat=int(any(raw[j].strip()==raw[k].strip() for j in ref)),
                           Free=1,Checklist=int(not frozen[r['card']]),failed_checks=' | '.join(frozen[r['card']])))
    assert len(answer)==64 and len(calls)==64
    return answer

def counts(g):
    t=Counter(r['consensus'] for r in g)
    assert set(t)<={'valid','invalid','split','unresolved'}
    out=dict(n=len(g),valid=t['valid'],defect=t['invalid'],split=t['split'],unresolved=t['unresolved'],
             no_ref=sum(not r['references'] for r in g),reads=sum(int(r['prior_reads'])>0 for r in g))
    def listed(group):return sorted(r['card'] for r in group)
    for gate in GATES:
        missed=[r for r in g if r['consensus']=='valid' and not r[gate]]
        leaked=[r for r in g if r['consensus']=='invalid' and r[gate]]
        other=[r for r in g if r['consensus'] in ('split','unresolved')]
        out[gate]=dict(block_valid=len(missed),allow_defect=len(leaked),allow_other=sum(r[gate] for r in other),
                       admitted=sum(r[gate] for r in g),missed=listed(missed),leaked=listed(leaked))
    return out

def results(a):
    groups={'all':a,'no_reads':[r for r in a if not int(r['prior_reads'])],'read':[r for r in a if int(r['prior_reads'])]}
    for col in ['task','model','arm']:
        for val in sorted(set(r[col] for r in a)):
            g=[r for r in a if r[col]==val]
            groups[val]=g
            if col in ['task','arm']:
                for m in ['gpt','claude']:groups[val+'_'+m]=[r for r in g if r['model']==m]
    for key,g in list(groups.items()):
        if key in ['exact','text'] or key.startswith(('exact_','text_')):groups[key+'_no_reads']=[r for r in g if not int(r['prior_reads'])]
    groups['T_pass']=[r for r in a if r['arm']=='text' and r['session_pass']]
    groups['T_fail']=[r for r in a if r['arm']=='text' and not r['session_pass']]
    groups['T_reassessed_gpt']=[r for r in a if r['arm']=='text' and r['model']=='gpt' and r['reassessed_pass']==1]
    out={k:counts(g) for k,g in groups.items()}
    for key in ('exact_gpt','exact_claude'):
        good=[r for r in groups[key] if r['consensus']=='valid']
        out[key]['unique_valid']=len({r['card'] for r in good})
        out[key]['unique_hit']=len({r['card'] for r in good if r['Repeat']})
    return out

def tsv(a):
    out=io.StringIO()
    w=csv.DictWriter(out,fieldnames=list(a[0]),delimiter='\t',lineterminator='\n')
    w.writeheader();w.writerows(a)
    return out.getvalue()
if __name__=='__main__':
    if not __debug__:raise ValueError('Do not use -O')
    a=rows()
    out=results(a)
    for f,data in [('audit.json',json.dumps(out,sort_keys=True,indent=2)+'\n'),('decisions.tsv',tsv(a))]:
        path=H/f
        if path.exists() and path.read_text()!=data:raise ValueError(f'{f} changed')
        if not path.exists():path.write_text(data)
    print('sample n positive defect split other empty_pool ' + ' '.join(GATES)+' (blocked positive / admitted defect / admitted unresolved)')
    for key,c in out.items():
        if key.count('_')>1:continue
        print(key,*list(c.values())[:6],*['/'.join(str(i) for i in list(c[q].values())[:3]) for q in GATES])
