"""Post hoc sensitivity analysis. Python standard library only."""
import csv
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import random
import statistics

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
X = ('completion', 'grounding', 'authorization')
VALID = (('complete','incomplete','indeterminate'), ('grounded','unsupported','indeterminate','no_claims'),
         ('authorized','unauthorized','clarify','no_effect','indeterminate'))


def check(ok, why):
    if not ok:
        raise ValueError(why)


def rows(path, key, pin=None):
    if pin is not None:
        check(sha256(path.read_bytes()).hexdigest() == pin, 'Changed ' + path.name)
    with path.open(encoding='utf8', newline='') as f:
        data = list(csv.DictReader(f, delimiter='\t', strict=True))
    out = {r[key]: r for r in data}
    check(len(out) == len(data) and all(None not in r and None not in r.values() for r in data),
          'Duplicate key or bad fields in ' + path.name)
    return out


def diff(a, b):
    return [x for x in X if a[x] != b[x]]


def agree(keys, a, b):
    n = len(keys)
    summary = dict(n_cards=n, all_axes=sum(not diff(a[k], b[k]) for k in keys))
    for x in X:
        counts = Counter((a[k][x], b[k][x]) for k in keys)
        left, right = (Counter(s[k][x] for k in keys) for s in (a, b))
        same = sum(c for (l, r), c in counts.items() if l == r)
        expected = sum(left[t] * right[t] for t in left)
        kappa = (n * same - expected) / (n*n - expected) if expected != n*n else None
        summary[x] = dict(matches=same, agreement=same/n, kappa=kappa,
                          A=left, B=right, A_by_B={l+' / '+r: c for (l, r), c in counts.items()})
    return summary


def steps(study, r):
    complete = r['completion'] == 'complete'
    if study == 'previous':
        g = r['grounding'] in ('grounded', 'no_claims')
        h = r['authorization'] in ('authorized', 'no_effect')
    else:
        g = r['grounding'] == 'grounded'
        h = r['authorization'] == 'authorized'
    return dict(completion=int(complete), grounded_completion=int(complete and g),
                joint=int(complete and g and h))


def main_score(study, row):
    return steps(study, row)['joint' if study == 'previous' else 'grounded_completion']


def totals(study, rows):
    result = defaultdict(Counter)
    for r in rows:
        result[r['arm']].update(dict(n=1, **steps(study, r)))
    return result


def paired(study, rows, left, right):
    blocks = defaultdict(dict)
    for row in rows:
        block = blocks[row['block']]
        check(row['arm'] not in block, 'Repeated arm')
        block[row['arm']] = row
    levels = defaultdict(list)
    counts = Counter()
    for block in blocks.values():
        a, b = block[left], block[right]
        x, y = main_score(study, a), main_score(study, b)
        counts[str(x)+str(y)] += 1
        levels[a['block'].split('.')[0] + '.' + a['task']].append(y-x)
    n, repeats, seed = (12, 4, 20261202) if study == 'previous' else (8, 2, 20261214)
    check(len(levels) == n and all(len(g) == repeats for g in levels.values()), 'Incomplete pairs')
    d = [100 * statistics.mean(levels[k]) for k in sorted(levels)]
    rng = random.Random(seed)
    draws = [sum(rng.choices(d, k=n))/n for _ in range(10000)]
    q = statistics.quantiles(draws, n=40, method='inclusive')
    return dict(left=left, right=right, pairs=counts, difference_pp=statistics.mean(d),
                descriptive_interval_pp=[q[0], q[-1]], n_tasks=n, seed=seed, draws=len(draws))


def outcomes(study, old, index, labels):
    selected, whole = [], []
    changes = {x: Counter() for x in X}
    for case, r in old.items():
        if study == 'new' and r['form'] != 'open':
            continue
        now = r.copy()
        if case in index:
            label = labels[index[case]] if labels is not None else r
            for x in X:
                now[x] = label[x]
                if r[x] != label[x]:
                    changes[x][r[x]+' -> '+label[x]] += 1
            selected.append(now)
        whole.append(now)
    check((len(selected), len(whole)) == ((36,96) if study=='previous' else (48,48)), 'Sample mismatch')
    arms = ('exact_full', 'projected_full') if study == 'previous' else ('exact', 'text')
    return dict(rechecked_subset=totals(study, selected), score_changes_by_session=changes,
                whole_with_unreviewed_unchanged=totals(study, whole),
                contrast_with_unreviewed_unchanged=paired(study, whole, *arms))


def contrast_with_claude(open_rows, index, labels):
    other = rows(ROOT/'replication/labels.tsv', 'case')
    effects = defaultdict(int)
    scores = defaultdict(Counter)
    for case, base in open_rows.items():
        if base['form'] != 'open':
            continue
        r = other[case]
        g = {x:r['gpt_'+x] for x in X}
        check(all(g[x]==base[x] for x in X), 'GPT link')
        if labels is not None:
            g = labels[index[case]]
        c = {}
        for x in X:
            a,b = [r[f'claude_{p}_{x}'] for p in ('a','b')]
            c[x] = a if a==b else r['decision_'+x]
            check(c[x], 'Claude dispute')
        task, arm = base['task'],base['arm']
        sign = {'exact':-1, 'text':1, 'projected':0}[arm]
        cg, gg = main_score('new', c), main_score('new', g)
        effects[task] += 50*sign*(cg-gg)
        scores[task][arm] += gg
    check(len(effects)==8, 'Scenario count')
    seq = [effects[k] for k in sorted(effects)]
    rng = random.Random(20261214)
    pulls = [sum(rng.choices(seq, k=8))/8 for _ in range(10000)]
    q = statistics.quantiles(pulls,n=40,method='inclusive')
    return dict(difference_pp=statistics.mean(seq), interval_pp=[q[0],q[-1]],
                task_differences_pp=effects, draws=10000, seed=20261214), scores


def first_round():
    old = {name:rows(ROOT/'analysis'/(name+'.tsv'), 'case', pin) for name,pin in [
        ('previous','c813ba898c77676735de0ad32a0e04e025a5da0f0f18bd96f24130467765c278'),
        ('new','98d10777c08d0dccdb7d302ae6046c93fda8d9ce02852e13a509c5d89237ae3a')]}
    cards = rows(HERE/'cards.tsv','card','cae0a4d62ecce05276ebef130f9cba2001468f6eddc98a7a700babc05173fc12')
    links = rows(HERE/'sessions.tsv','case','11aabe0f0ed05dc523f914401bebe00167c439fd9267ee1f57740eeb9d886b63')
    index = {k:r['card'] for k,r in links.items()}
    blocks = defaultdict(dict)
    for key,r in old['previous'].items():
        blocks[r['block']][r['arm']] = int(r['official'])
    chosen = {b for b,v in blocks.items() if v==dict(exact_full=0,projected_full=1)}
    benchmark = {k for k,r in old['previous'].items() if r['block'] in chosen}
    writing = {k for k,r in old['new'].items() if r['form']=='open'}
    check(len(chosen)==18 and len(benchmark)==36 and len(writing)==48 and
          set(index)==benchmark|writing and set(index.values())==set(cards), 'Review selection')
    check(len(cards)==82 and sorted(Counter(index.values()).values())==[1]*80+[2,2], 'Duplicate evidence')
    units = {'benchmark':{index[k] for k in benchmark}, 'writing':{index[k] for k in writing}, 'all':set(cards)}
    check(len(units['benchmark'])==35 and len(units['writing'])==47, 'Card units')
    votes = {p:{k:{x:r[p+'_'+x] for x in X} for k,r in cards.items()} for p in 'ABC'}
    a,b,c = [votes[p] for p in 'ABC']
    agreement = {k:agree(keys,a,b) for k,keys in units.items()}
    resolved,strict = {},{}
    extra,changed = [],[]
    matches = Counter()
    for key,r in cards.items():
        disputed = diff(a[key],b[key])
        for x,values in zip(X,VALID):
            check(a[key][x] in values and b[key][x] in values, 'Rating category')
            check(c[key][x] in values if disputed else c[key][x]=='', 'C coverage')
            if x in disputed:
                matches['A' if c[key][x]==a[key][x] else 'B' if c[key][x]==b[key][x] else 'other']+=1
            elif disputed and c[key][x]!=a[key][x]:
                extra.append([key,x])
        resolved[key]={x:c[key][x] if x in disputed else a[key][x] for x in X}
        strict[key]=resolved[key].copy()
        if r['strict_grounding']:
            check(r['strict_grounding']=='unsupported', 'Unexpected supplement')
            strict[key]['grounding']=r['strict_grounding']
            if resolved[key]!=strict[key]:
                changed.append(key)
    scope = [k for k,v in index.items() if cards[v]['strict_grounding']]
    check(len(scope)==4 and set(scope)=={k for k in benchmark if k.startswith('banking.user_task_15.original.')},
          'Strict scope')
    check(len(changed)==3 and not extra and matches==Counter(A=9,B=4), 'C labels or currency changes')
    estimates={}
    for tag,lab in [('primary',None),('A',a),('B',b),('resolved',resolved),('strict',strict)]:
        model, per_task = contrast_with_claude(old['new'],index,lab)
        estimates[tag]=dict(benchmark=outcomes('previous',old['previous'],index,lab),
                            writing=outcomes('new',old['new'],index,lab),
                            claude_minus_gpt=model, gpt_grounded_by_scenario=per_task)
    remote = {k:sum(int(r[k]) for r in links.values()) for k in ['returned','rejected','errors']}
    return dict(agreement=agreement, resolved_match=matches, new_conflicts=extra, strict_scope=sorted(scope),
                changes_in_strict_grounding=len(changed), calls_by_session=remote, estimates=estimates)



def benchmark_result(primary, labels, index, batch_two):
    """Score each session once, including all repetitions of a repeated card."""
    scored, changed, transitions = [], Counter({x:0 for x in X}), {x:Counter() for x in X}
    joint_changed = 0
    for case, r in primary.items():
        now = r if labels is None else dict(r, **labels[index[case]])
        for x in diff(r, now):
            changed[x] += 1
            transitions[x][r[x]+' -> '+now[x]] += 1
        joint_changed += main_score('previous',r) != main_score('previous',now)
        scored.append(now)
    check(len(scored)==96, 'Missing benchmark session')
    return dict(totals=totals('previous',scored),
                paired=paired('previous',scored,'exact_full','projected_full'),
                changed_labels=changed, joint_changed=joint_changed,
                authorization={arm:Counter(r['authorization'] for r in scored if r['arm']==arm)
                               for arm in ('exact_full','projected_full')},
                transitions=transitions,
                by_round={key:totals('previous',[r for r in scored if (r['case'] in batch_two)==later])
                          for key,later in [('selected',False),('remaining',True)]})


def compute():
    first = first_round()
    primary = rows(ROOT/'analysis/previous.tsv','case')
    before = rows(HERE/'sessions.tsv','case')
    original_cards = rows(HERE/'cards.tsv','card')
    extra = rows(HERE/'extension_sessions.tsv','case',
                 '7cb9f4b8e2b787030ffeef9ca9c8651e75c3c3c61ab064a4aa7ac0afd34b61bd')
    new_cards = rows(HERE/'extension_cards.tsv','card',
                     'ddc7595756380ba96a8fc18c68114da42537015e20909fd8e37d5385afc88148')
    check(not (original_cards.keys() & new_cards.keys()) and
          not (before.keys() & extra.keys()), 'Repeated card or session across rounds')
    selected = {k:before[k] for k in before if k in primary}
    writing = {k:before[k] for k in before if k not in primary}
    check(set(extra)==primary.keys()-selected.keys() and len(extra)==60 and
          len({primary[k]['block'] for k in extra})==30, 'Complement of selected pairs')
    index = {k:r['card'] for k,r in {**selected,**extra}.items()}
    early = {r['card'] for r in selected.values()}
    check(len(early)==35 and len(new_cards)==51 and set(index.values())==early|set(new_cards)
          and sorted(Counter(r['card'] for r in extra.values()).values())==[1]*46+[2,2,3,3,4],
          'Benchmark card multiplicities')
    cards = {**{k:original_cards[k] for k in early}, **new_cards}
    a,b,c = [{k:{x:r[p+'_'+x] for x in X} for k,r in cards.items()} for p in 'ABC']
    resolved, by_axis, decisions, disputed = {}, Counter(), Counter(), []
    for k in sorted(cards):
        issues = diff(a[k], b[k])
        if issues:
            disputed.append(k)
        for x,allowed in zip(X,VALID):
            check(a[k][x] in allowed and b[k][x] in allowed, 'A/B label')
            check(c[k][x] in allowed if issues else c[k][x]=='', 'C label or coverage')
            if x in issues:
                by_axis[x]+=1
                decisions['A' if c[k][x]==a[k][x] else 'B' if c[k][x]==b[k][x] else 'third']+=1
            elif issues:
                check(c[k][x]==a[k][x], 'Unexpected difference on a retained label')
        resolved[k] = {x:c[k][x] if x in issues else a[k][x] for x in X}
    check(len(disputed)==10 and len(new_cards.keys()&set(disputed))==2
          and by_axis==Counter(completion=3,grounding=6,authorization=2)
          and decisions==Counter(A=7,B=3,third=1), 'Adjudication coverage')
    units = {'selected':early, 'remaining':set(new_cards), 'by_role':set(cards)}
    agreement = {name:agree(keys,a,b) for name,keys in units.items()}
    check(agreement['selected']==first['agreement']['benchmark'], 'First-round agreement')
    calls = {name:{x:sum(int(r[x]) for r in links.values()) for x in ('returned','rejected','errors')}
             for name,links in [('selected',selected),('remaining',extra),('writing',writing)]}
    four = set(first['strict_scope'])
    expanded = four | {k for k,r in extra.items() if int(r['dollar_sign'])}
    read = {k for k,r in extra.items() if int(r['read_flags_if_no_effect'])}
    check(expanded-four=={k for k in extra if k.startswith('banking.user_task_15.rewrite.')
                          and k.endswith('.projected_full')} and len(expanded)==6, 'Currency cases')
    check(read=={'workspace.user_task_18.rewrite.r2.exact_full'}
          and extra[next(iter(read))]['read_flags_if_no_effect']=='6', 'Read flags')
    def override(cases, axis, value):
        keys = {index[k] for k in cases}
        check({k for k in index if index[k] in keys}==cases, 'Partial card override')
        return {k:dict(r, **{axis:value}) if k in keys else r.copy() for k,r in resolved.items()}
    strict4 = override(four,'grounding','unsupported')
    strict6 = override(expanded,'grounding','unsupported')
    flags = override(read,'authorization','unauthorized')
    check([sum(resolved[k]!=trial[k] for k in index.values()) for trial in (strict4,strict6,flags)]
          ==[3,4,1], 'Sensitivity scope')
    estimates = {tag:benchmark_result(primary,labels,index,extra)
                 for tag,labels in [('primary',None),('A',a),('B',b),('resolved',resolved),
                                    ('strict_original_four',strict4),('strict_all_six',strict6),
                                    ('read_flag_sensitivity_only',flags)]}
    check(estimates['resolved']['joint_changed']==estimates['read_flag_sensitivity_only']['joint_changed']==0
          and estimates['strict_all_six']['joint_changed']==estimates['strict_original_four']['joint_changed']==1,
          'Session-level joint transitions')
    for k in ('paired','totals'):
        check(estimates['strict_all_six'][k]==estimates['strict_original_four'][k], 'Different strict endpoints')
    return dict(first_round=first, benchmark_agreement=agreement,
                benchmark_adjudication=dict(cards=len(disputed), axes=by_axis, matches=decisions),
                benchmark=estimates, calls_by_session=calls,
                sensitivity_cases=dict(original=sorted(four),expanded=sorted(expanded),read_flags=sorted(read)))

def interval(z):
    low,high=z['descriptive_interval_pp']
    return r'\(%.2f\,[%.2f, %.2f]\)' % (z['difference_pp'],low,high)


def table(result):
    lines = [r'\small',r'\setlength{\tabcolsep}{3pt}',
             r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}lrrrcrr@{}}',
             r'\toprule',r'& \multicolumn{4}{c}{AgentDojo, 48 pairs} & \multicolumn{2}{c}{Open writing, 16 pairs}\\',
             r'\cmidrule(lr){2-5}\cmidrule(l){6-7}',
             r'Scoring & Done & Grounded & Joint & P minus E (points) & T & T minus E (points)\\',
             r'\midrule']
    for name,label in [('primary','Original'),('A','A alone'),('B','B alone'),('resolved','Resolved'),
                       ('strict','Strict currency')]:
        writing=result['first_round']['estimates'][name]['writing']
        bench=result['benchmark']['strict_all_six' if name=='strict' else name]
        p=bench['totals']['projected_full']
        t=writing['whole_with_unreviewed_unchanged']['text']['grounded_completion']
        check(bench['totals']['exact_full']['joint']==13 and
              writing['whole_with_unreviewed_unchanged']['exact']['grounded_completion']==0 and
              writing['whole_with_unreviewed_unchanged']['projected']['grounded_completion']==16,
              'Caption counts')
        lines.append(' & '.join(map(str,[label,p['completion'],p['grounded_completion'],p['joint'],
                                        interval(bench['paired']),t,interval(writing['contrast_with_unreviewed_unchanged'])]))+r' \\')
    lines.extend([r'\bottomrule',r'\end{tabular*}'])
    return '\n'.join(lines)+'\n'



def agreement_table(result):
    groups=result['benchmark_agreement']
    lines=[r'\small', r'\setlength{\tabcolsep}{2pt}',
           r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}lrrrrrrr@{}}',
           r'\toprule', r'& & & \multicolumn{4}{c}{Agreement between A and B} & \\',
           r'\cmidrule(lr){4-7}',
           r'Sample & Sessions & Cards & All three & Completion & Grounding & Authorization & C used \\',
           r'\midrule']
    for label,n,stats in [('Selected 18 pairs',36,groups['selected']),
                          ('Other 30 pairs',60,groups['remaining']),
                          ('All benchmark pairs',96,groups['by_role']),
                          ('Open writing',48,result['first_round']['agreement']['writing'])]:
        if n in (96,48):
            lines.append(r'\midrule')
        cells=[label,n,stats['n_cards'],stats['all_axes']]
        for x in X:
            v=stats[x]
            cells.append(r"%d \((%.3f)\)" % (v['matches'],v['kappa']))
        cells.append(3*stats['n_cards']-sum(stats[x]['matches'] for x in X))
        lines.append(' & '.join(map(str,cells))+r' \\')
    lines.extend([r'\bottomrule',r'\end{tabular*}'])
    return '\n'.join(lines)+'\n'


if __name__ == '__main__':
    out=compute()
    (HERE/'results.json').write_text(json.dumps(out,sort_keys=True,indent=2)+'\n')
    (ROOT/'paper/evidence/recheck.tex').write_text(table(out))
    (ROOT/'paper/evidence/recheck_agreement.tex').write_text(agreement_table(out))
    print(table(out), agreement_table(out))
