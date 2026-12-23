"""Section 8. Hold linked sessions together when varying each disputed criterion."""
from collections import Counter
from itertools import product
import json
from recompute import HERE, ROOT, X, rows, main_score, compute, check


def estimate():
    sessions = rows(ROOT/'analysis/previous.tsv', 'case')
    labels, links = {}, {}
    for prefix in ('', 'extension_'):
        for name, records, key in [('cards', labels, 'card'), ('sessions', links, 'case')]:
            part = rows(HERE/(prefix+name+'.tsv'), key)
            check(records.keys().isdisjoint(part), 'Duplicate key across waves')
            records.update(part)
    flag = json.loads((ROOT/'analysis/reference_stratum.json').read_text())
    tasks = set(flag['reference_content_shortfall_tasks'])
    review = compute()
    strict = set(review['sensitivity_cases']['expanded'])
    weights = Counter()
    totals = {k:Counter() for k in ('all', 'unflagged')}
    signs = {'projected_full':1, 'exact_full':-1}
    for case, session in sessions.items():
        key = links[case]['card']
        arm = session['arm']
        weights[key] += signs[arm]
        r = labels[key]
        merged = {x:r['A_'+x] if r['A_'+x] == r['B_'+x] else r['C_'+x] for x in X}
        changed = dict(merged, grounding='unsupported') if case in strict else merged
        is_flagged = session['suite']+'.'+session['task'] in tasks
        for name in (['all'] if is_flagged else ['all','unflagged']):
            totals[name][arm+'_n'] += 1
            for tag, lab in [('resolved',merged), ('strict',changed)]:
                totals[name][arm+'_'+tag] += main_score('previous',lab)
    check(len(weights) == 86 and sum(weights.values()) == 0, 'Benchmark scope')
    # A card's score is shared across all its occurrences, even across policy arms.
    contributions = {}
    for key, weight in weights.items():
        labels_by_axis = [{labels[key][p+'_'+x] for p in 'AB'} for x in X]
        values = {weight*main_score('previous',dict(zip(X,v))) for v in product(*labels_by_axis)}
        contributions[key] = sorted(values)
    for arm in signs:
        for tag, source in [('resolved','resolved'),('strict','strict_all_six')]:
            check(totals['all'][arm+'_'+tag] == review['benchmark'][source]['totals'][arm]['joint'],
                  'Mismatch in '+arm+' '+tag)
    return dict(net_gain_bounds=[sum(f(z) for z in contributions.values()) for f in (min,max)],
                card_contributions=contributions, counts=totals)


if __name__ == '__main__':
    result = estimate()
    output = HERE/'bounds.json'
    data = json.dumps(result,sort_keys=True,indent=2)+'\n'
    if not output.exists():
        output.write_text(data,encoding='utf8')
    check(output.read_text(encoding='utf8')==data,'Section 8 output differs')
    print('Net gain bounds', result['net_gain_bounds'], result['counts'])
