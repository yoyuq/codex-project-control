"""Bounded parallel waves and compact controller handoff."""
from core import *
from runner import execute,native,LIGHT
from concurrent.futures import ThreadPoolExecutor
from quality import advise

SOL='gpt-6.2-sol'
ASTRA='gpt-6.3-astra'

def choose(t,models,history=None):
    check(set(models)<=set([SOL,ASTRA]) and models,'Unsupported model')
    rank=t['complexity']
    check(rank in ('standard','deep'),'Unknown difficulty')
    deep=rank=='deep' or t.get('critical') or t.get('failures',0)>0
    if deep:
        check(ASTRA in models,'No approved review capability for high risk work')
        return ASTRA
    if history and len(history['eligible'])>1:
        for item in history['history']:
            if item['model'] in models and item['model'] in history['eligible'] and not item['retries']:
                return item['model']
    return SOL if SOL in models else ASTRA

def route_plan(c,plan):
    p=__import__('retrieve').compact(c.root,json.loads(dump(plan)))
    import mission
    p=mission.align(c,c.read(),p)
    check(all(t.get('complexity','standard') in ('standard','deep') for t in p['tasks'].values()),'Invalid difficulty')
    from scheduler import schedule
    validate(c.root,p)
    auto=all(t['model']=='auto' for t in p['tasks'].values())
    schedule(c,p)
    if p.get('oneCall') and auto:
        selected=ASTRA if any(t['model']==ASTRA for t in p['tasks'].values()) else SOL
        for t in p['tasks'].values():
            t['model']=selected
            t['routing'].update(selected=selected,basis='Use higher capability in a batch, Pin before approval')
    validate(c.root,p)
    return p

def wave(c,h,epoch,limit=None,worker=execute):
    s=c.read(); r=s['rounds'][-1];c.guard(s,r)
    check(r['hash']==h and s['epoch']==epoch,'Old assignment invalid')
    rows=[x for x in s['attempts'].values() if x['rev']==s['rev']]
    if r['plan'].get('oneCall') and not rows:
        from runner import execute_group
        return execute_group(c,h,epoch)
    finished={x['task'] for x in rows if c.evidence_valid(x)}
    ready=[]
    for k,t in r['plan']['tasks'].items():
        prev=sorted([x for x in rows if x['task']==k],key=lambda a:a['seq'])
        if prev and (prev[-1]['state']!='Failure' or len(prev)>r['plan'].get('retries',0)):continue
        if set(t['deps'])<=finished:ready.append(k)
    cap=r['plan'].get('parallel',1)-sum(a['state']=='Running' for a in rows)
    if limit is not None:cap=min(cap,limit)
    check(cap>0 and ready,'No task can start safely')
    def run(key):
        try:return dict(task=key,ticket=worker(c,key,h,epoch))
        except Exception as e:return dict(task=key,blocked=str(e)[:200])
    with ThreadPoolExecutor(max_workers=cap) as pool:return list(pool.map(run,ready[:cap]))

def consult(c,question,model=ASTRA,timeout=180,*,review=False):
    raise ValueError('RC41 Do not start a separate CLI Planning')

def checked_handoff(c,epoch,sid,model,key,answers,signature=''):
    from quality import grade
    report=grade(key,answers)
    ok=all(x['passed'] is True for x in report.values() if x['count'])
    with c.tx('Handoff comprehension check') as s:
        check(s['epoch']==epoch,'Lead term changed')
        check(any(x['kind']=='Critical' for x in key.values()),'Include critical questions')
        s['_detail']=dict(passed=ok,answerHash=sha(dump(key).encode()),sid=sid,report=report)
        if s.get('mission'):
            check(sha(dump(key).encode())==s['mission']['keyHash'] and all(x['count'] for x in report.values()),'Handoff questions conflict with charter')
        if ok:authority.transfer(c,s,epoch,sid,model,signature)
    return dict(passed=ok,grade=report)
