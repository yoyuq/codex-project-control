"""Read-only CLI execution and independent transaction binding."""
import json
from core import sha,check,dump,Path

def validate(p):
    if p.get('formalTrial') is True:check(p.get('transport')=='readonly' and type(p.get('projectBudget')) is int and p.get('projectBudget',0) in range(1,78891),'Formal read-only plans require a project budget')
    if 'compactWorker' in p:
        check(type(p['compactWorker']) is bool and p.get('transport')=='readonly','Short briefs require independent read-only candidates')
    if p.get('transport')=='readonly':
        for t in p.get('tasks',{}).values():
            if t.get('writes') and t.get('model')!='local':
                check(not __import__('re').search(r'(?:^|[.,;\s\u3002\uff1b\uff0c])(?:\u4ec5\u89c4\u5212|\u53ea\u505a\u89c4\u5212|\u7981\u6b62\u751f\u6210\u4ee3\u7801|\u53ea\u89c4\u5212\u4e0d\u5199\u4ee3\u7801|Planning only|Plan only|Do not generate code|Plan without writing code)(?:[.,;\s\u3002\uff1b\uff0c]|$)',str(t.get('result','')),flags=__import__('re').I),'Planning restriction conflicts with code delivery. Revise task card first')
    if 'transport' not in p:return
    check(p['transport'] in ('native','readonly'),'Unknown scheduling mode')
    check(p.get('delivery','inline')=='inline','Text candidates only')
    check(all(t['model'] in ('auto','gpt-6.2-sol','gpt-6.3-astra','local') for t in p['tasks'].values()),'Pin a model')
    if p['transport']=='readonly':check(not p.get('oneCall'),'Read-only mode requires independent tickets')

def verify(sid,packet):
    import runner
    check(sid!=packet['controller'] and packet['ticket'] and packet['plan'],'Incomplete assignment ID')
    actual,mode,usage=runner.native(sid,None)
    check(mode=='read-only' and actual==packet['model'] and usage,'Model, Usage or isolation mismatch')
    sent=[];replies=[];completed=0
    with runner.session_file(sid).open(encoding='utf8') as stream:
        for line in stream:
            j=json.loads(line);v=j.get('payload',{});kind=v.get('type','')
            if j['type']=='session_meta':check(v['id']==sid,'Wrong owner of native log')
            if j['type']=='event_msg' and kind=='task_complete':completed+=1
            if j['type']=='turn_context':check(v.get('sandbox_policy',{}).get('type')=='read-only' and v['model']==actual,'Permissions or model changed')
            if j['type']!='response_item':continue
            check(not kind.endswith('_call') and kind!='local_shell_call','Read-only delivery forbids tool use')
            if kind=='message' and v['role'] in ('user','assistant'):
                for x in v['content']:
                    t=x.get('text','')
                    if v['role']=='user':
                        if not t.startswith('<environment_context>'):sent.append(t)
                    else:replies.append(t)
    check(completed==1 and len(sent)==1 and replies,'Missing unique task or completion receipt')
    check(sha(sent[0].encode())==packet['promptHash'] and packet['ticket'] in sent[0],'Task card mismatch')
    reply=json.loads(replies[-1])
    check(reply['ticket']==packet['ticket'] and sha(dump(reply).encode())==packet['answerHash'],'Candidate differs from native log')
    return reply

def budget(rows,controllers,workers):
    import learning
    check(all(type(x) is int and x>=0 for x in (controllers,workers)),'Invalid estimated sessions')
    check(all(x.get('matched') is True for x in rows),'Unreconciled')
    totals=learning.audit(rows) if rows else {}
    spent=totals.get('total',0);management=totals.get('Management',0)
    rest=78890-spent;admin=15778-management
    check(all(x["total"]>0 for x in rows),"Zero-usage samples prohibited")
    estimates={}
    for role,n in [('Management',controllers),('Engineering',workers)]:
        values=[x['total'] for x in rows if x['category']==role]
        estimates[role]=min(values)*n if values else None
    return dict(total=spent,management=management,left=rest,managementLeft=admin,
        perLead=admin//controllers if controllers else None,hardStop=rest<=0 or admin<0 or (controllers>0 and admin==0),
        historicalWarning=(estimates['Management'] or 0)>admin or sum(v or 0 for v in estimates.values())>rest,
        managementFraction=management/spent if spent else None,estimates=estimates)


def remaining(s):
    from core import summarize
    w=s.get('window',{})
    check(w.get('full') is True and w.get('sid')==s['controller'],'Formal trial requires a separate full window')
    known=summarize(s['usage'])
    check(not known['missing'],'Missing usage')
    rows=[dict(v,sid=k,matched=True) for k,v in known['parts'].items()]
    check(w['sid'] in known['parts'] and known['parts'][w['sid']]['category']=='Management','Missing lead usage')
    return budget(rows,0,1)
