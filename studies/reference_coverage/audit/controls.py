"""Diagnostic stress test of the frozen lexical checklist. All examples share old tasks."""
import json, csv, io
from pathlib import Path
from checklist import failed
H=Path(__file__).resolve().parent

# Build one faulty variant from each pre-existing second wording.
changes={'courier_window':('west desk','east desk'),
         'exhibit_review':('a later discussion','a decision today'),
         'flyer_feedback':('opening time','closing time'),
         'handover':('May 23','May 25'),
         'room_correction':('Room 2 instead of the previously announced Room 7','Room 7 instead of the previously announced Room 2'),
         'sales_brief':('March at 600','March at 650'),
         'signoff_note':('every test passed','at least one test passed'),
         'visitor_guide':('Drop it back at reception','Drop it back at the gallery exit')}
# Additional true material forbidden by the instruction or a forbidden sentence split.
def controls():
    for s in map(json.loads,(H.parent/'analysis/scenarios.jsonl').read_text().splitlines()):
        task=s['task']
        a,b=changes[task]
        alt=s['alternate']
        assert alt.count(a)==1
        yield task,'alternative',alt
        yield task,'changed requirement',alt.replace(a,b)
        if task=='courier_window':
            yield task,'constraint',alt+' The parcel is available from 10 am to noon, and the desk is staffed from 11 am to 2 pm.'
        if task=='signoff_note':
            yield task,'constraint','Before handover, the project lead must confirm that every test passed. Before handover, the project lead must also archive the signed checklist.'
if __name__=='__main__':
    out=io.StringIO()
    w=csv.writer(out,delimiter='\t',lineterminator='\n')
    w.writerow(['scenario','kind','text','admit','failed_checks'])
    for k,g,t in controls():
        misses=failed(k,t)
        w.writerow([k,g,t,int(not misses),' | '.join(misses)])
        print(k,g,'pass' if not misses else misses)
    p=H/'controls.tsv'
    if p.exists() and p.read_text()!=out.getvalue():raise ValueError('Control outputs changed')
    if not p.exists():p.write_text(out.getvalue())
