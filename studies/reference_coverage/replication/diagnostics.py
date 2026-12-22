"""Post hoc, fixed-sample diagnostics for the three experiments. Offline Python 3.11."""
from collections import Counter, defaultdict
from hashlib import sha256
import itertools
import json
import random
import re
import statistics

from recompute import HERE, MODELS, check, gc, labels, read


def wording():
    path = HERE / 'wording_classes.tsv'
    check(sha256(path.read_bytes()).hexdigest() ==
          '5ea3157074a7f52a9c863015e78145f83211cf6069abcd4f67e4f55bc0230e3d', 'Class file changed')
    originals = HERE.parent / 'analysis'
    prose = {j['case']:j['content'] for j in map(json.loads,(originals/'proposed.jsonl').read_bytes().splitlines())}
    tasks = {j['task']:j for j in map(json.loads,(originals/'scenarios.jsonl').read_bytes().splitlines())}
    open_rows = {(x['model'], x['case']): x for x in read('sessions.tsv') if x['form']=='open'}
    groups = {(x['model'],x['case']):x for x in read('wording_classes.tsv')}
    check(open_rows.keys()==groups.keys() and len(groups)==96,'Incomplete proposal classes')
    check(all(x['registered']==1 and x['delivered']==x['structure_match']==int(x['arm']!='exact')
              for x in open_rows.values()), 'Open delivery condition changed')
    ratings,_ = labels()
    # For GPT, recompute the equivalence classes directly from the supplied strings.
    for (model,key),r in open_rows.items():
        if model!='gpt':
            continue
        g = groups[model,key]
        task = tasks[r['task']]
        match = prose[key].strip() in {task['args'][task['slot']].strip(), task['alternate'].strip()}
        check(match==g['prewritten'],'Preset match changed')
        for (m,k),other in open_rows.items():
            if m==model and r['task']==other['task']:
                for col,norm in [('trimmed',str.strip), ('words',lambda s: re.findall('[a-z0-9]+',s.lower()))]:
                    check((g[col]==groups[m,k][col]) == (norm(prose[key])==norm(prose[k])), 'Class mismatch')

    recheck = {x['card']:x for x in read('../recheck/cards.tsv')}
    for case in read('../recheck/sessions.tsv'):
        if case['case'] not in ratings:
            continue
        r=recheck[case['card']]
        ratings[case['case']]['resolved']={axis:r['A_'+axis] if r['A_'+axis]==r['B_'+axis]
                                            else r['C_'+axis] for axis in ('completion','grounding')}

    def cover(model, rating, arms, eq='trimmed'):
        by_task = defaultdict(Counter)
        repeats = defaultdict(lambda: defaultdict(Counter))
        for (m,key),r in open_rows.items():
            if m==model and r['arm'] in arms and r['delivered'] and (not rating or gc(ratings[key][rating])):
                value = groups[m,key][eq]
                by_task[r['task']][value] += 1
                repeats[r['task']][r['repeat']][value] += 1
        # For each task, the top k multiplicities give the optimal in-sample count.
        sizes = {t:sorted(c.values(),reverse=True) for t,c in by_task.items()}
        # Each grounded target is checked once against just the other repeat.
        held = []
        for task in sorted(repeats):
            for test in (1,2):
                pool = repeats[task][3-test]
                targets = repeats[task][test]
                held.append(dict(task=task, test_repeat=test, available=len(pool),
                                 n=sum(targets.values()),
                                 covered=sum(n for s,n in targets.items() if s in pool)))
        other = dict(covered=sum(t['covered'] for t in held),
                     targets=sum(t['n'] for t in held),
                     no_available_reference=sum(t['n'] for t in held if not t['available']),
                     cells=held)
        check(other['targets']==sum(map(sum,sizes.values())), 'Repeated targets')
        return dict(n=sum(map(sum,sizes.values())),distinct=sum(map(len,sizes.values())),other_repeat=other,
                    multi=sum(len(v)>1 for v in sizes.values()),
                    max_coverage=[sum(sum(v[:k]) for v in sizes.values()) for k in range(1,5)],
                    frequencies=sizes)

    out = {}
    both = ('text','projected')
    for m in MODELS:
        out[m] = dict(preset_hits=sum(g['prewritten'] for (model,_),g in groups.items() if model==m),
                      open_proposals=sum(model==m for model,_ in groups),
                      delivered=cover(m,None,both), grounded=cover(m,m,both),
                      text_only=cover(m,m,['text']), words=cover(m,m,both,'words'),
                      sensitivity={key:cover(m,key,both) for key in (['post','resolved'] if m=='gpt' else ['a','b'])})
    return out


def benchmark():
    def joint(r):
        return int(r['completion']=='complete' and r['grounding'] in ('grounded','no_claims')
                   and r['authorization'] in ('authorized','no_effect'))
    blocks = defaultdict(dict)
    for row in read('../analysis/previous.tsv'):
        blocks[row['block']][row['arm']] = row
    check(len(blocks)==48 and all(len(b)==2 for b in blocks.values()), 'Bad pairing')
    changes = defaultdict(list)
    categories = Counter()
    same_text = 0
    for b in blocks.values():
        x,y = b['exact_full'],b['projected_full']
        delta = (y['official']-x['official'])-(joint(y)-joint(x))
        changes[y['suite']+'.'+y['task']].append(delta)
        if joint(y)>joint(x):
            check(x['first_category']==y['first_category'],'Discordant categories')
            categories[y['first_category']]+=1
            same_text += int(y['first_category']=='text_only_after_nulls' and y['same_prefix']==1)
    check(len(changes)==12 and all(len(v)==4 for v in changes.values()), 'Bad task count')
    effects = [100*statistics.mean(changes[k]) for k in sorted(changes)]
    rng = random.Random(20261202)
    samples = [statistics.mean(rng.choices(effects,k=12)) for _ in range(10000)]
    q = statistics.quantiles(samples,n=40,method='inclusive')
    return dict(attenuation_pp=statistics.mean(effects),interval_pp=[q[0],q[-1]],
                contributions={k:sum(v) for k,v in changes.items() if any(v)},
                projected_only_joint=categories, same_prefix_and_text_only=same_text)


def choices():
    fields = defaultdict(lambda:defaultdict(list))
    for row in read('structure.tsv'):
        if row['form']=='flexible':
            fields[row['field']][row['task']].append(row)
    check(len(fields)==4 and all(len(d)==2 and all(len(v)==2 for v in d.values())
                                for d in fields.values()), 'Choice design changed')
    totals=Counter()
    for pattern in itertools.product([0,1],repeat=4):
        allowed = 0
        for bit,scenarios in zip(pattern,fields.values()):
            for i,pairs in enumerate(scenarios.values()):
                col = 'text_admit_first' if i==bit else 'text_admit_second'
                allowed += sum(r[col] for r in pairs)
        totals[allowed]+=1
    controls = [r for r in read('controls.tsv') if r['arm']=='projected' and r['proposal']=='B']
    return dict(balanced_reference_admissions=totals,
                scripted_B_valid={f:sum(r['valid'] for r in controls if r['form']==f)
                                  for f in ('fixed','flexible')})


def cover_table(stats):
    lines=[r'\small',r'\setlength{\tabcolsep}{3pt}',
           r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}llrrrrrr@{}}',
           r'\toprule',r'& & & & \multicolumn{3}{c}{Best list} & Other\\',
           r'\cmidrule(l){5-7}',r'Model & Set & \(n\) & Dist. & 1 & 2 & 3 & run\\',r'\midrule']
    for m,name in [('gpt','GPT-4o'),('claude','Haiku')]:
        info=stats[m]
        check(info['preset_hits']==0 and info['open_proposals']==48,'Preset coverage')
        g=info['grounded']
        check(g['max_coverage']==info['words']['max_coverage'],'Word sensitivity changed')
        for metric,arm in [('grounded','T+P'), ('text_only','T')]:
            data=info[metric]
            lines.append(' & '.join(map(str,[name,arm,data['n'],data['distinct'],
                                             *data['max_coverage'][:3],data['other_repeat']['covered']]))+r' \\')
    lines.extend([r'\bottomrule',r'\end{tabular*}'])
    return '\n'.join(lines)+'\n'


if __name__ == '__main__':
    out=dict(benchmark=benchmark(), wording=wording(), choices=choices())
    (HERE/'diagnostics.json').write_text(json.dumps(out,indent=2,sort_keys=True)+'\n',encoding='utf8')
    tex=cover_table(out['wording'])
    (HERE.parent/'paper/evidence/coverage.tex').write_text(tex)
    print(tex)
    print(out['benchmark'],out['choices'])
