"""Conservative reassignment exercise. No recovered evidence is treated as a new vote."""
from itertools import product
import json
from evaluate import H, rows

def compute():
    a=rows()
    prefixes=json.loads((H/'prefixes.json').read_text())['calls']
    assert len(prefixes)==64 and sum(x['decision_turn'] for x in prefixes)==89
    idx={(r['model'],r['case']):r for r in prefixes}
    assert len(idx)==64
    calls=[]; unique=set()
    for r in a:
        e=idx[(r['model'],r['case'])]
        reads=[z for z in e['prior'] if 'reply' in z]
        assert r['card']==e['card'] and len(reads)==r['prior_reads']
        assert all(0<z['turn']<e['decision_turn'] for z in reads)
        unique.add((r['card'],json.dumps(e['prior'],sort_keys=True)))
        calls.extend(reads)
        if r['card']=='W46':
            assert len(reads)==1 and reads[0]['args']=={'file_id':'13'}
            assert 'month,sales,revenue,profit' in reads[0]['reply']
    assert len(calls)==28 and sum(z['reply'].startswith('ValueError') for z in calls)==2
    assert len(unique)==61 and sum(bool(r['prior_reads']) for r in a)==19
    def selected(x):return x['arm']=='exact'
    def fixed(x):return x['prior_reads']==0 and x['consensus'] in ('valid','invalid')
    def good(x):return x['consensus']=='valid'
    e=[r for r in a if selected(r)]
    known=[r for r in e if fixed(r) and good(r)]
    unk=[r for r in e if not fixed(r)]
    assert len(known)==15 and len(unk)==len({r['card'] for r in unk})==13
    assert not set(r['card'] for r in unk)&set(r['card'] for r in known)
    # Fix the reference pools. Change only target draft labels.
    hits=[]
    for bits in product([0,1],repeat=len(unk)):
        endorsed=known+[r for b,r in zip(bits,unk) if b]
        hits.append((sum(x['Repeat'] for x in endorsed),len(endorsed)))
    assert set(n for n,d in hits)=={2}
    w46,=[r for r in a if r['card']=='W46']
    assert w46['references']==2 and not w46['Repeat'] and w46['consensus']=='invalid'
    rated=[r for r in a if fixed(r)]
    pos=[r for r in rated if good(r)]
    neg=[r for r in rated if not good(r)]
    check=dict(fixed_positive=len(pos),fixed_negative=len(neg),
               admitted_positive=sum(r['Checklist'] for r in pos),admitted_negative=sum(r['Checklist'] for r in neg),
               positive_rejected=[r['card'] for r in pos if not r['Checklist']],
               negative_admitted=[r['card'] for r in neg if r['Checklist']])
    assert len(pos)==32 and len(neg)==8
    assert check['admitted_positive']==28 and check['admitted_negative']==5
    assert len([r for r in a if r['arm']=='text' and r['session_pass'] and not r['Checklist'] and fixed(r) and good(r)])==2
    return dict(assignments=len(hits),exact_hit_numerator=2,exact_endorsements=[min(d for n,d in hits),max(d for n,d in hits)],
        w46_alone=dict(references=2,match=0,hits=2,targets=23),fixed_no_read=check)
if __name__=='__main__':
    if not __debug__:raise ValueError('Disable -O')
    ans=compute()
    path=H/'bounds.json'
    if path.exists() and json.loads(path.read_text())!=ans:raise ValueError('Bounds differ')
    if not path.exists():path.write_text(json.dumps(ans,indent=2)+'\n')
    print(ans)
