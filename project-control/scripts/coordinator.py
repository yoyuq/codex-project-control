"""Finite, approval-bound event pump. Never invokes a planning model."""
from core import check, dump, sha, authority, summarize
import native_bridge, dispatch, host, desk

def validate(p):
    if 'drive' not in p:return
    cfg=p['drive']
    check(type(cfg) is dict and set(cfg)=={'calls','promote'},'Specify call limit and merge choice')
    check(type(cfg['calls']) is int and cfg['calls']>=0 and type(cfg['promote']) is bool,'Invalid execution plan field type')
    check(p.get('trustedGate') is True and p.get('risk')=='Ordinary' and p.get('delivery','inline')=='inline','Only reviewed plain text tasks allowed')
    check(not any(p.get(key) for key in ('breaking','migration','oneCall','trustedNativeTests','retries')),'Migration, Breaking change, Batch, Handle local testing and automatic retries separately')
    check(not any(t.get('critical') for t in p['tasks'].values()),'Critical work needs independent review')
    remote=sum(t['model']!='local' for t in p['tasks'].values())
    check(remote==cfg['calls'],'Count must match nonlocal tasks this round')
    if remote:
        check(p.get('transport')=='readonly' and type(p.get('reserve')) is int and p['reserve']>0,'Only listed reserved read-only work may be scheduled')
        check(type(p.get('projectBudget')) is int and p['projectBudget']>0 and p['budget']>=remote*p['reserve'],'Review project and round budgets')
    if cfg['promote']:
        check(p.get('integration')=='workspace' and not p.get('human') and not p.get('integrationTests'),'Merging requires authorization and no pending human checks')

def intake(s,h,epoch):
    check(s['rounds'],'Plan not registered')
    r=s['rounds'][-1]
    check(s['epoch']==epoch and r['hash']==h,'Term or plan changed')
    check('drive' in r['plan'],'Local scheduling not authorized by plan')
    validate(r['plan'])
    return r

def control(s,p):
    u=summarize(s['usage'])
    check(not u['missing'] and not any(x.get('unknown') for x in s['attempts'].values()),'Usage under review')
    if p['drive']['calls']:
        check(s.get('window',{}).get('sid')==s['controller'],'Lead window missing')
    if 'projectBudget' in p:check(u['known']<=p['projectBudget'],'Project budget reached')
    used=sum(v['total'] for v in u['parts'].values() if v['owner']==str(s['rev']))
    check(used<=p['budget'],'Round over budget')
    if p.get('formalTrial'):
        room=__import__('isolation').remaining(s)
        check(room['managementLeft']>=0 and room['left']>=0,'Formal trial over budget')
    return u['known']

def before_claim(s,r,key):
    p=r['plan']
    if 'drive' not in p:return
    control(s,p)
    rows=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    check(not any(a['state'] in ('Failure','Blocked','Isolated','Awaiting takeover') for a in rows),'Exception this round, Review first')
    check(not any(a['task']==key for a in rows),'Do not assign a task twice')
    if p['tasks'][key]['model']!='local':
        check(sum(p['tasks'][x['task']]['model']!='local' for x in rows)<p['drive']['calls'],'Approved execution limit exceeded')

def decide(c,s,h,epoch):
    r=intake(s,h,epoch);p=r['plan']
    if r['state']!='Approved':
        if r['state']=='Accepted' and r.get('published'):return 'done',[]
        if r['state']=='Accepted' and p['drive']['promote']:
            control(s,p)
            return 'promote',[]
        return 'review',[]
    if any(a['state']=='Running' for a in s['attempts'].values()):return 'busy',[]
    c.guard(s,r)
    control(s,p)
    rows=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    bad=[a['task'] for a in rows if a['state'] not in ('Awaiting verification','Verification passed')]
    if bad:return 'exception',bad
    pending=[a['ticket'] for a in rows if a['state']=='Awaiting verification']
    if pending:return 'verify',pending
    check(all(c.evidence_valid(a) for a in rows),'Candidate evidence expired')
    done={a['task'] for a in rows}
    if done==set(p['tasks']):return 'gate',[]
    return 'dispatch',[k for k,t in p['tasks'].items() if k not in done and set(t['deps'])<=done]

def drive(c,h,epoch,signature=None):
    s=c.read()
    authority.access(s,c.token,epoch)
    r=intake(s,h,epoch)
    if signature is not None:
        check(r['state']=='Awaiting confirmation','Approval already used')
        c.approve(h,signature)
    events=[]
    def end(status,issues=None):
        native_bridge.refresh(c)
        current=c.read()
        state=current['rounds'][-1]
        rows=[v for v in current['attempts'].values() if v['rev']==r['rev']]
        reply=dict(outcome=status,stage=state['state'],round=r['rev'],progress=[sum(x['state']=='Verification passed' for x in rows),len(r['plan']['tasks'])],
            calls=sum(not x.get('deterministic') and r['plan']['tasks'][x['task']]['model']!='local' for x in rows),
            events=events,seq=current['seq'])
        if issues:reply['issues']=issues[:4]
        if state.get('published'):reply['version']=current['versionId'][:12]
        if len(events)>10:
            from collections import Counter
            reply['events']=dict(Counter(events))
        return reply
    for _ in range(2*len(r['plan']['tasks'])+4):
        try:
            s=c.status()
            action,keys=decide(c,s,h,epoch)
            if action in ('busy','exception','review','done'):return end(action,keys)
            events.append(action)
            if action=='dispatch':
                check(keys,'Dependencies not ready')
                launched=dispatch.wave(c,h,epoch)
                if any('blocked' in x for x in launched):
                    return end('exception',[str(x['blocked'])[:120] for x in launched if 'blocked' in x])
            elif action=='verify':
                for tid in keys:
                    if c.verify(tid,epoch)!='Verification passed':return end('exception',[tid])
            elif action=='gate':
                if s.get('window'):
                    with c.tx('Scheduling summary') as live:
                        active=intake(live,h,epoch)
                        c.guard(live,active)
                        host.checkpoint(live)
                    control(c.read(),r['plan'])
                c.finish(h,expected_epoch=epoch)
            elif action=='promote':c.integrate(h,epoch)
        except (ValueError,OSError) as e:
            return end('exception',[str(e)[:140]])
    return end('exception',['Round step limit exceeded'])

def delta(c,cursor=None):
    s=c.status()
    r=s['rounds'][-1] if s['rounds'] else {}
    state=r.get('state','Unplanned')
    signals=desk.gaps(c,s,r)
    u=summarize(s['usage'])
    if u['missing'] or any(x.get('unknown') for x in s['attempts'].values()):signals.append('Usage under review')
    if r.get('published') and state=='Accepted':state='Merged'
    if r and 'drive' in r['plan']:
        try:
            action,keys=decide(c,s,r['hash'],s['epoch'])
            if action=='exception':signals+=keys
        except (ValueError,OSError) as e:action='exception';signals.append(str(e)[:100])
    else:action='review'
    if signals:action='exception'
    token=sha(dump([s['project'],s['epoch'],s['seq'],state,action,signals]).encode())[:24]
    if cursor==token:return dict(changed=False,cursor=token)
    return dict(cursor=token,round=s['rev'],epoch=s['epoch'],state=state,action=action,issues=signals[:4])

