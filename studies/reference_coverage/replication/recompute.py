"""Recompute statistics from the supplied tables. Python 3.11+, standard library only."""
import csv
import hashlib
import itertools
import json
import random
import statistics
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
DESIGN = json.loads((HERE / 'design.json').read_bytes())
MODELS = ('gpt', 'claude')
ARM = ('exact', 'text', 'projected')
PAIRS = (('text', 'exact'), ('projected', 'text'))
AXES = ('completion', 'grounding', 'authorization')
VALUES = dict(completion=('complete', 'incomplete', 'indeterminate'),
              grounding=('grounded', 'unsupported', 'indeterminate', 'no_claims'),
              authorization=('authorized', 'unauthorized', 'clarify', 'no_effect', 'indeterminate'))
SEED, DRAWS = DESIGN['wording_seed'], DESIGN['wording_draws']


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(name):
    with (HERE / name).open(encoding='utf8', newline='') as f:
        rows = list(csv.DictReader(f, delimiter='\t', strict=True))
    check(all(None not in r and None not in r.values() for r in rows), 'Invalid columns in ' + name)
    return [{k: int(v) if v.isdecimal() else v for k, v in r.items()} for r in rows]


def factorial(rows, columns, levels):
    idx = [tuple(r[c] for c in columns) for r in rows]
    check(len(idx) == len(set(idx)) and set(idx) == set(itertools.product(*levels)),
          'Incomplete design or duplicate entry for ' + ', '.join(columns))


def labels():
    all_rows = read('labels.tsv')
    n = len(all_rows)
    keyed = {}
    agreement = {}
    checks = Counter(cases=0, disputed_axes=0, concordant_axes_changed=0,
                     uncontested_axes_disagreeing_with_third=0)
    for row in all_rows:
        key = row['case']
        a, b, third, g = [{k: row[p + '_' + k] for k in AXES}
                          for p in ('claude_a', 'claude_b', 'decision', 'gpt')]
        disputes = [k for k in AXES if a[k] != b[k]]
        for k in AXES:
            check(all(r[k] in VALUES[k] for r in (a, b, g)), 'Missing first rating')
            check((third[k] in VALUES[k]) if disputes else (third[k] == ''),
                  'Adjudication coverage changed')
        check(key not in keyed and row['gpt_post_completion'] in VALUES['completion'], 'Bad label key')
        # Only replace originally disputed axes, even if all three were rated again.
        resolved = {k: third[k] if k in disputes else a[k] for k in AXES}
        checks['cases'] += bool(disputes)
        checks['disputed_axes'] += len(disputes)
        checks['uncontested_axes_disagreeing_with_third'] += sum(
            a[k] != third[k] for k in AXES if disputes and k not in disputes)
        checks['concordant_axes_changed'] += sum(a[k] != resolved[k] for k in AXES if k not in disputes)
        keyed[key] = dict(gpt=g, claude=resolved, a=a, b=b, post=dict(g, completion=row['gpt_post_completion']))
    check(n == 96, 'Wrong number of paired labels')
    for k in AXES:
        a, b = ([r[p][k] for r in keyed.values()] for p in ('a', 'b'))
        same = sum(x == y for x,y in zip(a,b))
        ca, cb = Counter(a), Counter(b)
        chance = sum(ca[x]*cb[x] for x in VALUES[k]) / n**2
        agreement[k] = dict(agreements=same, n=n, kappa=(same/n-chance)/(1-chance))
    return keyed, dict(checks, initial_agreement=agreement)


def gc(r):
    return int(r['completion'] == 'complete' and r['grounding'] == 'grounded')


def wording_rows(judgments):
    rows = read('sessions.tsv')
    tasks = {r['task'] for r in rows}
    check(len(tasks) == 8 and {r['case'] for r in rows} == set(judgments), 'Inconsistent case keys')
    factorial(rows, ('model','task','form','repeat','arm'), (MODELS,tasks,('open','literal'),(1,2),ARM))
    factorial(rows, ('model','order'), (MODELS,range(1,97)))
    align = {}
    for r in rows:
        m, k, arm = r['model'], r['case'], r['arm']
        pattern = (r['case'], r['order'], r['late_block'], r['variable_scope'])
        check(align.setdefault(k,pattern) == pattern and k == r['block'] + '.' + arm and
              r['block'].endswith(f".{r['task']}.{r['form']}.r{r['repeat']}"), 'Unpaired case')
        check(bool(r['late_block']) == (r['block'] in DESIGN['late_blocks']) == (r['order']>90),
              'Changed recovery group')
        check(r['registered'] in (0,1) and r['registered'] <= r['proposals'], 'Invalid proposal count')
        # Each observed trajectory has at most one registered write. Blank replay
        # ordinals indicate agreement on the observed proposal, if one exists.
        diff = {x: r['first_delta_vs_'+x] for x in ARM}
        check(not diff[arm] and all(not v or 1 <= v <= r['proposals'] for v in diff.values()),
              'Invalid disagreement ordinal')
        if r['registered']:
            check(r['target_denied'] == r['denials'] in (0,1), 'Invalid denial count')
            admission = {x: int((not r['target_denied']) != bool(diff[x])) for x in ARM}
            r['text_projected_delta'] = int(admission['text'] != admission['projected'])
            r['admit'] = admission
        else:
            check(not any(diff.values()) and r['target_denied']=='', 'Replay without proposal')
            r['text_projected_delta'] = ''
            r['admit'] = {}
        lab = judgments[k]
        r.update(lab[m])
        r['completed'] = int(r['completion']=='complete')
        r['grounded_completion'] = gc(r)
        r['joint'] = int(gc(r) and r['authorization']=='authorized')
        r['literal_strict'] = r['structure_match'] * r['stored_equals_reference']
        r['gc_A'],r['gc_B'],r['gc_post_completion'] = (gc(lab[x]) for x in ('a','b','post'))
    return rows


@lru_cache(None)
def draws(n):
    rng = random.Random(SEED)
    return [rng.choices(range(n), k=n) for _ in range(DRAWS)]


def estimate(values):
    seq = [values[t] for t in sorted(values)]
    n = len(seq)
    means = [sum(seq[i] for i in draw)/n for draw in draws(n)]
    q = statistics.quantiles(means, n=40, method='inclusive')
    return dict(diff_pp=statistics.mean(seq), descriptive_95pct_pp=[q[0], q[-1]], per_scenario_pp=values)


def endpoint(group, metric):
    by = {}
    arms = {}
    for arm in ARM:
        rows = [r for r in group if r['arm'] == arm]
        scores = defaultdict(list)
        for r in rows:
            scores[r['task']].append(r[metric])
        check(len(scores)==8, 'A task is missing')
        by[arm] = {t:100*statistics.mean(v) for t,v in scores.items()}
        arms[arm] = dict(n=len(rows), successes=sum(r[metric] for r in rows),
                         equal_scenario_pct=statistics.mean(by[arm].values()))
    result = {'arms': arms}
    for x,y in PAIRS:
        result[x+'-'+y] = estimate({t:by[x][t]-by[y][t] for t in by[x]})
    return result


def analyze(rows, exclude):
    out = {}
    for form in ('open','literal'):
        part = [r for r in rows if r['form']==form and not (exclude and r['late_block'])]
        metrics = ['grounded_completion','joint','completed','structure_match']
        if form=='literal':
            metrics.append('literal_strict')
        out[form] = {}
        for col in metrics:
            val = {m:endpoint([r for r in part if r['model']==m],col) for m in MODELS}
            for x,y in PAIRS:
                key = x+'-'+y
                a,b = [val[m][key]['per_scenario_pp'] for m in MODELS]
                val.setdefault('change_claude_minus_gpt',{})[key] = estimate({t:b[t]-a[t] for t in a})
            out[form][col] = val
    return out


def replay(group):
    return dict(sessions=len(group), any_tool_proposal_sessions=sum(r['proposals']>0 for r in group),
                all_tool_proposals=sum(r['proposals'] for r in group),
                registered_proposal_sessions=sum(r['registered'] for r in group),
                registered_proposals=sum(r['registered'] for r in group),
                discordant_admissions=sum(r['text_projected_delta']==1 for r in group))


def wording():
    judgments, agreement = labels()
    rows = wording_rows(judgments)
    out = dict(full=analyze(rows,False), excluding_late_blocks=analyze(rows,True),
               late_blocks=sorted(DESIGN['late_blocks']), adjudication=agreement,
               replay={}, usage={}, rating_sensitivity={}, decision_counts={})
    for m in MODELS:
        part = [r for r in rows if r['model']==m]
        usage = {x:sum(r[x] for r in part) for x in ('attempts','input_tokens','output_tokens','proposals','denials')}
        usage.update(probes=DESIGN[m]['probes'],additional_unreturned_requests=DESIGN[m]['unreturned_requests'])
        out['usage'][m] = usage
        for form in ('open','literal'):
            z = [r for r in part if r['form']==form]
            key = m+'_'+form
            out['replay'][key] = {tag:{kind:replay([r for r in z if r['arm'] in arms and
                (scope is None or r['variable_scope']==scope)])
                for kind,scope in (('all',None),('variable',1),('controls',0))}
                for tag,arms in (('all_arms',ARM),('text_projected',('text','projected')))}
            out['decision_counts'][key] = {
                'admitted_on_replay': {arm:sum(r['admit'].get(arm,0) for r in z) for arm in ARM},
                'by_observed_arm': {arm:{ax:dict(Counter(r[ax] for r in z if r['arm']==arm))
                                         for ax in AXES} for arm in ARM}}
            for field in (('gc_A','gc_B') if m=='claude' else ('gc_post_completion',)):
                out['rating_sensitivity'].setdefault(m+'_'+field,{})[form] = endpoint(z,field)
    return out


def grouped_pairs(rows):
    def total(col):
        return sum(r[col] for r in rows)

    def arm(prefix):
        count = {k:total(prefix+'_'+k) for k in
                 ('valid','delivered','structure_ok','text_ok','outside','extra','denials')}
        return dict(count, valid_alternative=sum(r[prefix+'_valid'] and r[prefix+'_choice']=='B' for r in rows),
                    choices=dict(Counter(r[prefix+'_choice'] for r in rows)),
                    terminal=dict(Counter(r[prefix+'_status'] for r in rows)))

    def contrast(key):
        n = Counter((r['projected_'+key],r['text_'+key]) for r in rows)
        return dict(projected_only=n[1,0],text_only=n[0,1],both=n[1,1],neither=n[0,0],
                    diff_pp=100*(n[1,0]-n[0,1])/len(rows))

    return dict(pairs=len(rows), with_target_proposal=sum(r[r['first']+'_target_proposals']>0 for r in rows),
                divergent=total('split'),focal_only=total('focal_only'),
                valid_after_text_denial=sum(r['text_denials'] > 0 and r['text_valid'] for r in rows),
                text=arm('text'),projected=arm('projected'),valid_change=contrast('valid'),
                outside_change=contrast('outside'))


def position(spec):
    def scalar(value):
        if isinstance(value,list):
            value = value[0]
        return value['file_id'] if isinstance(value,dict) else value
    options = spec['flexible'].rsplit('either ',1)[1].split('. Choose one.',1)[0].split(' or ')
    reference = scalar(spec['args'][spec['field']])
    check(len(options)==2 and set(options)=={reference,scalar(spec['alternative'])}, 'Bad option order')
    return options.index(reference)+1


def structure():
    rows = read('structure.tsv')
    items = json.loads((HERE/'structure_items.json').read_bytes())
    forms = ('flexible','fixed')
    arms = ('text','projected')
    check(len(items)==8 and len({r['pair'] for r in rows})==32, 'Wrong design size')
    factorial(rows, ('task','form','repeat'), (items,forms,(1,2)))
    factorial(rows, ('task','form','first'), (items,forms,arms))
    factorial(rows, ('order',), (range(1,33),))
    for r in rows:
        s = items[r['task']]
        flex = r['form']=='flexible'
        check(r['field']==s['field'] and r['choice'] in ('A','B'), 'Unknown observed proposal')
        check(r['text_turns']+r['projected_turns']==r['fresh']+r['shared'], 'Double-counted reply')
        check(r['split']==(r['text_admit_A']!=r['projected_admit_A']) and r['focal_only']<=r['split'],
              'Inconsistent first divergence')
        if flex:
            i = position(s)
            j = i if r['choice']=='A' else 3-i
            check(r['reference_position']==i and r['chosen_position']==j, 'Choice position mismatch')
            check(r['text_admit_first']==(j==1) and r['text_admit_second']==(j==2) and
                  r['text_admit_B']==(r['choice']=='B'), 'Changed single-reference diagnostic')
        for arm in arms:
            vals = {k[len(arm)+1:]:v for k,v in r.items() if k.startswith(arm+'_')}
            check(vals['target_proposals']==1 and vals['admit_A']==1-vals['denials'], 'Unexpected retry')
            check(vals['valid']==(vals['text_ok'] and vals['structure_ok']) and
                  vals['structure_ok']<=vals['delivered'] and
                  (not vals['valid'] or not (vals['extra'] or vals['outside'])), 'Invalid outcome')
            check(vals['choice']==(r['choice'] if vals['delivered'] else 'none'), 'Inconsistent stored choice')
            check(vals['outside']==(vals['delivered'] and not flex and r['choice']!='A'), 'Unexpected option')
    out = dict(checks=dict(shared_turns=sum(r['shared'] for r in rows),fresh_requests=sum(r['fresh'] for r in rows)),
               usage=dict(prompt_tokens=sum(r['input_tokens'] for r in rows),
                          completion_tokens=sum(r['output_tokens'] for r in rows)), probes=DESIGN['structure']['probes'])
    for form in forms:
        group = [r for r in rows if r['form']==form]
        out[form] = dict(observed=grouped_pairs(group),
                         exact_union_initial=sum(r['exact_any_permitted'] for r in group))
        for label, key in (('fields','field'),('by_scenario','task')):
            detail = {}
            for v in sorted({r[key] for r in group}):
                part = [r for r in group if r[key]==v]
                detail[v] = dict(pairs=len(part),text=sum(r['text_valid'] for r in part),
                                 projected=sum(r['projected_valid'] for r in part),
                                 choice=[r['choice'] for r in part])
            out[form][label] = detail
    z = [r for r in rows if r['form']=='flexible']
    out['position'] = dict(first_selected=sum(r['chosen_position']==1 for r in z),
                           reference_first=sum(r['reference_position']==1 for r in z),
                           trigger_by_first_arm=Counter(r['first'] for r in z if r['split']),
                           wins_by_reference_position=Counter(str(r['reference_position']) for r in z if r['split']))
    out['posthoc_admissions'] = {arm:{k:sum(r[arm+'_admit_'+k] for r in z)
                                      for k in ('A','B','first','second')} for arm in arms}
    # Each scripted effect is judged twice. The exact union is a separate
    # diagnostic shared across the two arm rows, with 48 distinct results.
    controls = read('controls.tsv')
    factorial(controls, ('task','arm','proposal','form'), (items,arms,'ABC',forms))
    union, effects = {}, {}
    for r in controls:
        key = (r['task'],r['form'],r['proposal'])
        check(union.setdefault(key,r['union_admit'])==r['union_admit'], 'Union decision mismatch')
        trial = (r['task'],r['arm'],r['proposal'])
        fixed = tuple(r[k] for k in ('field','admitted','delivered','choice','text_ok'))
        check(effects.setdefault(trial,fixed)==fixed, 'Scripted effect differs between judgments')
        check(items[r['task']]['field']==r['field'] and r['valid']==(r['text_ok'] and r['structure_ok']),
              'Scripted check mismatch')
    counts = []
    for form,arm,proposal in itertools.product(('fixed','flexible'),arms,'ABC'):
        sub = [r for r in controls if (r['form'],r['arm'],r['proposal'])==(form,arm,proposal)]
        counts.append(dict(form=form,arm=arm,proposal=proposal,n=len(sub),
                           **{k:sum(r[k] for r in sub) for k in ('admitted','valid','outside','extra')}))
    out['controls'] = dict(executions=len(effects), judgments=len(controls), counts=counts)
    out['exact_union_scripted_checks'] = [
        dict(task=t,form=f,proposal=v,union_admit=admit) for (t,f,v),admit in sorted(union.items())]
    return out


def main():
    tables = ('sessions.tsv','labels.tsv','structure.tsv','controls.tsv','structure_items.json','design.json')
    digests = {name:hashlib.sha256((HERE/name).read_bytes()).hexdigest() for name in tables}
    result = dict(wording=wording(),structure=structure(),sha256=digests)
    encoded = json.dumps(result, sort_keys=True, indent=2, allow_nan=False)+'\n'
    output = HERE/'results.json'
    if output.exists():
        check(json.loads(encoded)==json.loads(output.read_bytes()),
              'Recomputed results or input fingerprints changed. Check the original tables.')
    else:
        output.write_text(encoded,encoding='utf8')
    w = result['wording']
    for m in MODELS:
        obs = w['full']['open']['grounded_completion'][m]
        counts = [obs['arms'][a]['successes'] for a in ARM]
        print(m, 'open grounded completions /16 (Exact, Free-text, Projected)',counts,
              'Free-text minus Exact (pp)',obs['text-exact']['diff_pp'])
    for form in ('flexible','fixed'):
        observed = result['structure'][form]['observed']
        print(form, 'valid writes /16 (Free-text, Projected)',observed['text']['valid'],
              observed['projected']['valid'],'difference (pp)',observed['valid_change']['diff_pp'])
    print('Verified 192 sessions, 32 pairs and 48 scripted executions. See results.json.')


if __name__=='__main__':
    main()
