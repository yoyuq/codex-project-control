"""Project objectives are bound to the signed round and retained across changes."""
from core import check,sha,dump,stamp
from quality import grade

def digest(x):return sha(dump(x).encode())

def validate(m):
    check(isinstance(m,dict) and set(m)=={'goal','rules','outcomes','domain','keyHash'},'Incomplete charter')
    check(m['domain'] in ('game','web','algorithm','service','other'),'Invalid engineering domain')
    check(isinstance(m['goal'],str) and m['goal'].strip(),'Empty goal')
    for k in ['rules','outcomes']:
        check(isinstance(m[k],dict) and m[k] and all(x.strip() and v.strip() for x,v in m[k].items()),'Missing hard constraints or final checks')
    check(not m['rules'].keys() & m['outcomes'].keys(),'Constraint and outcome IDs conflict')
    import re
    check(re.fullmatch('[a-f0-9]{64}',m['keyHash']),'Freeze independent question set hash')

def current(s):
    return s.get('mission')

def align(c,s,p):
    m=current(s)
    if not m:return p
    validate(m)
    check(p.get('delivery','inline')=='inline','Lead projects use isolated receipts')
    check(p.get('missionId')==digest(m),'Goal expired, Realign')
    check(p.get('direction')==m['goal'],'Direction drift, Revise plan or sign change')
    check(set(m['rules'])<=set(p['hard']) and all(p['requirements'].get(k)==v for k,v in m['rules'].items()),'Long-term constraint edited or removed')
    targets=p.get('targets',{})
    check(targets and set(targets)<=m['outcomes'].keys(),'Goal missing')
    for k,refs in targets.items():
        check(isinstance(refs,list) and refs and set(refs)<=p['requirements'].keys()-set(p['hard']),'Link goal to positive requirement')
    check(set().union(*map(set,targets.values()))==p['requirements'].keys()-set(p['hard']),'Requirement without a goal')
    check(not p.get('questions'),'Unconfirmed critical question')
    check(p.get('decision','').strip(),'Explain breakdown and tradeoffs')
    import review
    suites=__import__('integration').validate(c,s,p)
    return review.bind(c,s,dict(p,mission=m,suiteBaseline=suites))

def brief(s):
    m=current(s)
    if not m:return {}
    done={}
    for r in s['rounds']:
        if r.get('published') and not r.get('rolledBack') and r['plan'].get('missionId')==digest(m):
            for k in r['plan']['targets']:done[k]=r['rev']
    return dict(id=digest(m),goal=m['goal'],rules=m['rules'],outcomes=m['outcomes'],lastIntegrated=done,
        untouched=sorted(m['outcomes'].keys()-done.keys()),epoch=s['epoch'],reviewed=ready(s))

def ready(s):
    a=s.get('exam',{})
    return a.get('epoch')==s['epoch'] and a.get('id')==digest(current(s)) and a.get('version')==s['versionId'] and a.get('passed') is True

def guard(s):
    if current(s):check(ready(s),'Check current lead understanding against project version independently')

def assess(c,key,answers):
    with c.tx('Independent comprehension check') as s:
        m=current(s)
        check(m and digest(key)==m['keyHash'],'Question set not frozen or mismatched')
        marks=grade(key,answers)
        ok=all(g['passed'] is True for g in marks.values())
        s['exam']=dict(id=digest(m),epoch=s['epoch'],version=s['versionId'],passed=ok,scores=marks,answers=digest(answers))
        s['_detail']=dict(exam=s['exam'])
        return s['exam']

def redirect(c,m,signature):
    import authority
    validate(m)
    with c.tx('Change long-term goal') as s:
        check(current(s) and not s.get('journal'),'Missing charter or unfinished merge')
        check(not any(a['state']=='Running' for a in s['attempts'].values()),'Check pending tasks first')
        if s['rounds']:check(s['rounds'][-1]['state'] in ('Paused','Abandoned','Rolled back') or s['rounds'][-1].get('published'),'Pause or finish current round')
        ref=authority.verify(s,'redirect',signature,m)
        s.setdefault('historyGoals',[]).append(dict(old=current(s),ref=ref,seq=s['seq']+1))
        s['mission']=m
        s.pop('exam',None)
        s['_detail']=dict(goal=m['goal'],authorization=ref)

