"""Finite, approval-bound event pump. Never invokes a planning model."""
from core import check, dump, sha, authority, summarize
import native_bridge, dispatch, host, desk

def validate(p):
    if 'drive' not in p:return
    cfg=p['drive']
    check(type(cfg) is dict and set(cfg)=={'calls','promote'},'必须写明调用上限和合入选择')
    check(type(cfg['calls']) is int and cfg['calls']>=0 and type(cfg['promote']) is bool,'执行计划字段类型错误')
    check(p.get('trustedGate') is True and p.get('risk')=='普通' and p.get('delivery','inline')=='inline','仅对已审阅的普通文本任务开放')
    check(not any(p.get(key) for key in ('breaking','migration','oneCall','trustedNativeTests','retries')),'迁移、破坏性变更、合批、本机测试或自动重试需独立处理')
    check(not any(t.get('critical') for t in p['tasks'].values()),'关键任务需独立复核')
    remote=sum(t['model']!='local' for t in p['tasks'].values())
    check(remote==cfg['calls'],'派单数须与本轮非本地任务相符')
    if remote:
        check(p.get('transport')=='readonly' and type(p.get('reserve')) is int and p['reserve']>0,'自动调度只允许已列明预留的只读执行')
        check(type(p.get('projectBudget')) is int and p['projectBudget']>0 and p['budget']>=remote*p['reserve'],'请核对项目与整轮预算')
    if cfg['promote']:
        check(p.get('integration')=='workspace' and not p.get('human') and not p.get('integrationTests'),'合入需明确授权且无待人工项')

def intake(s,h,epoch):
    check(s['rounds'],'未登记计划')
    r=s['rounds'][-1]
    check(s['epoch']==epoch and r['hash']==h,'任期或计划已改变')
    check('drive' in r['plan'],'当前计划未授权本地调度')
    validate(r['plan'])
    return r

def control(s,p):
    u=summarize(s['usage'])
    check(not u['missing'] and not any(x.get('unknown') for x in s['attempts'].values()),'计量待核对')
    if p['drive']['calls']:
        check(s.get('window',{}).get('sid')==s['controller'],'总控窗口未覆盖')
    if 'projectBudget' in p:check(u['known']<=p['projectBudget'],'已达项目预算边界')
    used=sum(v['total'] for v in u['parts'].values() if v['owner']==str(s['rev']))
    check(used<=p['budget'],'本轮预算溢出')
    if p.get('formalTrial'):
        room=__import__('isolation').remaining(s)
        check(room['managementLeft']>=0 and room['left']>=0,'正式试验超额')
    return u['known']

def before_claim(s,r,key):
    p=r['plan']
    if 'drive' not in p:return
    control(s,p)
    rows=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    check(not any(a['state'] in ('失败','阻塞','已隔离','待接管') for a in rows),'本轮发生异常，先复核')
    check(not any(a['task']==key for a in rows),'禁止同一任务重复派单')
    if p['tasks'][key]['model']!='local':
        check(sum(p['tasks'][x['task']]['model']!='local' for x in rows)<p['drive']['calls'],'超过批准的执行次数')

def decide(c,s,h,epoch):
    r=intake(s,h,epoch);p=r['plan']
    if r['state']!='已批准':
        if r['state']=='已验收' and r.get('published'):return 'done',[]
        if r['state']=='已验收' and p['drive']['promote']:
            control(s,p)
            return 'promote',[]
        return 'review',[]
    if any(a['state']=='执行中' for a in s['attempts'].values()):return 'busy',[]
    c.guard(s,r)
    control(s,p)
    rows=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    bad=[a['task'] for a in rows if a['state'] not in ('待复验','复验通过')]
    if bad:return 'exception',bad
    pending=[a['ticket'] for a in rows if a['state']=='待复验']
    if pending:return 'verify',pending
    check(all(c.evidence_valid(a) for a in rows),'候选证据过期')
    done={a['task'] for a in rows}
    if done==set(p['tasks']):return 'gate',[]
    return 'dispatch',[k for k,t in p['tasks'].items() if k not in done and set(t['deps'])<=done]

def drive(c,h,epoch,signature=None):
    s=c.read()
    authority.access(s,c.token,epoch)
    r=intake(s,h,epoch)
    if signature is not None:
        check(r['state']=='待确认','已处理过此批准')
        c.approve(h,signature)
    events=[]
    def end(status,issues=None):
        native_bridge.refresh(c)
        current=c.read()
        state=current['rounds'][-1]
        rows=[v for v in current['attempts'].values() if v['rev']==r['rev']]
        reply=dict(outcome=status,stage=state['state'],round=r['rev'],progress=[sum(x['state']=='复验通过' for x in rows),len(r['plan']['tasks'])],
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
                check(keys,'依赖未就绪')
                launched=dispatch.wave(c,h,epoch)
                if any('blocked' in x for x in launched):
                    return end('exception',[str(x['blocked'])[:120] for x in launched if 'blocked' in x])
            elif action=='verify':
                for tid in keys:
                    if c.verify(tid,epoch)!='复验通过':return end('exception',[tid])
            elif action=='gate':
                if s.get('window'):
                    with c.tx('调度结算') as live:
                        active=intake(live,h,epoch)
                        c.guard(live,active)
                        host.checkpoint(live)
                    control(c.read(),r['plan'])
                c.finish(h,expected_epoch=epoch)
            elif action=='promote':c.integrate(h,epoch)
        except (ValueError,OSError) as e:
            return end('exception',[str(e)[:140]])
    return end('exception',['超过本轮有限步骤'])

def delta(c,cursor=None):
    s=c.status()
    r=s['rounds'][-1] if s['rounds'] else {}
    state=r.get('state','未规划')
    signals=desk.gaps(c,s,r)
    u=summarize(s['usage'])
    if u['missing'] or any(x.get('unknown') for x in s['attempts'].values()):signals.append('计量待核对')
    if r.get('published') and state=='已验收':state='已合入'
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

