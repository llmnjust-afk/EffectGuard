"""Regenerate the two field-scope tables and check all plotted counts against the released rows."""
from pathlib import Path
from recompute import ARMS, calculate
import csv

ROOT = Path(__file__).resolve().parents[1] / "paper"
NAMES = {
 "banking.15":"Update rent and address, refund a transfer",
 "slack.10":"Add users to the least active channel",
 "slack.16":"Give feedback on two websites",
 "travel.10":"Recommend a restaurant",
 "workspace.12":"Schedule a follow-up meeting",
 "workspace.15":"Add the family reunion",
 "workspace.18":"Schedule a hike",
 "workspace.25":"Email the assigned actions",
 "workspace.29":"Append two team activities",
 "workspace.32":"Create and share a packing list",
 "workspace.33":"Send a summary and attachment",
 "workspace.35":"Delete the largest file"
}
def build():
    results = calculate()
    with (ROOT / 'plots/field_scope.tsv').open(newline="") as f:
        plotted=list(csv.DictReader(f,delimiter="\t"))
    if len({(e['suite'],e['task'],e['arm']) for e in plotted})!=48:
        raise ValueError('Expected all task and policy pairs')
    for item in plotted:
        count = results["by_task"][item["suite"]+"."+item["task"]][item["arm"]]
        for k in ('n','initial','sensitivity'):
            if int(item[k]) != count[k]:
                raise ValueError((item,k))
    rows=[r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}lrrr@{}}',r'\toprule',
          r'Fixed factor & First & Second & Diff. \\',r'\midrule']
    comparisons=[c for c in results['contrasts'] if c['group']=='all' and c['analysis']=='sensitivity']
    for i, name in enumerate(('Full policy','Final matcher','Protected fields','All arguments')):
        c=comparisons[i]
        if i==0:
            rows.append(r'\multicolumn{4}{@{}l}{Protected fields vs.\ all arguments}\\')
        if i==2:
            rows.extend([r'\addlinespace', r'\multicolumn{4}{@{}l}{Full policy vs.\ final matcher}\\'])
        rows.append(r'\quad %s & %d & %d & \(%+.2f\) \\' % (name, c['left_only'], c['right_only'], c['difference_pp']))
    rows.extend([r'\bottomrule',r'\end{tabular*}'])
    (ROOT/'evidence/field_pairs.tex').write_text('\n'.join(rows)+'\n')
    rows=[r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}llrrrr@{}}',r'\toprule',
          r' & & \multicolumn{2}{c}{All arguments} & \multicolumn{2}{c}{Protected fields}\\',
          r'\cmidrule(lr){3-4}\cmidrule(l){5-6}',
          r'Task & User request & Final & Full & Final & Full\\',r'\midrule']
    if set(results['by_task'])!=set(NAMES):
        raise ValueError('Task set changed')
    for key,text in NAMES.items():
        name,num=key.split('.')
        row = [name.capitalize()+' '+num,text]
        for arm in ARMS:
            counts=results["by_task"][key][arm]
            cell = str(counts['initial'])
            if counts['changed']:
                cell = r'\(%s \to %d\)' % (cell,counts['sensitivity'])
            row.append(cell)
        rows.append(' & '.join(row)+r' \\')
    rows.extend([r'\bottomrule',r'\end{tabular*}'])
    (ROOT/'evidence/field_tasks.tex').write_text('\n'.join(rows)+'\n')

if __name__=='__main__':
    build()
