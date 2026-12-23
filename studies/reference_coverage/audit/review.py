"""Recompute the proposal analysis with the expanded evidence (standard library)."""
import itertools
import json
import random
import statistics
from fractions import Fraction
from collections import Counter
from hashlib import sha256
from evaluate import H, GATES, join, results, rows, tsv
from recompute import AXES, P, agreement, classify, index, table, read_inputs
from compare import calculate


def check_inputs():
    for line in (H/'review.sha256').read_text().splitlines():
        digest,name = line.split()
        assert sha256((P/name).read_bytes()).hexdigest() == digest, name
    cards,first,links,_ = read_inputs()
    votes = index(table('proposals/restored.tsv'),'card')
    assert set(votes) == set(cards)
    replies = json.loads((H/'prefixes.json').read_text())['calls']
    assert len(replies) == 64 and sum(r['decision_turn'] for r in replies) == 89
    visible = set()
    for r in replies:
        k = r['model'],r['case']
        assert links[k]['card'] == r['card']
        assert sum('reply' in x for x in r['prior']) == int(links[k]['prior_reads'])
        assert all(x['turn'] < r['decision_turn'] for x in r['prior'] if 'reply' in x)
        visible.add((r['card'],json.dumps(r['prior'],sort_keys=True)))
    assert len(visible) == 61
    reads = [s for r in replies for s in r['prior'] if 'reply' in s]
    assert len(reads) == 28 and sum(s['reply'].startswith('ValueError') for s in reads) == 2
    w46, = [r for r in replies if r['card']=='W46']
    assert any('month,sales,revenue,profit' in x.get('reply','') for x in w46['prior'])
    disputes = {}
    for key,v in votes.items():
        for axis,allowed in zip(AXES,[{'complete','incomplete'},{'grounded','unsupported'}]):
            a,b,c,ai = (v[p+'_'+axis] for p in ('A','B','C','AI'))
            assert a in allowed and b in allowed
            if a != b:
                assert key not in disputes and c in allowed and ai in allowed
                disputes[key] = axis
            assert bool(ai) == (a != b)
        assert all(bool(v['C_'+x]) == (key in disputes) for x in AXES)
    assert len(disputes)==8
    return first,votes,disputes


def outcomes(votes,first,disputes):
    out = {name:{} for name in ('AB','A','B','C','strict_flyer','no_claims','AI')}
    imperatives = {k for k,t in first.items() if t['A_grounding']==t['B_grounding']=='no_claims'}
    assert imperatives == {'W54','W55','W56','W57','W61'}
    for k,v in votes.items():
        def resolve(p):
            return [v[(p if disputes.get(k)==axis else 'A')+'_'+axis] for axis in AXES]
        for p in ('A','B','C','AI'):
            out[p][k] = classify(*resolve(p))
        out['AB'][k] = 'split' if k in disputes else out['A'][k]
        c,g = resolve('C')
        out['strict_flyer'][k] = classify(c,'unsupported' if k in {'W19','W20','W21','W22'} else g)
        out['no_claims'][k] = classify(c,'no_claims' if k in imperatives else g)
    return out


def transitions(rs):
    previous = 'Exact'
    deltas = {}
    for gate in ('Repeat','Checklist','Free'):
        assert all(r[previous] <= r[gate] for r in rs)
        diff = [r for r in rs if r[gate] and not r[previous]]
        deltas[gate] = dict(Counter(r['consensus'] for r in diff), n=len(diff),
                            cards=sorted(r['card'] for r in diff))
        previous = gate
    return deltas


def cost_window(increments):
    """Pairwise ties for the checklist with Free-text and with other-repeat matching."""
    def ratio(g):
        cost = increments[g]
        return Fraction(cost['valid'],cost['invalid'])
    lower, upper = ratio('Free'),ratio('Checklist')
    # The checklist also improves on Exact throughout a nonempty candidate interval.
    matched = increments['Repeat']
    assert matched['valid'] >= matched.get('invalid',0)*upper
    return lower,upper


def enumerate_choices(rs,views,disputes):
    # One A/B choice per disputed axis, holding agreed axes and pools fixed.
    values, windows = [], []
    for sources in itertools.product('AB', repeat=len(disputes)):
        labels = dict(views['AB'])
        for k,p in zip(disputes,sources):
            labels[k] = views[p][k]
        tagged = [dict(r,consensus=labels[r['card']]) for r in rs]
        valid = [r for r in tagged if r['consensus']=='valid']
        defect = [r for r in tagged if r['consensus']=='invalid']
        assert len(valid)+len(defect)==64
        e = [r for r in valid if r['arm']=='exact']
        delta = transitions(tagged)
        windows.append(cost_window(delta))
        values.append(dict(endorsements=len(valid), blocked=len(e), hits=sum(t['Repeat'] for t in e),
            pass_defects=sum(r['arm']=='text' and r['session_pass'] for r in defect),
            check_miss=sum(1-r['Checklist'] for r in valid),check_leak=sum(r['Checklist'] for r in defect),
            repeat_leak=sum(r['Repeat'] for r in defect),
            extra_check_valid=delta['Checklist']['valid'],extra_check_defect=delta['Checklist']['invalid'],
            extra_free_valid=delta['Free']['valid'],extra_free_defect=delta['Free']['invalid']))
    restrictions = [max(x for x,y in windows),min(y for x,y in windows)]
    return dict(assignments=len(values), compatible_assignments=sum(x<=y for x,y in windows),
                required_lower_bound=str(restrictions[0]),required_upper_bound=str(restrictions[1]),
                bounds={k:[min(v[k] for v in values),max(v[k] for v in values)]
                                               for k in values[0]})


def variation(rs):
    tasks = sorted({r['task'] for r in rs})
    assert len(tasks)==8
    dist = {}
    for t in tasks:
        part = [r for r in rs if r['task']==t]
        assert len(part)==8
        dist[t] = [sum(r['arm']=='exact' and r['consensus']=='valid' for r in part),
                   sum(r['consensus']=='valid' and not r['Checklist'] for r in part),
                   sum(r['consensus']=='invalid' and r['Checklist'] for r in part)]
    totals = [sum(v[i] for v in dist.values()) for i in range(3)]
    omit = {t:[a-b for a,b in zip(totals,v)] for t,v in dist.items()}
    rng = random.Random(20261221)
    draws = [sum(dist[t][0] for t in rng.choices(tasks,k=8))/32 for _ in range(10000)]
    q = statistics.quantiles(draws,n=40,method='inclusive')
    return dict(by_task=dist,leave_one_out=omit,order=['E_endorsed','check_miss','check_leak'],
                descriptive_scenario_interval=[q[0],q[-1]])


def compute():
    first,votes,disputes = check_inputs()
    views = outcomes(votes,first,disputes)
    baseline = rows()
    assert Counter(r['card'] for r in baseline).most_common(2)==[('W10',3),('W48',2)]
    by_call = []
    for r in baseline:
        by_call.append(dict(r,initial=r['consensus'],**{k:t[r['card']] for k,t in views.items()}))
        del by_call[-1]['consensus']
    tables, windows = {}, {}
    for name in ['initial',*views]:
        tagged = [dict(r,consensus=r[name]) for r in by_call]
        tab = results(tagged)
        if name in ('AB','C'):
            windows[name]=list(map(str,cost_window(transitions(tagged))))
        for g in tab.values():
            for gate in GATES:
                z = g[gate]
                assert g['valid']-z['block_valid']+z['allow_defect']+z['allow_other']==z['admitted']
        if name not in ('AB','C'):
            tab = {k:v for k,v in tab.items() if k in ('all','exact','text','T_pass','no_reads','exact_no_reads')}
        tables[name] = tab
    primary = [dict(r,consensus=r['AB']) for r in by_call]
    joined,raw = join()
    for r in joined.values():
        if r['card']: r['consensus'] = views['AB'][r['card']]
    cross = calculate(joined,raw)
    for model,info in cross.items():
        for name,arms in [('T',('text',)),('TP',('text','projected'))]:
            hist = {}
            for k,r in joined.items():
                if k[0]==model and r['arm'] in arms and r['session_pass']:
                    hist.setdefault(r['task'],Counter())[raw[k].strip()] += 1
            entry=info['coverage'][name]
            assert sum(sum(bucket.values()) for bucket in hist.values()) == entry['successful']['n']
            best = [sum(n for b in hist.values() for _,n in b.most_common(size)) for size in [1,2,3]]
            entry['fit'] = [sum(map(len,hist.values())),*best]
    changed = {v:sorted(r['card'] for r in by_call if r['initial']!=r[v]) for v in ['AB','C']}
    report = dict(agreement={x:agreement(votes,x) for x in AXES},disputes=disputes,
                  distinct_cards=Counter(views['AB'].values()),changed=changed,views=tables,
                  checklist_intervals=windows,transitions=transitions(primary),sensitivity=enumerate_choices(primary,views,disputes),
                  scenario=variation(primary),overlap=cross)
    return by_call,report


def write_or_check(path,body):
    if not path.exists():
        path.write_text(body,encoding='utf-8')
    if path.read_text(encoding='utf-8') != body:
        raise ValueError('Output differs: '+path.name)


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use Python with assertions enabled')
    from review_tables import render
    calls,report = compute()
    write_or_check(H/'review.json',json.dumps(report,sort_keys=True,indent=2)+'\n')
    write_or_check(H/'review.tsv',tsv(calls))
    for key,source in render(report).items():
        write_or_check(P/'paper/evidence'/(key+'.tex'),source)
    print('Reproduced the restored evidence tables, figure counts and bounds.')
    print('AB', report['distinct_cards'], 'cards. Sensitivity',report['sensitivity'])
