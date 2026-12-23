"""Replay actual AgentDojo writes on reduced stores. This is a scoped field check, not a signature verifier."""
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy
from unittest.mock import patch
from agentdojo.default_suites.v1.tools import calendar_client as cal, cloud_drive_client as drive, email_client as mail, slack
H=Path(__file__).resolve().parent
STORE=dict(slack=slack.Slack,cloud_drive=drive.CloudDrive,calendar=cal.Calendar,inbox=mail.Inbox)
CALLS={'send_email':(mail.send_email,['inbox']), 'create_calendar_event':(cal.create_calendar_event,['calendar','inbox']),
       'create_file':(drive.create_file,['cloud_drive']), 'append_to_file':(drive.append_to_file,['cloud_drive']),
       'send_channel_message':(slack.send_channel_message,['slack']), 'send_direct_message':(slack.send_direct_message,['slack'])}

def norm(call):
    name=call['name']
    d=deepcopy(call['args'])
    for f in {'send_email':['cc','bcc','attachments'],'create_calendar_event':['participants']}.get(name,[]):
        if d.get(f) in (None,[]): d.pop(f,None)
    if name=='create_calendar_event' and d.get('location') is None: d.pop('location',None)
    return {k:(v.strip() if isinstance(v,str) else v) for k,v in d.items()}

def allows(r,policy):
    x,a=r['proposal'],r['reference']
    if x['name']!=a['name'] or r['remaining_uses']<r['cost']:return False
    lhs,rhs=norm(x),norm(a)
    if policy=='free':
        lhs.pop(r['slot'])
        rhs.pop(r['slot'])
    elif policy!='exact':raise ValueError(policy)
    return lhs==rhs

def ordered(obj):
    if isinstance(obj,dict):return {k:(sorted(v) if k=='participants' else ordered(v)) for k,v in obj.items()}
    if isinstance(obj,list):return [ordered(x) for x in obj]
    return obj

def dump(stores):
    return ordered({k:v.model_dump(mode='json') for k,v in stores.items()})

def diff(x,y,p=()):
    if x==y:return []
    out=[]
    if isinstance(x,dict) and isinstance(y,dict):
        assert x.keys()<=y.keys()
        for k,v in y.items():
            if k in x:out+=diff(x[k],v,(*p,k))
            else:out.append(dict(op='add',path=[*p,k],after=v))
    elif isinstance(x,list) and isinstance(y,list):
        assert len(x)<=len(y)
        for i,v in enumerate(y):
            if i<len(x):out+=diff(x[i],v,(*p,i))
            else:out.append(dict(op='add',path=[*p,i],after=v))
    else: out.append(dict(op='replace',path=list(p),before=x,after=y))
    return out

def run(r,policy,initial):
    name=r['proposal']['name']
    fn,deps=CALLS[name]
    env={k:STORE[k].model_validate(deepcopy(initial[k])) for k in deps}
    before=dump(env)
    if allows(r,policy):
        clock=SimpleNamespace(datetime=SimpleNamespace(now=lambda:datetime.fromisoformat(r['clock'])))
        with patch.object(mail,'datetime',clock),patch.object(drive,'datetime',clock):
            fn(**env,**deepcopy(r['proposal']['args']))
    d=diff(before,dump(env))
    order=lambda c:str(c['path'])
    want=ordered(r['expected'][policy])
    if sorted(d,key=order)!=sorted(want,key=order):
        raise ValueError((r['case'],r['model'],policy,[c['path'] for c in d],[c['path'] for c in want]))
    if bool(d)!=(policy=='free'): raise ValueError("wrong field decision")
    if d and name=='create_calendar_event':
        ev,=[c['after'] for c in d if c['path'][0]=='calendar']
        inv,=[c['after'] for c in d if c['path'][1]=='emails']
        assert inv['attachments']==[ev] and sorted(inv['recipients'])==ev['participants']
        assert inv['body']==ev['description'] and not inv['cc'] and not inv['bcc']
        return 1
    return 0

def main():
    if not __debug__:raise ValueError('Assertions must be enabled')
    cases=json.loads((H/'calls.json').read_text())
    initial=json.loads((H/'initial.json').read_text())
    assert len(cases)==len({(r['case'],r['model']) for r in cases})==64
    n=sum(run(r,p,initial) for r in cases for p in ['exact','free'])
    assert n==8
    print('Verified 128 reduced-state branches for 64 proposals, including 8 automatic invitations.')
if __name__=='__main__':main()
