"""Routing is set before signing. This module never opens a model session."""
from core import check,local,stamp
import scheduler,learning
from statistics import median

def bounded(c,s,p,t):
    if not (t.get('outputMode')=='patch' and len(t['writes'])==1 and t.get('excerpts') and
        set(t['writes'])<=t['excerpts'].keys() and t.get('role','logic')=='logic' and p['risk']=='Ordinary' and
        t.get('tests') and not any(t.get(k) for k in ('critical','contracts','deps','failures','repairOf','rewrite','separate'))):return False
    if s.get('mission',{} ) and s['mission']['domain'] in ('game','algorithm'):return False
    if any(a['state'] in ('Failure','Blocked') and a['rev']==s['rev'] for a in s['attempts'].values()):return False
    return sum(b-a+1 for f in t['writes'] for a,b in t['excerpts'][f]['lines'])<=14

def calibrate(c,s,p,t,info):
    if not p.get('calibrate'):return info
    flag=bounded(c,s,p,t)
    if flag:
        info.update(original=info['complexity'],complexity='standard',reason='Frozen narrow change, Retain original checks')
    if t.get('role')=='visual' or t.get('critical') or p['risk']!='Ordinary' or t.get('repairOf') or t.get('failures'):
        info.update(complexity='deep',reason='Preserve quality or address rework risk')
    return info

def estimate(p,rows,controllers,limit):
    learning.audit(rows)
    check(type(controllers)==int and controllers>=1 and type(limit)==int and limit>0,'Invalid budget')
    check(all(x.get('matched') is True and x['total']>0 for x in rows),'Unreconciled record')
    workers=[t['model'] for t in p['tasks'].values() if t['model']!='local']
    if p.get('oneCall'):workers=workers[:1]
    def sample(kind,model=None):
        values=[x['total'] for x in rows if x['category']==kind and (not model or x['model']==model)]
        if not values:return None
        return median(values)
    ctl=sample('Management')
    predicted=[sample('Engineering',m) for m in workers]
    gaps=sorted({m for m,v in zip(workers,predicted) if v is None})
    if ctl is None:gaps.append('Management')
    if gaps:return dict(status='Missing sample',missing=gaps,forecast=None)
    total=controllers*ctl+sum(predicted)
    return dict(status='Overrun risk' if total>limit or controllers*ctl*5>limit else 'Within estimate',
        forecast=total,management=controllers*ctl,calls=controllers+len(workers),modelCalls=0,
        caveat='Same-model historical median, Excludes new rework and review, Not actual charges')

