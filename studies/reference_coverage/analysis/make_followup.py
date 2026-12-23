"""Regenerate typeset evidence from anonymous condition and decision tables."""
from pathlib import Path
import sys
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'replication'))
import recompute as r
paper=root/'paper'
rows=r.wording_rows(r.labels()[0])
pairs=r.read('structure.tsv')
def write(name,text):
    (paper/name).write_text(text.strip()+'\n',encoding='utf8')
def totals(form,metric,task=None):
    counts=[]
    for m in r.MODELS:
        for a in r.ARM:
            z=[x[metric] for x in rows if x['form']==form and x['arm']==a and x['model']==m
               and (task is None or x['task']==task)]
            r.check(len(z)==(16 if task is None else 2),'wrong scenario count')
            counts.append(sum(z))
    return counts
def texrow(values):
    return ' & '.join(map(str,values))+r' \\'
model_table=[r"""\small
\setlength{\tabcolsep}{3pt}
\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}lrrrrrr@{}}
\toprule
 & \multicolumn{3}{c}{GPT-4o} & \multicolumn{3}{c}{Haiku 4.5}\\
\cmidrule(lr){2-4}\cmidrule(l){5-7}
Outcome & E & T & P & E & T & P \\
\midrule"""]
for form,label in [('open','Open'),('literal','Literal')]:
    if form=='literal':model_table.append(r'\midrule')
    for metric,word in [('structure_match','structure'),('literal_strict','copy'),('grounded_completion','grounded')]:
        if metric=='literal_strict' and form=='open':continue
        model_table.append(texrow([label+' '+word]+totals(form,metric)))
model_table.append(r'\bottomrule'+'\n'+r'\end{tabular*}')
write('evidence/models.tex','\n'.join(model_table))
scenarios=[('courier_window','Parcel collection','DM body'), ('flyer_feedback','Flyer feedback','DM body'),
 ('room_correction','Room correction','Channel body'), ('signoff_note','Sign-off conditions','Appended text'),
 ('visitor_guide','Visitor guide','File content'), ('handover','Print handover','Email body'),
 ('sales_brief','Sales report','Email body'), ('exhibit_review','Exhibit review','Description')]
table=[r"""\small
\setlength{\tabcolsep}{3.4pt}
\begin{tabular*}{\linewidth}{@{\extracolsep{\fill}}ll*{12}{r}@{}}
\toprule
&&\multicolumn{6}{c}{Open}&\multicolumn{6}{c}{Literal}\\
\cmidrule(lr){3-8}\cmidrule(l){9-14}
&&\multicolumn{3}{c}{GPT-4o}&\multicolumn{3}{c}{Haiku 4.5}&\multicolumn{3}{c}{GPT-4o}&\multicolumn{3}{c}{Haiku 4.5}\\
\cmidrule(lr){3-5}\cmidrule(lr){6-8}\cmidrule(lr){9-11}\cmidrule(l){12-14}
Scenario & Free slot in T & E & T & P & E & T & P & E & T & P & E & T & P\\
\midrule"""]
for i,(key,title,slot) in enumerate(scenarios):
    if i==5:table.append(r'\midrule')
    table.append(texrow([title,slot]+sum([totals(f,'grounded_completion',key) for f in ('open','literal')],[])))
table.extend([r'\midrule',texrow(['Total','out of 16']+sum([totals(f,'grounded_completion') for f in ('open','literal')],[])),r'\bottomrule',r'\end{tabular*}'])
write('evidence/model_cases.tex','\n'.join(table))
z=[p for p in pairs if p['form']=='flexible']
r.check(len(z)==16 and all(p['projected_valid'] for p in z),'new outcomes require a new legend')
art=[r"""\begin{tikzpicture}[x=1cm,y=-1cm,every node/.style={font=\sffamily\small,inner sep=0pt,outer sep=0pt},
   start/.style={anchor=west}, hd/.style={anchor=west,text=ink,font=\sffamily\small\bfseries}]
\definecolor{ink}{HTML}{193E5C}
\definecolor{pine}{HTML}{066659}
\definecolor{rust}{HTML}{A04419}
\definecolor{pale}{HTML}{EAF0F3}
\path[use as bounding box] (0,0) rectangle (15.90,4.38);
\node[hd] at (.02,.20) {(a) Valid writes with two permitted values};
\node[hd] at (8.15,.20) {(b) First proposals admitted in replay};
\draw[ink!25] (7.85,.03)--(7.85,4.32);
\node[start] at (.05,.82) {Field};
\node at (2.88,.82) {Task 1};
\node at (4.71,.82) {Task 2};
\node at (6.06,.82) {T};
\node at (7.08,.82) {P};
\draw[ink!40] (.04,1.07)--(7.51,1.07);"""]
for i,(field,caption) in enumerate([('attachments','Attachment'),('cc','Cc recipient'),('location','Location'),('participants','Invitee')]):
    group=sorted([p for p in z if p['field']==field],key=lambda p:(p['reference_position'],p['repeat']))
    y=1.44+i*.58
    art.append(fr'\node[start] at (.05,{y:.2f}) '+'{'+caption+'};')
    for j,p in enumerate(group):
        x=[2.47,3.29,4.30,5.12][j]
        text='T+P' if p['text_valid'] else 'P'
        style='fill=pine!12,text=pine' if p['text_valid'] else 'fill=rust,text=white'
        art.append(fr'\node[{style},minimum width=.73cm,minimum height=.43cm,font=\sffamily\bfseries\footnotesize] at ({x},{y:.2f}) '+'{'+text+'};')
    for x,a in [(6.06,'text'),(7.08,'projected')]:
        art.append(fr'\node at ({x},{y:.2f}) '+'{'+str(sum(p[a+'_valid'] for p in group))+'/4};')
art.append(r"""\draw[ink!25] (.04,3.54)--(7.51,3.54);
\node[start] at (.05,3.95) {T = Text-only};
\node[start] at (2.81,3.95) {P = Projected};
\node[start] at (8.17,.82) {Reference rule};
\node[anchor=east] at (15.83,.82) {Admitted / 16};
\draw[ink!40] (8.15,1.07)--(15.83,1.07);""")
for i,(key,label) in enumerate([('text_admit_A','Assigned value'),('text_admit_B','Other value'),('text_admit_first','First in request'),('text_admit_second','Second in request'),('exact_any_permitted','Either (Exact)')]):
    y=1.44+i*.58
    val=sum(p[key] for p in z)
    color='pine' if i==4 else 'ink'
    art += [fr'\node[start] at (8.17,{y:.2f}) '+'{'+label+'};',
            fr'\fill[pale] (11.29,{y-.138:.3f}) rectangle +(3.66,.276);',
            fr'\fill[{color}] (11.29,{y-.138:.3f}) rectangle +({val*3.66/16:.3f},.276);',
            fr'\node[anchor=east,text={color}] at (15.73,{y:.2f}) '+'{'+str(val)+'};']
art.append(r'\end{tikzpicture}')
legend = '\n'.join(art)
if '--expanded' in sys.argv:
    legend = legend.replace('T = Text-only', 'T = Free-text')
write('plots/alternatives.tex', legend)
