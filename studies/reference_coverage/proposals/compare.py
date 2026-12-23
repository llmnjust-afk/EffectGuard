"""Post hoc joins of proposal and session outcomes, plus direct comparisons of released text."""
from collections import Counter
import csv
import sys
from hashlib import sha256
from itertools import combinations
import json
import re

from recompute import AXES, D, P, MODELS, classify, index, lines, read_inputs, table


def resolve(row, a, b, c):
    result = []
    for x in AXES:
        u, v = (row[p+'_'+x] for p in (a,b))
        result.append(u if u==v else row[c+'_'+x])
    assert all(result)
    return tuple(result)


def positive(pair):
    return pair == ('complete','grounded')


def join():
    cards, votes, links, subset = read_inputs()
    sessions = index([r for r in table('replication/sessions.tsv') if r['form']=='open'], 'model','case')
    labels = index(table('replication/labels.tsv'),'case')
    followup = index(table('recheck/sessions.tsv'),'case')
    returns = index(table('recheck/cards.tsv'),'card')
    classes = index(table('replication/wording_classes.tsv'),'model','case')
    scenes = index(lines('analysis/scenarios.jsonl'),'task')
    projected = index(lines('replication/claude_projected.jsonl'),'case')
    originals = index(lines('analysis/proposed.jsonl'),'case')
    assert sha256((P/'replication/claude_projected.jsonl').read_bytes()).hexdigest() == \
        '871f52f01d10006b84e5efaa4bef0c82936701b8d0de4dfad99211bae5494c00'
    assert len(sessions)==96 and set(sessions)==set(classes)
    assert len(projected)==16 and set(projected)=={k for (m,k),s in sessions.items()
                                                  if m=='claude' and s['arm']=='projected'}
    raw, joined = {}, {}
    for key, s in sorted(sessions.items()):
        m, case = key
        r = labels[case]
        if m=='gpt':
            primary = tuple(r['gpt_'+x] for x in AXES)
            reassessed = resolve(returns[followup[case]['card']],'A','B','C')
        else:
            primary = resolve(r,'claude_a','claude_b','decision')
            reassessed = None
        assert int(s['structure_match']) == int(s['delivered']) == int(s['arm']!='exact')
        assert s['registered']=='1'
        card, status, reads = '', '', ''
        if key in links:
            assert s==subset[key]
            card = links[key]['card']
            v = votes[card]
            status = 'split' if any(v['A_'+x]!=v['B_'+x] for x in AXES) else classify(
                v['A_completion'], v['A_grounding'])
            raw[key] = cards[card]['content']
            reads = int(links[key]['prior_reads'])
        else:
            assert s['arm']=='projected'
            raw[key] = (originals if m=='gpt' else projected)[case]['content']
        joined[key] = dict(model=m,case=case,task=s['task'],repeat=s['repeat'],arm=s['arm'],
                           card=card,prior_reads=reads,consensus=status,
                           session_completion=primary[0],session_grounding=primary[1],
                           session_pass=int(positive(primary)),
                           reassessed_pass=int(positive(reassessed)) if reassessed else '')
        scene = scenes[s['task']]
        preset = {scene['args'][scene['slot']].strip(),scene['alternate'].strip()}
        assert int(classes[key]['prewritten']) == int(raw[key].strip() in preset)
    # All matching in this script uses actual strings. The labels in the older
    # equality table may only be compared within one model and one scenario.
    for a,b in combinations(joined,2):
        if a[0]!=b[0] or joined[a]['task']!=joined[b]['task']:
            continue
        for field,norm in [('trimmed',str.strip), ('words',lambda s: re.findall('[a-z0-9]+',s.lower()))]:
            assert (classes[a][field]==classes[b][field]) == (norm(raw[a])==norm(raw[b]))
    return joined, raw


def cross_counts(group, label):
    assert len(group)==16 and all(r['arm']=='text' for r in group)
    passes = [r for r in group if r[label]==1]
    fails = [r for r in group if r[label]==0]
    assert len(passes)+len(fails)==16
    return dict(n=len(group), passed=len(passes), by_proposal=Counter(r['consensus'] for r in passes),
                defects=sorted(r['card'] for r in passes if r['consensus']=='invalid'),
                failed=sorted(r['card'] for r in fails),
                failed_by_proposal=Counter(r['consensus'] for r in fails))


def subset_counts(group):
    good = [r for r in group if r['consensus']=='valid']
    return dict(calls=len(group),valid=len(good),scenarios=len({r['task'] for r in group}),
                with_valid=len({r['task'] for r in good}),cards=len({r['card'] for r in group}),
                valid_cards=len({r['card'] for r in good}),by_proposal=Counter(r['consensus'] for r in group))


def compare_text(joined,raw,targets,bank,other):
    details = []
    for key in targets:
        t = joined[key]
        eligible = [k for k in bank if joined[k]['task']==t['task'] and k[0]==key[0]
                    and (not other or joined[k]['repeat']!=t['repeat'])]
        assert key not in eligible
        matches = [k for k in eligible if raw[key].strip()==raw[k].strip()]
        details.append(dict(model=key[0],case=key[1],card=t['card'],available=len(eligible),
                            hit=int(bool(matches)),references=[k[1] for k in eligible],matches=[k[1] for k in matches]))
    return dict(n=len(targets), hits=sum(d['hit'] for d in details),
                empty=sum(d['available']==0 for d in details),
                hit_cards=sorted({d['card'] for d in details if d['hit'] and d['card']}), targets=details)


def calculate(joined,raw):
    out = {}
    for m in MODELS:
        group = {k:r for k,r in joined.items() if k[0]==m}
        delivered = [r for r in group.values() if r['arm']=='text']
        cross = dict(primary=cross_counts(delivered,'session_pass'))
        if m=='gpt':
            cross['reassessed'] = cross_counts(delivered,'reassessed_pass')
        exact = [r for r in group.values() if r['arm']=='exact']
        targets = [k for k,r in group.items() if r['arm']=='exact' and r['consensus']=='valid']
        coverage = {}
        for name,arms in [('T',('text',)),('TP',('text','projected'))]:
            bank = [k for k,r in group.items() if r['arm'] in arms and r['session_pass']]
            coverage[name] = dict(
                successful=compare_text(joined,raw,bank,bank,True),
                blocked=compare_text(joined,raw,targets,bank,True),
                blocked_both_repeats=compare_text(joined,raw,targets,bank,False))
        out[m] = dict(delivered=cross, exact=subset_counts(exact),
                      no_prior_reads=subset_counts([r for r in exact if r['prior_reads']==0]),
                      coverage=coverage)
        if m=='gpt':
            # Change only reference eligibility. Keep Exact targets and proposal ratings fixed.
            bank = [k for k,r in group.items() if r['arm'] in ('text','projected') and r['reassessed_pass']]
            out[m]['reassessed_TP'] = dict(successful=compare_text(joined,raw,bank,bank,True),
                                           blocked=compare_text(joined,raw,targets,bank,True))
    return out


def cross_table(data):
    rows = [r'\small',r'\setlength{\tabcolsep}{3pt}',
            r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}llrrrrrl@{}}',r'\toprule',
            r' & & & \multicolumn{4}{c}{Proposal ratings among session passes} & \\',
            r'\cmidrule(lr){4-7}',
            r'Model & Session scoring & Pass & Valid & Invalid (card) & Unclear & Split & Failed sessions \\',
            r'\midrule']
    for m,name in zip(MODELS,['GPT-4o','Haiku']):
        for key,row in data[m]['delivered'].items():
            rating = 'Reassessed' if key=='reassessed' else ('Original' if m=='gpt' else 'Resolved')
            c = row['by_proposal']
            assert sum(c.values())==row['passed']
            defect=str(c['invalid'])+' ('+', '.join(row['defects'])+')'
            fields = [name,rating,str(row['passed'])+'/16',c['valid'],defect,c['unresolved'],c['split'],', '.join(row['failed'])]
            rows.append(' & '.join(map(str,fields))+r' \\')
    return '\n'.join(rows+[r'\bottomrule',r'\end{tabular*}',''])


def matches_table(data):
    rows = [r'\small',r'\setlength{\tabcolsep}{2pt}',
            r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}llrr@{}}',r'\toprule',
            r'Target & Sources & GPT-4o & Haiku \\',r'\midrule']
    for kind,title,pool in [('successful','Passed T+P','TP'),('blocked','Valid E','TP'),('blocked','Valid E','T')]:
        cells = [title, 'T+P' if pool=='TP' else 'T']
        for m in MODELS:
            entry = data[m]['coverage'][pool][kind]
            cells.append(str(entry['hits'])+'/'+str(entry['n']))
        rows.append(' & '.join(cells)+r' \\')
    return '\n'.join(rows+[r'\bottomrule',r'\end{tabular*}',''])


def main():
    if not __debug__:
        raise RuntimeError('Run without optimization to check the inputs.')
    joined, raw = join()
    data = calculate(joined,raw)
    with (D/'crosswalk.tsv').open('w',newline='',encoding='utf8') as f:
        writer=csv.DictWriter(f,fieldnames=list(next(iter(joined.values()))),delimiter='\t',lineterminator='\n')
        writer.writeheader()
        writer.writerows(r for r in joined.values() if r['card'])
    (D/'comparison.json').write_text(json.dumps(data,sort_keys=True,indent=2)+'\n')
    # The expanded review generates these tables after joining the restored evidence.
    if '--expanded' not in sys.argv:
        (P/'paper/evidence/session_proposals.tex').write_text(cross_table(data))
        (P/'paper/evidence/blocked_coverage.tex').write_text(matches_table(data))
    print('Checked 96 open texts and joined 64 rated proposals.')
    print('Valid blocked calls with another-repeat matches',
          {m:data[m]['coverage']['TP']['blocked']['hits'] for m in MODELS})


if __name__=='__main__':
    main()
