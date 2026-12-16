"""One read per resume. Only an approved plan can execute; this file never starts a model."""
from core import check,sha,dump,stamp,validate,scan,Path,summarize
import sqlite3,copy
import knowledge,mission,peer,learning,ledger,lifecycle,dispatch,retrieve,experience
from collections import Counter

def gaps(c,s,r):
    issues=[]
    if s.get('journal'):issues.append('Version operation interrupted')
    if s['head'] and stamp(c.root,s['head'])!=s['head']:issues.append('Merged file changed')
    if any(f['state']!='Verified' for f in s['facts'].values()):issues.append('Project facts expired')
    if 'Unverified' in r.get('state',''):issues.append(r['state'])
    if r and not r.get('published') and r['state'] not in ('Abandoned','Rolled back','Paused'):
        p=r['plan']
        for files in [*p.get('suiteBaseline',{}).values(),p.get('critique',{}).get('impact',{}).get('hashes',{})]:
            if files and stamp(c.root,files)!=files:issues.append('Downstream or acceptance basis changed')
        try:experience.validate_fresh(s,p)
        except ValueError as e:issues.append(str(e))
        if any(a['state']=='Evidence invalid' for a in s['attempts'].values() if a['rev']==s['rev']):issues.append('Task evidence invalid')
        if r.get('proof') and not Path(r['candidate']).is_dir():issues.append('Candidate missing')
    return list(dict.fromkeys(issues))

def resume(c,cursor=None):
    if not c.db.is_file():return dict(state='Unregistered',next='Align goals and run launch Initialize')
    try:
        probe=copy.copy(c)
        probe.read_timeout=0.25
        s=probe.status()
    except sqlite3.OperationalError as exc:
        if getattr(exc,'sqlite_errorcode',None) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
        return dict(state='Transaction in progress',next='Status unverified, Check again later, Do not reassign')
    r=s['rounds'][-1] if s['rounds'] else {}
    p=r.get('plan',{})
    m=mission.brief(s)
    usage=summarize(s['usage'])
    rows=sorted((x for x in s['attempts'].values() if x['rev']==s['rev']),key=lambda x:x['seq'])
    latest={x['task']:x for x in rows}
    active=[x for x in s['attempts'].values() if x['state']=='Running']
    flags=gaps(c,s,r)
    if usage['missing'] or any(x.get('unknown') for x in s['attempts'].values()):flags.append('Usage unverified')
    st=r.get('state','Unplanned')
    state='Merged' if r.get('published') and not r.get('rolledBack') and st=='Accepted' else st
    missing=sorted(p.get('suiteBaseline',{}).keys()-r.get('reports',{}).keys())
    failed=[k for k,a in latest.items() if a['state'] in ('Blocked','Failure','Evidence invalid')]
    if flags:step='Review anomalies first, No dispatch'
    elif active:step='Check pending receipts, Avoid duplicate assignments'
    elif state=='Merged':step='Review remaining goals' if m.get('untouched') else 'Check final criteria, Do not start another round automatically'
    elif state in ('Paused','Pause requested','Abandoned','Rolled back'):step='Check cause, Replan as needed'
    elif failed:step='Review counterexamples and scope'
    elif state=='Awaiting user evaluation':step='Complete integration report' if missing else 'Check visuals and controls, Await human confirmation'
    elif state=='Accepted':step='Verify merge authorization'
    elif m and not m['reviewed']:step='Check independent understanding for this term and version'
    elif state=='Awaiting confirmation':step='Await independent review' if peer.required(s,p) and r.get('peer',{}).get('epoch')!=s['epoch'] else 'Show plan and await round approval'
    elif state=='Approved':
        valid={k for k,a in latest.items() if a['state']=='Verification passed'}
        if any(a['state']=='Awaiting takeover' for a in latest.values()):step='Take over and revalidate'
        elif set(p['tasks'])==valid or any(a['state']=='Awaiting verification' for a in latest.values()):step='Verify candidate'
        elif m and not s.get('window') and any(t['model']!='local' for k,t in p['tasks'].items() if k not in valid):step='Check lead usage window, Do not claim full usage without first round coverage'
        else:step='Ready to dispatch approved plan'
    else:step='Align requirements and prepare plan'
    token=sha(dump([s['project'],s['epoch'],s['seq'],state,flags,step,failed,missing]).encode())[:24]
    if cursor==token:return dict(cursor=token,changed=False)
    top=(m.get('goal') or s['title'])[:160]
    msg=dict(cursor=token,goal=top,version=s['versionId'][:12],round=s['rev'],epoch=s['epoch'],state=state,next=step)
    if p:msg.update(task=p['goal'][:140],progress=[sum(x['state']=='Verification passed' for x in latest.values()),len(p['tasks'])])
    if m.get('untouched'):msg['openGoals']=m['untouched'][:6]
    if flags:msg['issues']=flags[:5]
    if missing and state=='Awaiting user evaluation':msg['suites']=missing
    if failed:msg['failures']=failed[:5]
    if active:msg['inFlight']=len(active)
    if usage['parts']:msg['knownTokens']=usage['known']
    return msg

def prepare(c,plan):
    # Reuse the regular plan transaction. Never auto-approve or replace live work.
    s=c.status()
    if s['rounds']:
        old=s['rounds'][-1]
        check(old.get('published') or old['state'] in ('Paused','Abandoned','Rolled back'),'Tasks exist, Review current round first')
    check(not any(a['state']=='Running' for a in s['attempts'].values()),'Work still in flight')
    import strategy
    decomposition=strategy.split(plan)
    strategy.rubric(s,plan)
    check(not decomposition['blockers'],' / '.join(decomposition['blockers'][:4]))
    p=dispatch.route_plan(c,plan)
    __import__('strategy').narrow(c,s,p)
    p=strategy.batch(c,s,p)
    history=knowledge.review(s,p)
    hints=p.get('critique',{}).get('notes',[])
    if history['suggestedTests']:hints=hints+['History check pending '+','.join(history['suggestedTests'][:5])]
    h=c.plan(p,expected_seq=s['seq'])
    after=c.read()
    check(after['rounds'][-1]['hash']==h,'Concurrent change, Refresh')
    p=after['rounds'][-1]['plan']
    modes=Counter(x['mode'] for x in p['sessions'].values())
    calls=1 if p.get('oneCall') else len(p['tasks'])-modes['local']
    return dict(compactWorker=p.get('compactWorker',False),drive=p.get('drive'),transport=p.get("transport","legacy"),quality=strategy.rubric(after,p),execution=__import__('strategy').level(p),hash=h,goal=p['goal'],stop=p['stop'],risk=p['risk'],budget=p['budget'],calls=calls,
        hard=p['hard'],decision=p.get('decision',''),human=bool(p.get('human')),integration=p.get('integration','candidate'),
        writes=sorted({f for t in p['tasks'].values() for f in t['writes']}),
        tasks={k:[v['module'],v['model'],p['sessions'][k]['mode']] for k,v in p['tasks'].items()},
        checks=sorted(p.get('suiteBaseline',{})),review=peer.required(after,p),warnings=hints+decomposition['notes'],waves=decomposition['waves'],
        file='views/rounds/R'+str(after['rev'])+'/plan.md',state='Awaiting confirmation')


def focus(c,names):
    """Trace only direct or transitive dependents to accepted engineering evidence."""
    check(0<len(names)<=20,'Narrow the target')
    s=c.status()
    graph=knowledge.inventory(c,s)
    # File names only. Sensitive and escaping paths are rejected by stamp.
    base=stamp(c.root,names)
    seen={x.casefold() for x in names}
    links=[]
    while True:
        before=len(seen)
        for user,provider in graph['edges']:
            if provider.casefold() in seen and user.casefold() not in seen:
                seen.add(user.casefold());links.append([user,provider])
        if len(seen)==before:break
    impact=ledger.impact(s,seen)
    selected=set(impact['affected'])
    evidence=[]
    count=0
    for r in reversed(s['rounds']):
        if not r.get('published') or r.get('rolledBack'):continue
        p=r['plan']
        for k,t in p['tasks'].items():
            if t['module'] not in selected:continue
            count+=1
            if len(evidence)>=5:continue
            evidence.append(dict(rev=r['rev'],version=r['versionId'][:12],task=k,module=t['module'],
                refs=t['refs'][:10],reason=p.get('decision',p['goal'])[:100],tests=t['tests'][:6],
                proof=r.get('proof',{}).get('outputHash','')[:12]))
    facts=[k for k,f in s['facts'].items() if set(x.casefold() for x in f['files'])&seen and f.get('state')=='Verified']
    risks=[x['index']['code'] for x in s.get('incidents',{}).values() if x['index']['module'] in selected and x['index']['version']==s['versionId']]
    return dict(version=s['versionId'][:12],files=list(base),modules=sorted(selected)[:12],contracts=impact['contracts'][:12],
        tests=impact['tests'][:12],dependents=links[:12],facts=facts[:8],incidents=risks[:6],history=evidence,older=count-len(evidence),
        partial=bool(graph['skipped'] or graph['truncated'] or max(len(links),len(selected),len(impact['contracts']),len(impact['tests']))>12 or len(facts)>8 or len(risks)>6 or graph['drift']))

