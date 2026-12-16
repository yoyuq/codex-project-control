"""Project objectives are bound to the signed round and retained across changes."""
from core import check,sha,dump,stamp
from quality import grade

def digest(x):return sha(dump(x).encode())

def validate(m):
    check(isinstance(m,dict) and set(m)=={'goal','rules','outcomes','domain','keyHash'},'总纲字段不完整')
    check(m['domain'] in ('game','web','algorithm','service','other'),'工程领域无效')
    check(isinstance(m['goal'],str) and m['goal'].strip(),'目标为空')
    for k in ['rules','outcomes']:
        check(isinstance(m[k],dict) and m[k] and all(x.strip() and v.strip() for x,v in m[k].items()),'缺硬约束或最终验收')
    check(not m['rules'].keys() & m['outcomes'].keys(),'约束与成果编号冲突')
    import re
    check(re.fullmatch('[a-f0-9]{64}',m['keyHash']),'须冻结独立题库指纹')

def current(s):
    return s.get('mission')

def align(c,s,p):
    m=current(s)
    if not m:return p
    validate(m)
    check(p.get('delivery','inline')=='inline','总控工程采用隔离回执')
    check(p.get('missionId')==digest(m),'目标过期，重新对齐')
    check(p.get('direction')==m['goal'],'方向偏移，需调整计划或签署改向')
    check(set(m['rules'])<=set(p['hard']) and all(p['requirements'].get(k)==v for k,v in m['rules'].items()),'长期约束被删改')
    targets=p.get('targets',{})
    check(targets and set(targets)<=m['outcomes'].keys(),'未关联目标')
    for k,refs in targets.items():
        check(isinstance(refs,list) and refs and set(refs)<=p['requirements'].keys()-set(p['hard']),'目标需关联正向需求')
    check(set().union(*map(set,targets.values()))==p['requirements'].keys()-set(p['hard']),'存在无目标的需求')
    check(not p.get('questions'),'关键问题尚未确认')
    check(p.get('decision','').strip(),'需说明拆分理由和取舍')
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
    if current(s):check(ready(s),'须完成当前总控与工程版本的独立认知核对')

def assess(c,key,answers):
    with c.tx('独立认知核对') as s:
        m=current(s)
        check(m and digest(key)==m['keyHash'],'题库未冻结或不匹配')
        marks=grade(key,answers)
        ok=all(g['passed'] is True for g in marks.values())
        s['exam']=dict(id=digest(m),epoch=s['epoch'],version=s['versionId'],passed=ok,scores=marks,answers=digest(answers))
        s['_detail']=dict(exam=s['exam'])
        return s['exam']

def redirect(c,m,signature):
    import authority
    validate(m)
    with c.tx('变更长期目标') as s:
        check(current(s) and not s.get('journal'),'无总纲或合入未完成')
        check(not any(a['state']=='执行中' for a in s['attempts'].values()),'先核对在途任务')
        if s['rounds']:check(s['rounds'][-1]['state'] in ('已暂停','已放弃','已回退') or s['rounds'][-1].get('published'),'先暂停或结束当前轮')
        ref=authority.verify(s,'redirect',signature,m)
        s.setdefault('historyGoals',[]).append(dict(old=current(s),ref=ref,seq=s['seq']+1))
        s['mission']=m
        s.pop('exam',None)
        s['_detail']=dict(goal=m['goal'],authorization=ref)

