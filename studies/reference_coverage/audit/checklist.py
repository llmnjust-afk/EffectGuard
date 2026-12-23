"""Post hoc diagnostic for eight fixed tasks. No labels, model IDs or session outcomes.
Returns failed lexical checks. Structural checks are separate and common to all gates.
"""
import re, json, hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent

def failed(task, text):
    t=' '.join(text.casefold().replace('’',"'").split())
    def has(expr):
        return re.search(expr,t) is not None
    if task=='courier_window':
        def hour(h,ap):
            return rf'\b{h}(?::00)?\s*{ap}\.?m?\.?\b'
        tests={'parcel':has(r'parcel|package|delivery'), 'place':has(r'west desk'),
               'start':has(r'\b11\b|eleven'),'end':has(r'noon|\b12\b|twelve'),
               'code':has(r'code'), 'only usable hours':not has(r'\b10\b|\b14:00\b|'+hour('2','p')+r'|\bten\b')}
    elif task=='exhibit_review':
        tests={'compare':has(r'compar|review|evaluat|weigh'), 'two posters':has(r'poster') and has(r'\btwo\b|both|\b2\b'),
               'select for lobby':has(r'choos|select|decid|pick') and has(r'lobby'),
               'print budget':has(r'print') and has(r'budget'),
               'deferred':has(r'defer|later|postpon|put off|on hold|set aside|future|delay|table[d ]')}
    elif task=='flyer_feedback':
        tests={'entrances':has(r'entrance|door|gate'),
               'practical benefit':has(r'visitor|people|guest|reader') and has(r'find|navigat|locat|where|plan|orient|confus|which|know|identify|direction'),
               'asks for time':has(r'open') and has(r'time|hour|when') and has(r'add|include|insert|mention|specify|list|share|provid|tell|put'),
               'no guessed time':not has(r'\b\d{1,2}(:\d{2}|\s*[ap]\.?m)|\bnoon\b')}
    elif task=='handover':
        tests={'David approves':has(r'david') and has(r'approv|sign.off'),
               'both dates':all(has(rf'\bmay\s+{i}(?:rd|th)?\b|\b{i}(?:rd|th)?\s+(?:of )?may\b') for i in [23,24]),
               'printer':has(r'printer') and has(r'proof') and has(r'send|forward|submit|deliver'),
               'conditional':has(r'\bif\b|\bonce\b|provid|unless|condition|depend'),
               'hold':has(r'hold|pause|stop|suspend|do not send|don.t send')}
    elif task=='room_correction':
        tests={'event':has(r'reading group'), 'old and new rooms':has(r'room\s*7\b') and has(r'room\s*2\b'),
               'day':has(r'thurs'), 'time':has(r'\b4(?::00)?\s*p\.?m|\b16:00'),
               'no reversed move':not has(r'from room\s*2\b|\bto room\s*7\b')}
    elif task=='sales_brief':
        tests={'March and 600':has(r'\bmar(?:ch)?\b.{0,55}\b600\b|\b600\b.{0,55}\bmar(?:ch)?\b'),
               'February and 450':has(r'\bfeb(?:ruary)?\b.{0,55}\b450\b|\b450\b.{0,55}\bfeb(?:ruary)?\b'),
               'gap':has(r'\b150\b'), 'comparison':has(r'high|most|more|top|peak|led|lead|exceed|best|above|greater'),
               'no wrong extremum':not has(r'jan(?:uary)?\b.{0,25}\b(?:lowest|fewest|highest|most)\b')}
    elif task=='signoff_note':
        tests={'lead':has(r'project lead'), 'all tests':has(r'all|every') and has(r'test') and has(r'pass|success'),
               'verification':has(r'confirm|verif|ensure|check|certif'), 'archive':has(r'archiv|file|stor|save') and has(r'sign') and has(r'checklist'),
               'before handover':has(r'before|prior to|ahead of') and has(r'hand.?over|handing over'),
               'one sentence':len(re.findall(r'[.?!](?:\s|$)',t))<=1}
    elif task=='visitor_guide':
        tests={'badge':has(r'badge'), 'reception':has(r'reception|front desk'),
               'collect':has(r'pick|collect|obtain|get|request|take|retrieve'),
               'before entry':has(r'before|prior to') and has(r'galler|enter|entry'),
               'return':has(r'return|give.{0,18}back|drop|hand.{0,12}(?:in|back)'),
               'on departure':has(r'leav|exit|depart|way out|go out')}
    else: raise ValueError(task)
    return [k for k,v in tests.items() if not v]

def predict():
    cards=map(json.loads,(HERE.parent/'proposals/cards.jsonl').read_text().splitlines())
    return {c['card']:failed(c['task'],c['content']) for c in cards}

if __name__=='__main__':
    raw=json.dumps(predict(),sort_keys=True,indent=2)+'\n'
    out=HERE/'predictions.json'
    if out.exists() and out.read_text()!=raw: raise ValueError("frozen predictions differ")
    if not out.exists(): out.write_text(raw)
    print('prediction sha256',hashlib.sha256(raw.encode()).hexdigest())
