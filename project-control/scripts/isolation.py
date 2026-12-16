"""Read-only CLI execution and independent transaction binding."""
import json
from core import sha,check,dump,Path

def validate(p):
    if p.get('formalTrial') is True:check(p.get('transport')=='readonly' and type(p.get('projectBudget')) is int and p.get('projectBudget',0) in range(1,78891),'正式只读计划须有项目预算')
    if 'compactWorker' in p:
        check(type(p['compactWorker']) is bool and p.get('transport')=='readonly','精简说明仅限独立只读候选')
    if p.get('transport')=='readonly':
        for t in p.get('tasks',{}).values():
            if t.get('writes') and t.get('model')!='local':
                check(not __import__('re').search(r'(?:^|[。；，;\s])(?:仅规划|只做规划|禁止生成代码|只规划不写代码)(?:[。；，;\s]|$)',str(t.get('result',''))),'规划限制与代码交付冲突，先修订任务卡')
    if 'transport' not in p:return
    check(p['transport'] in ('native','readonly'),'未知调度方式')
    check(p.get('delivery','inline')=='inline','仅文本候选')
    check(all(t['model'] in ('auto','gpt-6.2-sol','gpt-6.3-astra','local') for t in p['tasks'].values()),'需固定模型')
    if p['transport']=='readonly':check(not p.get('oneCall'),'只读接入当前只允许独立票据')

def verify(sid,packet):
    import runner
    check(sid!=packet['controller'] and packet['ticket'] and packet['plan'],'派单标识不完整')
    actual,mode,usage=runner.native(sid,None)
    check(mode=='read-only' and actual==packet['model'] and usage,'模型、计量或沙箱不符')
    sent=[];replies=[];completed=0
    with runner.session_file(sid).open(encoding='utf8') as stream:
        for line in stream:
            j=json.loads(line);v=j.get('payload',{});kind=v.get('type','')
            if j['type']=='session_meta':check(v['id']==sid,'原生记录归属错误')
            if j['type']=='event_msg' and kind=='task_complete':completed+=1
            if j['type']=='turn_context':check(v.get('sandbox_policy',{}).get('type')=='read-only' and v['model']==actual,'会话权限或模型变化')
            if j['type']!='response_item':continue
            check(not kind.endswith('_call') and kind!='local_shell_call','只读交付禁止工具调用')
            if kind=='message' and v['role'] in ('user','assistant'):
                for x in v['content']:
                    t=x.get('text','')
                    if v['role']=='user':
                        if not t.startswith('<environment_context>'):sent.append(t)
                    else:replies.append(t)
    check(completed==1 and len(sent)==1 and replies,'缺少唯一任务或完成回执')
    check(sha(sent[0].encode())==packet['promptHash'] and packet['ticket'] in sent[0],'任务卡不符')
    reply=json.loads(replies[-1])
    check(reply['ticket']==packet['ticket'] and sha(dump(reply).encode())==packet['answerHash'],'候选与原生记录不符')
    return reply

def budget(rows,controllers,workers):
    import learning
    check(all(type(x) is int and x>=0 for x in (controllers,workers)),'预计会话数无效')
    check(all(x.get('matched') is True for x in rows),'未对账')
    totals=learning.audit(rows) if rows else {}
    spent=totals.get('total',0);management=totals.get('管理',0)
    rest=78890-spent;admin=15778-management
    check(all(x["total"]>0 for x in rows),"不得使用零用量样本")
    estimates={}
    for role,n in [('管理',controllers),('工程',workers)]:
        values=[x['total'] for x in rows if x['category']==role]
        estimates[role]=min(values)*n if values else None
    return dict(total=spent,management=management,left=rest,managementLeft=admin,
        perLead=admin//controllers if controllers else None,hardStop=rest<=0 or admin<0 or (controllers>0 and admin==0),
        historicalWarning=(estimates['管理'] or 0)>admin or sum(v or 0 for v in estimates.values())>rest,
        managementFraction=management/spent if spent else None,estimates=estimates)


def remaining(s):
    from core import summarize
    w=s.get('window',{})
    check(w.get('full') is True and w.get('sid')==s['controller'],'正式试验需独立全量窗口')
    known=summarize(s['usage'])
    check(not known['missing'],'计量缺失')
    rows=[dict(v,sid=k,matched=True) for k,v in known['parts'].items()]
    check(w['sid'] in known['parts'] and known['parts'][w['sid']]['category']=='管理','缺少总控计量')
    return budget(rows,0,1)
