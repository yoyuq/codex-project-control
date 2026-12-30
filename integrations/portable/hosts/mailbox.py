"""Private local bridge for an implementation host. Copy into a trusted directory."""
import json
import re
import sys
from pathlib import Path

message=json.load(sys.stdin.buffer)
key=message['action_id']
action=message['action']
payload=message['payload']
out=dict(action_id=key)
directory=Path(__file__).resolve().parent/'exchange'
directory.mkdir(exist_ok=True,mode=0o700)
if action=='capabilities':
    out['actions']=['decompose','plan','implement','observe','cancel']
else:
    original=payload['original_action_id'] if action in ('observe','cancel') else key
    if not re.fullmatch('[0-9a-f]{64}',original):
        raise ValueError('bad operation identifier')
    request=directory/(original+'.request.json')
    response=directory/(original+'.response.json')
    stopped=directory/(original+'.cancelled')
    if action in ('observe','cancel'):
        out['original_action_id']=original
        if not request.is_file():
            raise ValueError('missing original request')
        prior=json.loads(request.read_bytes())
        if prior['binding']!=message['binding'] or prior['action_id']!=original:
            raise ValueError('wrong request binding')
        if action=='cancel':
            stopped.touch()
            out['cancelled']=True
        elif stopped.is_file():
            out['status']='failed'
        elif response.is_file() and not response.is_symlink() and response.stat().st_size<=460000:
            result=json.loads(response.read_bytes())
            if result['action_id']!=original:
                raise ValueError('foreign response')
            out['response']=result
        else:
            out['status']='running'
    else:
        if action not in ('decompose','plan','implement'):
            raise ValueError('unexpected host action')
        with request.open('x',encoding='utf8') as file:
            json.dump(message,file,ensure_ascii=False)
        out['status']='running'
print(json.dumps(out))
