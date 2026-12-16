"""Small orchestration messages. The authoritative plan and receipts stay local."""
from core import *
from collections import Counter

def summary(project,after=None):
    s=project.status()
    r=s['rounds'][-1] if s['rounds'] else {}
    plan=r.get('plan',{})
    u=summarize(s['usage'])
    latest={a['task']:a for a in sorted(s['attempts'].values(),key=lambda x:x['seq']) if a['rev']==s['rev']}
    count=Counter(a['state'] for a in latest.values())
    critical=[{'task':k,'ticket':a['ticket'],'state':a['state']} for k,a in latest.items() if a['state'] not in ('复验通过','执行中')]
    expired=sorted(k for k,f in s['facts'].items() if f.get('state')!='已核实')
    state=r.get('state','未建计划')
    if state=='已验收':state=s.get('external_gate',state)
    marker=sha(dump([s['project'],s['seq'],state,expired,count]).encode())[:20]
    prefix=f"{s['project']}.{s['epoch']}.{s['rev']}."
    marker=prefix+marker
    if after and not after.startswith(prefix):after=None
    if after==marker:return dict(cursor=marker,changed=False)
    managed=sum(x['total'] for x in u['parts'].values() if x['category']=='管理')
    unknown=sum(1 for a in s['attempts'].values() if a.get('unknown') and a.get('sid') not in u['missing'])
    missing=len(u['missing'])+unknown
    result=dict(cursor=marker,project=s['project'],epoch=s['epoch'],round=s['rev'],seq=s['seq'],state=state,counts=dict(count),unstarted=len(plan.get('tasks',{}))-len(latest),issues=critical[:3],moreIssues=max(0,len(critical)-3),expired=expired[:3],expiredCount=len(expired),known=u['known'],management=managed,missing=missing)
    result['version']=s['versionId']
    result['delivery']='待恢复' if s.get('journal') else ('已回退' if state=='已回退' else '已合入' if r.get('published') else '待合入' if state=='已验收' else state)
    result['hostMeter']='open' if s.get('window') else 'closed' if s.get('hostWindows') else 'unbound'
    if not s.get('window') and u['total'] and not missing and s.get('controllers') and not any(x['state']=='执行中' for x in s['attempts'].values()):
        result['managementPercent']=round(100*managed/u['total'],2)
    if after is None:
        result.update(goal=plan.get('goal','')[:160],stop=plan.get('stop','')[:100],hash=r.get('hash'))
    if s.get('mission'):result['mission']=__import__('mission').brief(s)
    return result

def inbox(project,cursor):
    msg=summary(project,cursor)
    if msg.get('changed')==False:return msg
    msg['action']='inspect' if msg['expiredCount'] or msg['missing'] or msg['issues'] or msg['state'] in ('已批准','待确认','待体验','已验收') else 'local'
    return msg

def prepare_revision(project,changes):
    """An approval preview. Preserve original constraints, refuse silent scope expansion."""
    s=project.status()
    check(bool(s['rounds']),'无基线')
    r=s['rounds'][-1]
    check(r['state']=='已验收' and r.get('published'),'先处理未合入或过期证据')
    p=r['plan']
    check(set(changes)==({'goal','stop','tasks','requirements'}|({'decision','targets'} if s.get('mission') else set())),'变更字段不匹配')
    names=set(changes['tasks'])
    check(not p.get('factScope') or names==p['tasks'].keys(),'变更任务集需重新核对依据范围')
    check(names and names<=p['tasks'].keys(),'未知任务需完整重提')
    for k in names:
        check(not set(p['tasks'][k]['deps'])-names,'不能遗漏未重新绑定的依赖')
    check(not set(changes['requirements']).intersection(p['hard']),'硬约束不可覆盖')
    req={k:p['requirements'][k] for k in p['hard']}
    req.update(changes['requirements'])
    draft=dict(p,goal=changes['goal'],stop=changes['stop'],tasks={k:dict(p['tasks'][k],refs=list(req),rewrite=[]) for k in names},requirements=req)
    for field in ('decision','incident','links','boundRules','integration','lifecycle','learned','useSignals','profile','guideText','gitBase','oneCall'):draft.pop(field,None)
    if s.get('mission'):
        draft.update(decision=changes['decision'],targets=changes['targets'],missionId=__import__('mission').digest(s['mission']))
        for t in draft['tasks'].values():
            for field in ('excerpts','repairOf','defectEvidence','approach'):t.pop(field,None)
    for k,t in changes['tasks'].items():
        check(set(t)=={'result','ac'},'扩大范围或改模型需重新规划')
        draft['tasks'][k].update(t)
    from dispatch import route_plan
    draft=route_plan(project,draft)
    from ledger import contract_guard
    contract_guard(s,draft)
    return draft

def verify_batch(c,h,epoch):
    s=c.read()
    r=s['rounds'][-1]
    c.guard(s,r)
    check(s['epoch']==epoch and r['hash']==h,'任期或批准已过期')
    rows=sorted([x for x in s['attempts'].values() if x['rev']==s['rev']],key=lambda a:a['seq'])
    for a in rows:
        if a['state']=='待复验':
            c.verify(a['ticket'],epoch)
    s=c.read()
    fresh={a['task'] for a in s['attempts'].values() if a['rev']==s['rev'] and c.evidence_valid(a)}
    if fresh==set(r['plan']['tasks']):
        c.finish(h,expected_epoch=epoch)
    return summary(c)


def approved_cycle(c,h,epoch,launch=None):
    # Explicitly opt in via the hashed plan. One wave only; no retry or automatic next round.
    from dispatch import wave
    s=c.read()
    r=s['rounds'][-1]
    c.guard(s,r)
    check(r['plan'].get('trustedGate') is True and r['plan'].get('delivery','inline')=='inline','未批准自动验证')
    check(r['plan']['risk']=='普通' and s['epoch']==epoch and r['hash']==h,'需要人工复核')
    started=wave(c,h,epoch,**({'worker':launch} if launch else {}))
    if any('blocked' in x for x in started):return dict(summary=summary(c),blocked=started)
    state=c.read()
    if any(state['attempts'][x['ticket']]['state']!='待复验' for x in started):
        return dict(summary=summary(c),blocked=started)
    return dict(summary=verify_batch(c,h,epoch))
