"""One read per resume. Only an approved plan can execute; this file never starts a model."""
from core import check,sha,dump,stamp,validate,scan,Path,summarize
import sqlite3,copy
import knowledge,mission,peer,learning,ledger,lifecycle,dispatch,retrieve,experience
from collections import Counter

def gaps(c,s,r):
    issues=[]
    if s.get('journal'):issues.append('版本操作中断')
    if s['head'] and stamp(c.root,s['head'])!=s['head']:issues.append('已合入文件变化')
    if any(f['state']!='已核实' for f in s['facts'].values()):issues.append('项目事实过期')
    if '待核实' in r.get('state',''):issues.append(r['state'])
    if r and not r.get('published') and r['state'] not in ('已放弃','已回退','已暂停'):
        p=r['plan']
        for files in [*p.get('suiteBaseline',{}).values(),p.get('critique',{}).get('impact',{}).get('hashes',{})]:
            if files and stamp(c.root,files)!=files:issues.append('下游或验收依据已变化')
        try:experience.validate_fresh(s,p)
        except ValueError as e:issues.append(str(e))
        if any(a['state']=='证据失效' for a in s['attempts'].values() if a['rev']==s['rev']):issues.append('任务证据失效')
        if r.get('proof') and not Path(r['candidate']).is_dir():issues.append('候选不存在')
    return list(dict.fromkeys(issues))

def resume(c,cursor=None):
    if not c.db.is_file():return dict(state='未建档',next='对齐目标并用 launch 建档')
    try:
        probe=copy.copy(c)
        probe.read_timeout=0.25
        s=probe.status()
    except sqlite3.OperationalError as exc:
        if getattr(exc,'sqlite_errorcode',None) not in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):raise
        return dict(state='事务进行中',next='状态待核实，请稍后重查，不重复派单')
    r=s['rounds'][-1] if s['rounds'] else {}
    p=r.get('plan',{})
    m=mission.brief(s)
    usage=summarize(s['usage'])
    rows=sorted((x for x in s['attempts'].values() if x['rev']==s['rev']),key=lambda x:x['seq'])
    latest={x['task']:x for x in rows}
    active=[x for x in s['attempts'].values() if x['state']=='执行中']
    flags=gaps(c,s,r)
    if usage['missing'] or any(x.get('unknown') for x in s['attempts'].values()):flags.append('用量待核实')
    st=r.get('state','未规划')
    state='已合入' if r.get('published') and not r.get('rolledBack') and st=='已验收' else st
    missing=sorted(p.get('suiteBaseline',{}).keys()-r.get('reports',{}).keys())
    failed=[k for k,a in latest.items() if a['state'] in ('阻塞','失败','证据失效')]
    if flags:step='先核对异常，不派单'
    elif active:step='核对在途回执，勿重复派单'
    elif state=='已合入':step='核查剩余目标' if m.get('untouched') else '对照最终验收，勿自动续轮'
    elif state in ('已暂停','已请求暂停','已放弃','已回退'):step='核对原因，必要时重新规划'
    elif failed:step='复查反例和任务边界'
    elif state=='待体验':step='补齐集成报告' if missing else '核对画面与操作，等待人工确认'
    elif state=='已验收':step='核对合入授权'
    elif m and not m['reviewed']:step='完成当前任期及版本的独立认知核对'
    elif state=='待确认':step='等待独立复核' if peer.required(s,p) and r.get('peer',{}).get('epoch')!=s['epoch'] else '展示计划并等待整轮批准'
    elif state=='已批准':
        valid={k for k,a in latest.items() if a['state']=='复验通过'}
        if any(a['state']=='待接管' for a in latest.values()):step='接管并重新验证'
        elif set(p['tasks'])==valid or any(a['state']=='待复验' for a in latest.values()):step='复验候选'
        elif m and not s.get('window') and any(t['model']!='local' for k,t in p['tasks'].items() if k not in valid):step='检查总控计量窗口，未覆盖首轮时不得宣称完整计量'
        else:step='可按已批准计划派单'
    else:step='对齐需求并准备计划'
    token=sha(dump([s['project'],s['epoch'],s['seq'],state,flags,step,failed,missing]).encode())[:24]
    if cursor==token:return dict(cursor=token,changed=False)
    top=(m.get('goal') or s['title'])[:160]
    msg=dict(cursor=token,goal=top,version=s['versionId'][:12],round=s['rev'],epoch=s['epoch'],state=state,next=step)
    if p:msg.update(task=p['goal'][:140],progress=[sum(x['state']=='复验通过' for x in latest.values()),len(p['tasks'])])
    if m.get('untouched'):msg['openGoals']=m['untouched'][:6]
    if flags:msg['issues']=flags[:5]
    if missing and state=='待体验':msg['suites']=missing
    if failed:msg['failures']=failed[:5]
    if active:msg['inFlight']=len(active)
    if usage['parts']:msg['knownTokens']=usage['known']
    return msg

def prepare(c,plan):
    # Reuse the regular plan transaction. Never auto-approve or replace live work.
    s=c.status()
    if s['rounds']:
        old=s['rounds'][-1]
        check(old.get('published') or old['state'] in ('已暂停','已放弃','已回退'),'已有任务，请先核对当前轮次')
    check(not any(a['state']=='执行中' for a in s['attempts'].values()),'仍有在途任务')
    import strategy
    decomposition=strategy.split(plan)
    strategy.rubric(s,plan)
    check(not decomposition['blockers'],' / '.join(decomposition['blockers'][:4]))
    p=dispatch.route_plan(c,plan)
    __import__('strategy').narrow(c,s,p)
    p=strategy.batch(c,s,p)
    history=knowledge.review(s,p)
    hints=p.get('critique',{}).get('notes',[])
    if history['suggestedTests']:hints=hints+['历史检查待核对 '+','.join(history['suggestedTests'][:5])]
    h=c.plan(p,expected_seq=s['seq'])
    after=c.read()
    check(after['rounds'][-1]['hash']==h,'并发变化，重新查看')
    p=after['rounds'][-1]['plan']
    modes=Counter(x['mode'] for x in p['sessions'].values())
    calls=1 if p.get('oneCall') else len(p['tasks'])-modes['local']
    return dict(compactWorker=p.get('compactWorker',False),drive=p.get('drive'),transport=p.get("transport","legacy"),quality=strategy.rubric(after,p),execution=__import__('strategy').level(p),hash=h,goal=p['goal'],stop=p['stop'],risk=p['risk'],budget=p['budget'],calls=calls,
        hard=p['hard'],decision=p.get('decision',''),human=bool(p.get('human')),integration=p.get('integration','candidate'),
        writes=sorted({f for t in p['tasks'].values() for f in t['writes']}),
        tasks={k:[v['module'],v['model'],p['sessions'][k]['mode']] for k,v in p['tasks'].items()},
        checks=sorted(p.get('suiteBaseline',{})),review=peer.required(after,p),warnings=hints+decomposition['notes'],waves=decomposition['waves'],
        file='views/rounds/R'+str(after['rev'])+'/plan.md',state='待确认')


def focus(c,names):
    """Trace only direct or transitive dependents to accepted engineering evidence."""
    check(0<len(names)<=20,'请限定目标范围')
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
    facts=[k for k,f in s['facts'].items() if set(x.casefold() for x in f['files'])&seen and f.get('state')=='已核实']
    risks=[x['index']['code'] for x in s.get('incidents',{}).values() if x['index']['module'] in selected and x['index']['version']==s['versionId']]
    return dict(version=s['versionId'][:12],files=list(base),modules=sorted(selected)[:12],contracts=impact['contracts'][:12],
        tests=impact['tests'][:12],dependents=links[:12],facts=facts[:8],incidents=risks[:6],history=evidence,older=count-len(evidence),
        partial=bool(graph['skipped'] or graph['truncated'] or max(len(links),len(selected),len(impact['contracts']),len(impact['tests']))>12 or len(facts)>8 or len(risks)>6 or graph['drift']))

