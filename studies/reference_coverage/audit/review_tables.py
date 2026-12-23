"""Generate the tables for restored proposal judgments and the counts for Figure 2."""
from compare import matches_table


def table(columns, header, data, spacing=3):
    lines = [r'\small',r'\setlength{\tabcolsep}{'+str(spacing)+'pt}',
             r'\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}'+columns+r'@{}}',
             r'\toprule',header+r'\\',r'\midrule']
    for row in data:
        if row is None:
            lines.append(r'\midrule')
        else:
            assert len(row)==len(columns),row
            lines.append(' & '.join(map(str,row))+r' \\')
    return '\n'.join(lines+[r'\bottomrule',r'\end{tabular*}',''])


def counts(g):
    return [g['valid'],g['defect'],g['split']+g['unresolved']]


def render(report):
    all_views, cross = report['views'], report['overlap']
    base = all_views['AB']
    out = {}
    models = [('gpt','GPT-4o'),('claude','Haiku 4.5')]
    out['proposals'] = table('llrrr','Model & Source & Endorsed & Defect & Split',
        [[name,s]+counts(base[arm+'_'+model]) for model,name in models for arm,s in [('exact','E'),('text','T')]],2)
    evidence = [('Expanded A/B',base['exact']),('No prior read',base['exact_no_reads']),
                ('With C',all_views['C']['exact']),('Initial cards',all_views['initial']['exact'])]
    out['evidence_rounds'] = table('lrrrr','Evidence & Calls & Endorsed & Defect & Split',
                                   [[label,g['n']]+counts(g) for label,g in evidence],2)
    names = {'Exact':'Exact','Repeat':'Other repeat','Checklist':'Checklist','Free':'Free-text'}
    gates = []
    for key,title,policies in [('all','All 64',names),('no_reads','No prior read (45)',['Repeat','Checklist']),
                               ('exact','Originally blocked (32)',['Repeat','Checklist']),
                               ('T_pass','Passing T sessions (29)',['Checklist'])]:
        if gates:gates.append(None)
        g=base[key]
        for i,p in enumerate(policies):
            x=g[p]
            gates.append([title if i==0 else '',names[p],x['admitted'],
                          str(x['block_valid'])+'/'+str(g['valid']),
                          str(x['allow_defect'])+'/'+str(g['defect']),
                          str(x['allow_other'])+'/'+str(g['split'])])
    out['gates'] = table('llrrrr','Proposals & Check & Admitted & Endorsed blocked & Defects admitted & Disputed admitted',gates)
    tab,detail=[],[]
    for m,n in models:
        for key,group in cross[m]['delivered'].items():
            c=group['by_proposal']
            name = 'GPT recheck' if key=='reassessed' else n
            score = 'Reassessed' if key=='reassessed' else ('Original' if m=='gpt' else 'Resolved')
            passed = str(group['passed'])+'/16'
            assert c['unresolved']==0
            tab.append([name,passed,c['valid'],c['invalid'],c['split']])
            detail.append([n,score,passed,c['valid'],', '.join(group['defects']),c['split'],', '.join(group['failed'])])
    out['passing'] = table('lrrrr','Sessions & Pass & Endorsed & Defect & Split',
                           [tab[0],tab[2],[r'\textbf{Total}',r'\textbf{29/32}',*counts(base['T_pass'])],None,tab[1]],2)
    out['session_proposals'] = table('lllrlrl',r'''& & & \multicolumn{3}{c}{Drafts in passing sessions}&\\
\cmidrule(lr){4-6}
Model & Session scoring & Pass & Endorsed & Defect IDs & Split & Failed session IDs''',detail)
    out['blocked_coverage'] = matches_table(cross).replace('Valid E','Endorsed E')
    s=[]
    tasks=[('courier_window','Parcel'),('exhibit_review','Agenda'),('flyer_feedback','Flyer'),
           ('handover','Handover'),('room_correction','Room'),('sales_brief','Sales'),
           ('signoff_note','Sign-off'),('visitor_guide','Visitor guide')]
    for key,title in tasks+models:
        if key=='gpt':s.append(None)
        g=base[key]
        s.append([title,*counts(g)]+[g[a][b] for a in ['Repeat','Checklist']
                                     for b in ['block_valid','allow_defect','allow_other']])
    out['scenarios_review'] = table('lrrrrrrrrr',r'''&\multicolumn{3}{c}{Expanded A/B}&\multicolumn{3}{c}{Other repeat}&\multicolumn{3}{c}{Checklist}\\
\cmidrule(lr){2-4}\cmidrule(lr){5-7}\cmidrule(l){8-10}
Group & Pos. & Def. & Split & Miss & Admit def. & Admit split & Miss & Admit def. & Admit split''',s)
    cases=[('initial','Initial cards'),('AB','Expanded A/B'),('A','A alone'),('B','B alone'),
           ('C','With human C'),('strict_flyer','Strict flyer'),('no_claims','Imperatives apart'),('AI','Non-blind AI')]
    sensitivity=[]
    for key,name in cases:
        v=all_views[key]
        if key in ('A','strict_flyer'):sensitivity.append(None)
        sensitivity.append([name,*counts(v['all']),*counts(v['exact']),*counts(v['T_pass']),
                            v['all']['Checklist']['block_valid'],v['all']['Checklist']['allow_defect']])
    out['sensitivity'] = table('lrrrrrrrrrrr',r'''&\multicolumn{3}{c}{All 64}&\multicolumn{3}{c}{Blocked 32}&\multicolumn{3}{c}{Passing T (29)}&\multicolumn{2}{c}{Checklist}\\
\cmidrule(lr){2-4}\cmidrule(lr){5-7}\cmidrule(lr){8-10}\cmidrule(l){11-12}
Rating scheme & Pos. & Def. & Other & Pos. & Def. & Other & Pos. & Def. & Other & Miss & Admit def.''',sensitivity)
    e=base['exact']
    fields=dict(NumGood=e['valid'],NumBad=e['defect'],NumSplit=e['split'])
    for code,k in [('G','exact_gpt'),('H','exact_claude')]:
        fields[code+'Good']=base[k]['valid']
        fields[code+'Bad']=base[k]['defect']
    for p in names:
        fields[p+'Good']=e['valid']-e[p]['block_valid']
        fields[p+'Bad']=e[p]['allow_defect']
    out['replay_counts']=''.join('\\def\\eg'+key+'{'+str(n)+'}\n' for key,n in fields.items())
    return out
