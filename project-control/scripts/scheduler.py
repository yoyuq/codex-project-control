"""Plan-time choices only. Runtime never substitutes an unapproved model."""
from core import check,local,dump,summarize
from collections import Counter
from statistics import median
SOL='gpt-6.2-sol'
ASTRA='gpt-6.3-astra'

def describe(root,p,t):
    names=set(t['reads']+t['writes'])-set(t.get('rewrite',[]))
    size=sum(q.stat().st_size for n in names if (q:=local(root,n)).is_file())
    score=dict(reasoning=3 if t.get('complexity')=='deep' or t.get('role')=='visual' else 0,
        coupling=min(2,len(t['deps'])+len(t.get('contracts',[]))),
        risk=3 if p['risk']!='普通' or t.get('critical') else 0,
        context=2 if size>18000 else int(size>8000),
        verification=int(len(t['tests'])<len(t['writes'])),
        retry=3 if t.get('failures',0)>0 else 0)
    return dict(score=score,bytes=size,complexity='deep' if sum(score.values())>=3 else 'standard',
                startup='同模块可先合并草案' if size<4096 and len(t['writes'])==1 else '独立执行')

def history(s,module,level):
    parts=summarize(s['usage'])['parts']
    samples={}
    costs=attribution(s)
    for r in s['rounds']:
        if not r.get('published') or r.get('rolledBack'):continue
        for k,t in r['plan']['tasks'].items():
            if t['module']!=module or t.get('routing',{}).get('complexity')!=level:continue
            if t.get('repairOf'):continue
            group=costs[str(r['rev'])+'/'+k]
            if not group['complete']:continue
            rows=[x for x in s['attempts'].values() if x['rev']==r['rev'] and x['task']==k]
            if not rows or any(a.get('group') or a.get('unknown') or a.get('offline') or a.get('sid') not in parts for a in rows):continue
            models={a['model'] for a in rows}
            if len(models)!=1 or not any(a['state']=='复验通过' for a in rows):continue
            samples.setdefault(models.pop(),[]).append((group['total'],len(rows)-1+len(group['repairs'])))
    return {m:dict(n=len(v),median=median(a for a,b in v),retries=sum(b for a,b in v)) for m,v in samples.items()}

def schedule(c,p):
    s=c.status()
    for t in p['tasks'].values():
        if t.get('routing',{}).get('selected')==t['model']:t['model']='auto'
        if t['model']!='auto':
            if t.get('routing',{}).get('selected')!=t['model']:t.pop('routing',None)
            continue
        info=__import__('portfolio').calibrate(c,s,p,t,describe(c.root,p,t))
        info=__import__('strategy').calibrate(s,t,info)
        if p.get('breaking') or p.get('migration') or t.get('critical') or t.get('failures',0)>0:
            info=dict(info,complexity='deep',floor='风险或返工需高能力模型')
        if info['complexity']=='standard' and ASTRA in p.get('allowedModels',[]):
            refs=__import__('brief34').difficulty(s,t)
            if refs:info=dict(info,complexity='deep',nearest=refs)
        models=p.get('allowedModels',[])
        check(models and set(models)<={SOL,ASTRA},'模型白名单无效')
        options=[m for m in models if info['complexity']!='deep' or m==ASTRA]
        check(options,'高风险需批准高能力模型')
        stats=history(s,t['module'],info['complexity'])
        pick=SOL if SOL in options else ASTRA
        reason='工作量和风险'
        if len(options)>1 and all(stats.get(m,{}).get('n',0)>=3 for m in options):
            pick=min(options,key=lambda m:(stats[m]['retries']/stats[m]['n'],stats[m]['median'],m))
            reason='同模块同难度已合入样本，先返工率再成本'
        t['model']=pick
        t['routing']=dict(info,selected=pick,basis=reason,samples=stats)
    return p

def budget(s,p):
    u=summarize(s['usage'])
    active=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    live=sum(a['state']=='执行中' for a in s['attempts'].values())
    used=sum(v['total'] for v in u['parts'].values() if v['owner']==str(s['rev']))
    reserve=p.get('reserve',0)
    check(type(reserve) is int and reserve>=0,'预留值无效')
    check(not u['missing'] and not any(a.get('unknown') for a in active),'计量待核实')
    check(used+live*reserve+max(reserve,1)<=p['budget'],'本轮预算不足')
    if 'projectBudget' in p:
        check(type(p['projectBudget']) is int and u['known']+live*reserve+max(reserve,1)<=p['projectBudget'],'项目总预算不足')
    return used

def merge(p,keys):
    """Draft only, never combine already dispatched work or tasks with different boundaries."""
    tasks=p['tasks']
    check(len(set(keys))==len(keys)>1 and set(keys)<=tasks.keys(),'合并编号无效')
    first=tasks[keys[0]]
    check(not any(t.get('deps') for t in tasks.values()) and not p.get('factScope'),'依赖或局部依据需人工拆分')
    for k in keys[1:]:
        t=tasks[k]
        check({i:v for i,v in t.items() if i not in ('result','refs','ac')}==
              {i:v for i,v in first.items() if i not in ('result','refs','ac')},'边界、难度或模型不同')
        first['result']+='\n'+t['result']
        for field in ('refs','ac'):first[field]=list(dict.fromkeys(first[field]+t[field]))
        del tasks[k]
    return p


def attribution(s):
    """One engineering charge per native session. Link a defect to its first owning task."""
    totals=summarize(s['usage'])['parts']
    assigned={}
    costs={}
    for r in s['rounds']:
        for k,t in r['plan']['tasks'].items():
            name=str(r['rev'])+'/'+k
            parent=t.get('repairOf')
            if parent:
                check(parent in assigned and int(parent.split('/')[0])<r['rev'],'返工引用须指向历史任务')
                check(assigned[parent][1]==t['module'],'返工模块不匹配')
                check(t.get('defectEvidence','').strip(),'返工缺少缺陷证据')
            origin=assigned[parent][0] if parent else name
            assigned[name]=(origin,t['module'])
            group=costs.setdefault(origin,dict(total=0,repairs=[],sessions=[],complete=True))
            if parent:group['repairs'].append(name)
    used=set()
    covered=set()
    for a in s['attempts'].values():
        name=str(a['rev'])+'/'+a['task']
        group=costs[assigned[name][0]]
        sid=a.get('sid')
        if a.get('group') or a.get('offline') or a.get('unknown') or sid not in totals or totals[sid]['category']!='工程':
            group['complete']=False
            continue
        check(sid not in used,'重复工程会话')
        covered.add(name)
        used.add(sid)
        group['sessions'].append(sid)
        group['total']+=totals[sid]['total']
    for name,(origin,_) in assigned.items():
        if name not in covered:costs[origin]['complete']=False
    for g in costs.values():
        if not g['sessions']:g['complete']=False
    return costs

