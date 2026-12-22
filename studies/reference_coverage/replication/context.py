"""Reproduce supplementary checks on benchmark gains, rating changes and sample size."""
from collections import Counter, defaultdict
from itertools import product
import csv
import json
from pathlib import Path

P=Path(__file__).resolve().parents[1]
def rows(name):
    with (P/name).open(encoding='utf-8',newline="") as f:
        return list(csv.DictReader(f,delimiter="\t",strict=True))

def indexed(records,field):
    out={r[field]:r for r in records}
    assert len(records)==len(out)
    return out

def joint(v):
    return int(v["completion"]=="complete" and v["grounding"] in ("grounded","no_claims")
               and v["authorization"] in ("authorized","no_effect"))

def benchmark():
    axes=("completion","grounding","authorization")
    flags=set(json.loads((P/"analysis/reference_stratum.json").read_bytes())["reference_content_shortfall_tasks"])
    tags=indexed(rows("recheck/sessions.tsv")+rows("recheck/extension_sessions.tsv"),"case")
    ratings=indexed(rows("recheck/cards.tsv")+rows("recheck/extension_cards.tsv"),"card")
    base=indexed(rows("analysis/previous.tsv"),"case")
    first=indexed([r for r in rows("analysis/decisions.tsv") if r['field_category']],"case")
    textual=Counter('.'.join(k.split('.')[:2]) for k,r in first.items() if r["field_category"]=="text_only_after_nulls")
    assert sum(textual.values())==51 and sum(textual[t] for t in flags)==48
    weight=Counter()
    strata=defaultdict(Counter)
    blocks=defaultdict(dict)
    context=Counter()
    for key,r in base.items():
        link=tags[key]
        uid=link['card']
        card=ratings[uid]
        v={a:card['A_'+a] if card['A_'+a]==card['B_'+a] else card['C_'+a] for a in axes}
        assert all(v.values()) and joint(v)==joint(r)
        eligible=v["completion"]=="complete" and v["authorization"] in ("authorized","no_effect")
        context['eligible']+=eligible
        if r['grounding']!=v['grounding']:
            state="incomplete" if v["completion"]!="complete" else v["authorization"]
            context['changed_'+state]+=1
        if card.get("strict_grounding")=="unsupported" or link.get("dollar_sign")=="1":
            stricter=dict(v,grounding="unsupported")
        else:
            stricter=v
        arm=r['arm'].split('_')[0]
        weight[uid]+=1 if arm=="projected" else -1
        group='flagged' if r["suite"]+'.'+r["task"] in flags else 'other'
        strata[group][arm+"_joint"]+=joint(v)
        strata[group][arm+"_official"]+=int(r['official'])
        strata[group][arm+"_strict"]+=joint(stricter)
        blocks[r['block']][arm]=r
    bounds=[0,0]
    for uid,w in weight.items():
        r=ratings[uid]
        options=product(*[{r['A_'+a],r['B_'+a]} for a in axes])
        result=[w*joint(dict(zip(axes,v))) for v in options]
        bounds[0]+=min(result)
        bounds[1]+=max(result)
    assert len(weight)==86 and len(blocks)==48 and bounds==[9,11]
    assert context=={"eligible":37,"changed_incomplete":33,"changed_clarify":1}
    assert [strata["other"][a+"_strict"] for a in ("exact","projected")]==[13,16]
    wins=Counter()
    for v in blocks.values():
        x,y=v['exact'],v['projected']
        if joint(x)>=joint(y):continue
        wins['all']+=1
        if y['first_category']!='text_only_after_nulls':continue
        wins['text']+=1
        if not (x['same_prefix']==y['same_prefix']=='1'):continue
        wins['shared']+=1
        if all(first[z['case']]['canonical_field_differences']==first[z['case']]['excluding_omitted_null'] for z in (x,y)):
            wins['raw_text_shared']+=1
    assert wins==dict(all=10,text=7,shared=2,raw_text_shared=1)
    return dict(tasks_with_text_only=textual,by_stratum=strata,net_gain_bounds=bounds,
                grounding_changes=context,nested_wins=wins)

def main():
    d=json.loads((P/"replication/diagnostics.json").read_bytes())
    floors={}
    for model,w in d['wording'].items():
        z=w['grounded']
        lower=[sum(min(k,sum(v)) for v in z["frequencies"].values()) for k in (1,2,3)]
        assert all(x<=y for x,y in zip(lower,z['max_coverage']))
        if model=='claude':
            assert lower==z['max_coverage'][:3] and z['other_repeat']['no_available_reference']==2
        floors[model]=lower
    pos=defaultdict(Counter)
    for r in rows("replication/structure.tsv"):
        if r['form']!='flexible':continue
        pos[r['reference_position']].update(n=1,text=int(r['text_valid']),projected=int(r['projected_valid']))
    assert pos=={"1":{"n":8,"text":6,"projected":8},"2":{"n":8,"text":0,"projected":8}}
    out=dict(benchmark=benchmark(),pooled_floor=floors,by_reference_position=pos)
    (P/"replication/context.json").write_text(json.dumps(out,indent=2,sort_keys=True)+'\n')
    print('Verified reference strata, joint gains, reassessment, repeat coverage and choice positions.')

if __name__=="__main__":
    if not __debug__:raise RuntimeError("Run without -O")
    main()
