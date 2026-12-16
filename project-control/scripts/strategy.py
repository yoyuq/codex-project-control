"""Bounded controller decisions. No subprocesses, network or model calls."""
from core import check,stamp
from collections import defaultdict
import re

def level(p):
    tasks=p.get('tasks',{})
    if not tasks:
        check(set(p)=={'question'} and isinstance(p['question'],str) and p['question'].strip(),'Consultation limited to questions')
        return dict(mode='L0',calls=0,next='Read-only answer, No execution')
    critical=p['risk']!='Ordinary' or any(p.get(k) for k in ('migration','breaking','links','lifecycle'))
    calls=sum(t.get('model')!='local' for t in tasks.values())
    if p.get('oneCall') and calls:calls=1
    for t in tasks.values():
        critical|=bool(t.get('critical') or t.get('contracts') or t.get('repairOf'))
    mode='L2'
    if critical or len(tasks)>2:mode='L3'
    elif len(tasks)==1:
        t=next(iter(tasks.values()))
        if (p.get('small') and not p.get('human') and len(t['writes'])==1 and not t['deps']
            and t.get('role','logic')=='logic' and t.get('complexity')!='deep' and not t.get('failures')
            and t.get('routing',{}).get('complexity')!='deep'
            and not re.search(r'\.(css|html|vue|jsx|tsx|svg)$',t['writes'][0],re.I)):
            mode='L1'
    return dict(mode=mode,calls=calls,next='Round confirmation',parallel=min(calls,p.get('parallel',1),2))

def recall(c,s,p):
    """Suggest narrow evidence. Unverified text never goes to a worker."""
    tasks=p['tasks']
    paths={k:{f.casefold() for f in t['reads']+t['writes']+t['tests']} for k,t in tasks.items()}
    live,stale,unbound={},[],[]
    for key,x in sorted(s['facts'].items()):
        files={f.casefold() for f in x['files']}
        scope=sorted(k for k,targets in paths.items() if files&targets)
        if not scope:continue
        if stamp(c.root,x['files'])!=x['files']:
            stale.append(key)
            continue
        if key not in p.get('facts',[]):unbound.append(key)
        live[key]=dict(scope=scope,source=sorted(x['files'])[:4],text=x['text'][:140])
    history=[]
    modules={t['module'] for t in tasks.values()}
    for r in reversed(s['rounds']):
        if len(history)>=3:break
        if r.get('published') and not r.get('rolledBack') and any(t['module'] in modules for t in r['plan']['tasks'].values()):
            history.append(dict(version=r['versionId'][:12],decision=(r['plan'].get('decision') or r['plan']['goal'])[:130]))
    return dict(version=s['versionId'],facts=dict(list(live.items())[:6]),unbound=unbound[:6],stale=stale[:6],
                partial=max(len(live),len(stale))>6,decisions=history)

def narrow(c,s,p):
    for ref in p.get('facts',[]):
        if ref in p.get('factScope',{}) or ref not in s['facts']:continue
        files={f.casefold() for f in s['facts'][ref]['files']}
        matches=[k for k,t in p['tasks'].items() if files.intersection(f.casefold() for f in t['reads']+t['writes']+t['tests'])]
        if matches and len(matches)<len(p['tasks']) and ref in p.get('localFacts',[]):
            p.setdefault('factScope',{})[ref]=matches
    return p

def split(p):
    tasks=p['tasks']
    owners={}
    errors=[]
    notes=[]
    for k,t in tasks.items():
        for path in t['writes']:
            old=owners.setdefault(path.casefold(),k)
            if old!=k:errors.append('Write conflict '+old+'/'+k)
    signatures={}
    for k,t in tasks.items():
        for f in t['reads']:
            source=owners.get(f.casefold())
            if source and source not in t['deps']:errors.append('Missing upstream '+source+' → '+k)
        signature=(t['module'],t.get('role','logic'),tuple(sorted(set(t['refs'])-set(p['hard']))))
        if signature in signatures and not t.get('separate') and not p.get('splitReason','').strip():
            notes.append('Consider combining '+signatures[signature]+'/'+k)
        signatures[signature]=k
        if len(t['writes'])>4 and len(t['ac'])<2:notes.append('Add multi-file checks '+k)
    pending={k:set(t['deps']) for k,t in tasks.items()}
    waves=[]
    while pending:
        ready=sorted(k for k,v in pending.items() if not v)
        if not ready:
            errors.append('Cycle or missing upstream')
            break
        waves.append(ready)
        for k in ready:del pending[k]
        for v in pending.values():v.difference_update(ready)
    return dict(blockers=errors,notes=notes,waves=waves)

def inspect(c,s,p):
    return dict(quality=rubric(s,p),execution=level(p),memory=recall(c,s,p),split=split(p))

def failures(s,t):
    # Same module and same work area, last three rounds. No guesses from error text.
    paths=set(x.casefold() for x in t['writes'])
    matches=[]
    for a in s['attempts'].values():
        if a['rev']<1 or a['rev']<=s['rev']-3 or a.get('offline') or a.get('unknown') or a.get('group'):continue
        r=s['rounds'][a['rev']-1]
        old=r['plan']['tasks'][a['task']]
        if r.get('rolledBack') or old['module']!=t['module'] or not paths.intersection(x.casefold() for x in old.get('writes',[])):continue
        if a['state'] in ('Failure','Verification passed') and a.get('sid') and a.get('model')=='gpt-6.2-sol':
            matches.append((a['seq'],a['state']))
    count=0
    for _,state in sorted(matches,reverse=True):
        if state=='Verification passed':break
        count+=1
    return count

def calibrate(s,t,info):
    count=failures(s,t)
    if count>=2 or t.get('repairOf'):
        return dict(info,complexity='deep',recentFailures=count,reason='Rework or repeated failure in scope, Escalate before reapproval')
    return info

def redirect(c,s,changed):
    import review
    check(s['rounds'] and 0<len(changed)<=30,'Missing round or changes')
    p=s['rounds'][-1]['plan']
    refs=set(changed)&p['requirements'].keys()
    files=set(changed)-refs
    if files:stamp(c.root,files)
    tasks=p['tasks']
    shadow=review.impact(c,s,files) if files else {}
    names={f.casefold() for f in files|set(shadow.get('downstream',[]))}
    facts={k for k,x in s['facts'].items() if names&{f.casefold() for f in x['files']}}
    stop={k for k,t in tasks.items() if refs.intersection(t['refs']) or names.intersection(f.casefold() for f in t['writes']+t['reads']+t['tests']) or any(k in p.get('factScope',{}).get(ref,tasks) for ref in facts.intersection(p.get('facts',[])))}
    if refs.intersection(p['hard']) or shadow.get('partial') or shadow.get('skipped'):stop=set(tasks)
    while True:
        users={k for k,t in tasks.items() if stop.intersection(t['deps'])}
        if users<=stop:break
        stop.update(users)
    return dict(plan=s['rounds'][-1]['hash'],pause=sorted(stop),recheck=sorted(tasks.keys()-stop),
                tests=sorted({f for k in stop for f in tasks[k]['tests']}),facts=sorted(facts),
                next='Pause and check pending tasks, then sign change and review. Check manually even without matches. ',advisory=True)

RUBRICS={
 'game':['Fixed seed and win/loss','Revoke, Restart and next level','Two viewports and frame times','Human visual and control checks'],
 'web':['Permissions and data scope','Pagination, Empty state and failure recovery','Two viewports and interaction','Human UI and interaction checks'],
 'algorithm':['Random equivalence and boundaries','At least 2x median over five runs including preprocessing','Resource limits'],
 'service':['Authorization isolation','Idempotency and concurrency','Rollback on failure','API compatibility'],
 'desktop':['Startup and exit','High DPI','Resources and recovery'],
 'refactor':['Behavioral equivalence','Caller regression','Version rollback'],
 'other':['Original requirement','Exceptions and boundaries','Reversibility']}
def rubric(s,p):
    check(isinstance(p.get('qualityTags',[]),list) and all(x in ('desktop','refactor') for x in p.get('qualityTags',[])),'Invalid quality label')
    kind=(s.get('mission') or {}).get('domain','other')
    tags=[kind]+[x for x in ('desktop','refactor') if x in p.get('qualityTags',[])]
    return {k:RUBRICS[k] for k in tags}

def metric(value):
    import math
    return type(value) in (int,float) and value>0 and math.isfinite(value)

def benchmark(v):
    from statistics import median
    rows=v['samples']
    check(v.get('includesSetup') is True and len(rows)==2 and len(rows[0])==len(rows[1])>=5 and all(metric(x) for row in rows for x in row),'Missing five paired runs including preprocessing')
    ratio=median(rows[0])/median(rows[1])
    check(metric(ratio) and ratio>=2,'Algorithm below 2x')
    return ratio

def prefer(s,p):
    import experience
    negatives={v['key'] for v in experience.review(s).values() if v['negative']}
    explicit={k:x['text'] for k,x in s['prefs'].items() if x['rev'] in (None,s['rev'])}
    p['preferenceKeys']=explicit
    p['profile']={k:v for k,v in p.get('profile',{}).items() if k not in explicit and k not in s.get('revoked',{}) and k not in negatives}
    p['learned']={k:v for k,v in p['learned'].items() if k not in explicit}
    domain=(s.get('mission') or {}).get('domain','other')
    for k,v in list(p['profile'].items()):
        check(isinstance(v,dict),'Invalid personal preference record')
        if 'domain' in v and v['domain']!=domain:del p['profile'][k]
        elif 'domain' in v:p['profile'][k]={a:b for a,b in v.items() if a!='domain'}
    p['preferenceSeq']=s['seq']
    return p

def validate_preferences(s,p):
    if 'preferenceSeq' not in p:return
    for k in set(p['profile'])|set(p['preferenceKeys']):
        check(s.get('revoked',{}).get(k,0)<=p['preferenceSeq'],'Preference revoked, Review again')
    for k,x in p['preferenceKeys'].items():
        check(s['prefs'].get(k,{}).get('text')==x,'Project preference changed, Realign')
    for k in set(p['learned'])|set(p['profile']):
        check(k not in s['prefs'] or s['prefs'][k]['rev'] not in (None,s['rev']),'Explicit preference change, Realign')
    import experience
    check(not any(x['negative'] and x['key'] in p['profile'] for x in experience.review(s).values()),'Negative feedback on personal preference')

def replay(s):
    """Re-run current classification against each recorded plan, no counterfactual savings."""
    import scheduler
    costs=scheduler.attribution(s)
    groups=defaultdict(lambda:dict(tasks=0,complete=0,tokens=0,rework=0,failed=0))
    bytask=defaultdict(list)
    for x in s['attempts'].values():bytask[x['rev'],x['task']].append(x)
    for r in s['rounds']:
        p=r['plan']
        for k,t in p['tasks'].items():
            if t.get('repairOf'):continue
            group=groups[(level(p)['mode'],t['module'],t['model'])]
            group['tasks']+=1
            work=costs[str(r['rev'])+'/'+k]
            attempts=bytask[r['rev'],k]
            if not work['complete']:continue
            group['complete']+=1
            group['tokens']+=work['total']
            group['failed']+=int(not r.get('published') or bool(r.get('rolledBack')))
            group['rework']+=int(len(attempts)>1 or bool(work['repairs']))
    report=[]
    for key,g in sorted(groups.items()):
        advice='Insufficient samples'
        if g['tasks']>=3 and g['complete']==g['tasks']:
            advice='Revisit breakdown or escalate' if g['rework']*3>=g['tasks'] or g['failed'] else 'Keep and monitor'
        report.append(dict(mode=key[0],module=key[1],model=key[2],advice=advice,**g))
    return dict(policy='rc18',project=s['project'],seq=s['seq'],samples=report,advisory=True)

def batch(c,s,p):
    """Optional pre-signing optimisation. Fail closed on any uncertain sharing boundary."""
    from core import local,dump
    if p.get('transport')=='readonly' or p.get('allowBatch') is not True or 'oneCall' in p or len(p['tasks'])!=2 or p['risk']!='Ordinary':return p
    if p.get('human') or p.get('delivery','inline')!='inline' or any(p.get(k) for k in
        ('profile','useSignals','facts','design','links','migration','breaking','lifecycle')):return p
    if any(r.get('plan',{}).get('learned') for r in s['rounds']):return p
    a,b=p['tasks'].values()
    if any(a.get(k)!=b.get(k) for k in ('model','module','outputMode','role','guides','refs','reads','tests')):return p
    if a['model'] not in ('gpt-6.2-sol','gpt-6.3-astra'):return p
    sources={}
    for t in (a,b):
        if t.get('role','logic')!='logic' or t.get('complexity')=='deep' or t.get('routing',{}).get('complexity')=='deep':return p
        if any(t.get(k) for k in ('deps','contracts','critical','separate','rewrite','excerpts','failures','repairOf')):return p
        for n in t['reads']+t['writes']:
            f=local(c.root,n)
            if f.is_file():sources[n]=f.read_bytes().decode('utf8')
    if len(dump(sources))>24576:return p
    return dict(p,oneCall=True)

def hold(c,changed,h):
    snapshot=c.read()
    result=redirect(c,snapshot,changed)
    check(result['plan']==h,'Target round changed')
    with c.tx('Change paused') as s:
        check(s['seq']==snapshot['seq'] and s['rounds'][-1]['hash']==h,'State changed, Recheck')
        r=s['rounds'][-1]
        check(r['state'] in ('Approved','Awaiting confirmation','Awaiting user evaluation'),'Cannot pause in current state')
        r['state']='Pause requested' if any(a['rev']==s['rev'] and a['state']=='Running' for a in s['attempts'].values()) else 'Paused'
        s['_detail']=dict(plan=h,affected=result['pause'],recheck=result['recheck'])
        return dict(result,state=r['state'],next='Verify pending receipts and reconfirm revision',advisory=False)

def layout(sample):
    w=sample['width']
    return (type(w) is int and w in (390,1440) and sample.get('errors')==[] and
            metric(sample.get('scrollWidth')) and sample['scrollWidth']<=w and
            sample.get('viewport',w)==w and sample.get('fullWidth',w)==w)

