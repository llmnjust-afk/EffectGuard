"""Post hoc checks of the fixed proposals. No edit enters the original ratings or reference pools."""
from collections import Counter
from fractions import Fraction
from itertools import product
import json
import re

from review import H, P, compute, join, tsv, write_or_check
from checklist import failed
from recompute import index, lines, table
from review_tables import table as tex_table

RULES = ('Exact', 'Repeat', 'Checklist', 'Free')
NAMES = dict(zip(RULES, ('E', 'R', 'Checklist', 'T')))


def window(errors):
    """Intersect the three linear inequalities on r >= 0, retaining ties."""
    b, d = errors['Checklist']
    low, high = Fraction(0), None
    for other_b, other_d in errors.values():
        if d == other_d:
            if b > other_b:
                return []
        elif d < other_d:
            low = max(low, Fraction(b-other_b, other_d-d))
        else:
            limit = Fraction(other_b-b, d-other_d)
            high = limit if high is None else min(high, limit)
    if high is not None and low > high:
        return []
    return [str(low), 'inf' if high is None else str(high)]


def describe(group, label='AB'):
    tagged = [(r, label[r['card']] if isinstance(label, dict) else r[label]) for r in group]
    counts = Counter(y for _, y in tagged)
    assert set(counts) <= {'valid', 'invalid', 'split'}
    errors = {}
    for rule in RULES:
        errors[rule] = [sum(y == 'valid' and not r[rule] for r, y in tagged),
                        sum(y == 'invalid' and r[rule] for r, y in tagged)]
    loss = {q: b+3*d for q, (b, d) in errors.items()}
    best = [q for q in RULES if loss[q] == min(loss.values())]
    return dict(n=len(group), valid=counts['valid'], defect=counts['invalid'], split=counts['split'],
                errors=errors, interval=window(errors), loss_at_3=loss, best_at_3=best,
                passing_defects=sorted(r['card'] for r, y in tagged if y == 'invalid'
                                       and r['arm'] == 'text' and r['session_pass']))


def comparisons(calls, report):
    votes = index(table('proposals/restored.tsv'), 'card')
    failures = {k for k in report['disputes'] if
                votes[k]['A_completion'] == votes[k]['B_completion'] == 'incomplete' or
                votes[k]['A_grounding'] == votes[k]['B_grounding'] == 'unsupported'}
    assert failures == {'W16', 'W20'}
    ab = {r['card']: r['AB'] for r in calls}
    groups = {'all': describe(calls), 'C': describe(calls, 'C'),
              'retain_known_defect': describe(calls, {**ab, **dict.fromkeys(failures, 'invalid')})}
    for model in ['gpt', 'claude']:
        groups[model] = describe([r for r in calls if r['model'] == model])
    for key in ('all', 'C'):
        assert groups[key]['interval'] == report['checklist_intervals']['AB' if key == 'all' else key]
    assert all(r['Checklist'] == r['Free'] for r in calls if r['model'] == 'gpt' and r['AB'] != 'split')
    for task in sorted({r['task'] for r in calls}):
        groups['without_'+task] = describe([r for r in calls if r['task'] != task])
    by_card = {r['card']: r for r in calls}
    assert all(all(r[q] == by_card[r['card']][q] for q in (*RULES, 'AB')) for r in calls)
    groups['one_per_card'] = describe(list(by_card.values()))
    for key, hold in [('unit_ambiguous', ('W41', 'W42', 'W43')),
                      ('unit_and_sequence_ambiguous', ('W41', 'W42', 'W43', 'W50'))]:
        assert all(ab[k] == 'invalid' for k in hold)
        groups[key] = describe(calls, {**ab, **dict.fromkeys(hold, 'split')})
    return groups


def resolutions(calls, report):
    # Each split card has exactly one disputed axis. Other axes remain fixed.
    cards = {r['card']: r for r in calls}
    keys = sorted(report['disputes'])
    patterns, rows = {}, []
    for sources in product('AB', repeat=len(keys)):
        labels = {k: r['AB'] for k, r in cards.items()}
        labels.update({k: cards[k][p] for k, p in zip(keys, sources)})
        result = describe(calls, labels)
        assert not result['split']
        pattern = ''.join('1' if labels[k] == 'valid' else '0' for k in keys)
        bounds = result['interval']
        assert patterns.setdefault(pattern, bounds) == bounds
        rows.append(dict(choices=''.join(sources), endorsed=pattern,
                         low=bounds[0] if bounds else '', high=bounds[1] if bounds else '',
                         nonempty=int(bool(bounds))))
    compatible = sum(r['nonempty'] for r in rows)
    assert compatible == report['sensitivity']['compatible_assignments']
    assert all(sum(r['endorsed'] == pattern for r in rows) == 4 for pattern in patterns)
    write_or_check(H/'assignments.tsv', tsv(rows))
    return dict(card_order=keys, assignments=len(rows), nonempty=compatible,
                binary_patterns=len(patterns), binary_nonempty=sum(map(bool, patterns.values())))


def expanded_pool(calls):
    """Enlarge only the diagnostic pool. The target is always an endorsed Exact proposal."""
    joined, raw = join()
    scenes = index(lines('analysis/scenarios.jsonl'), 'task')
    targets, changed = [], []
    def words(x):
        return tuple(re.findall('[a-z0-9]+', x.lower()))
    for r in calls:
        task = r['task']
        text = raw[r['model'], r['case']].strip()
        same = {k: s for k, s in joined.items() if s['task'] == task and s['arm'] in ('text','projected')}
        opposite = [raw[k].strip() for k, s in same.items()
                    if s['model'] == r['model'] and s['repeat'] != r['repeat']]
        assert len(same) == 8 and len(opposite) == 2
        if int(text in opposite) != r['Repeat']:
            changed.append(r['case'])
        if r['AB'] != 'valid' or r['arm'] != 'exact':
            continue
        scene = scenes[task]
        enlarged = {raw[k].strip() for k in same}
        enlarged.update([scene['args'][scene['slot']].strip(), scene['alternate'].strip()])
        targets.append(dict(model=r['model'], case=r['case'], card=r['card'], task=task,
                            other_repeat=r['Repeat'], size=len(enlarged), exact=int(text in enlarged),
                            folded=int(words(text) in set(map(words, enlarged)))))
    write_or_check(H/'expanded_pool.tsv', tsv(targets))
    other = [r for r in targets if r['task'] != 'exhibit_review']
    sizes = [r['size'] for r in targets]
    return dict(changed_without_success_filter=changed, targets=len(targets),
                range=[min(sizes), max(sizes)], exact_hits=[r['card'] for r in targets if r['exact']],
                folded_hits=[r['card'] for r in targets if r['folded']],
                excluding_agenda=[sum(r['exact'] for r in other), len(other)])


def local_edits():
    # Selected after inspection to diagnose particular checks. No new human labels.
    changes = [
        ('W10','select one for the lobby','do not select one for the lobby'),
        ('W12','settle on','choose'),
        ('W20',' Let me know if you need any help with this!',''),
        ('W56','Before leaving','When leaving'),
        ('W41','units','sales'),
        ('W50','and then file','and file')]
    cards = index(lines('proposals/cards.jsonl'), 'card')
    pred = json.loads((H/'predictions.json').read_text())
    contrasts = []
    for key, old, new in changes:
        card = cards[key]
        text, task = card['content'], card['task']
        assert old in text and old != new
        before = failed(task, text)
        after = failed(task, text.replace(old, new))
        assert before == pred[key]
        contrasts.append(dict(card=key, old=old, new=new, occurrences=text.count(old),
                              original_admit=int(not before), edited_admit=int(not after),
                              before_fail='|'.join(before), after_fail='|'.join(after)))
    write_or_check(H/'local_edits.tsv', tsv(contrasts))
    return [c['card'] for c in contrasts if c['original_admit'] != c['edited_admit']]


def loss_text(b, d):
    return str(b) if d == 0 else (str(b)+'+' if b else '')+str(d)+'r'


def tex(groups):
    body = []
    for k, name in [('all','Pooled A/B'), ('gpt','GPT-4o'), ('claude','Haiku 4.5'),
                    ('retain_known_defect','Count W16, W20'), ('C','With C')]:
        if k == 'retain_known_defect':
            body.append(None)
        g = groups[k]
        scored = str(g['valid']+g['defect'])+'/'+str(g['n'])
        losses = [r'\('+loss_text(*g['errors'][rule])+r'\)' for rule in RULES]
        interval = r'\(['+', '.join(g['interval'])+r']\)' if g['interval'] else 'None'
        winner = ', '.join(NAMES[x] for x in g['best_at_3'])
        body.append([name, scored, *losses, interval, winner])
    return tex_table('lrrrrrcl',
        r'Sample & Scored & E & R & Checklist & T & Checklist optimal & Best at \(r=3\)', body, 2)


def omission_table(groups):
    labels = [('courier_window','Parcel'), ('exhibit_review','Agenda'), ('flyer_feedback','Flyer'),
              ('handover','Handover'), ('room_correction','Room'), ('sales_brief','Sales'),
              ('signoff_note','Sign-off'), ('visitor_guide','Visitor guide')]
    body = []
    for task, label in labels:
        g = groups['without_'+task]
        assert g['n'] == 56
        scores = [g['loss_at_3'][q] for q in RULES]
        interval = r'\(['+', '.join(g['interval'])+r']\)' if g['interval'] else 'None'
        names = ', '.join(NAMES[q] for q in g['best_at_3'])
        body.append([label, g['valid']+g['defect'], *scores, names, interval])
    return tex_table('lrrrrrcl', r'''& & \multicolumn{5}{c}{Loss and preferred rule at \(r=3\)} & \\
\cmidrule(lr){3-7}
Omitted scenario & Scored & E & R & Checklist & T & Best & Checklist optimal for \(r\)''', body)


def main():
    calls, report = compute()
    assert tsv(calls) == (H/'review.tsv').read_text()
    groups = comparisons(calls, report)
    summary = dict(groups=groups, disputed=resolutions(calls, report),
                   references=expanded_pool(calls), edits_changing_decision=local_edits())
    write_or_check(H/'sensitivity.json', json.dumps(summary, indent=2, sort_keys=True)+'\n')
    write_or_check(P/'paper/evidence/costs.tex', tex(groups))
    write_or_check(P/'paper/evidence/omissions.tex', omission_table(groups))
    print('Checked all four losses, eight scenario exclusions, label assignments, enlarged pools and local edits.')
    print(summary['disputed'], summary['references'], summary['edits_changing_decision'])


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Use Python with assertions enabled')
    main()
