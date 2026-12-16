"""Read cumulative native counters only for the bound controller session."""
from core import check,now,summarize,record,ZERO
import runner,authority

def snapshot(s):
    sid=s['controller']
    model,_,usage=runner.native(sid,None)
    check(model and usage and all(type(usage.get(k))==int and usage[k]>=0 for k in ZERO)
          and usage['cached_input_tokens']<=usage['input_tokens'],'Lead native usage unknown, Do not count as zero')
    return model,{k:usage[k] for k in ZERO}

def start(c,epoch,full=False):
    with c.tx('Lead usage start') as s:
        authority.access(s,c.token,epoch)
        sid=s['controller']
        check('window' not in s and sid not in s['usage'],'Window open or already registered')
        model,base=snapshot(s)
        if full:
            check(model!='Unknown' and model==s['model'],'Actual lead model mismatch')
            base=dict(ZERO)
        s['window']=dict(sid=sid,model=model,base=base,at=now(),full=full)
        s['_detail']=dict(sid=sid,model=model)
        return dict(sid=sid,model=model,base=base)

def checkpoint(s,close=False):
    w=s.get('window')
    check(w and w['sid']==s['controller'],'No active lead window')
    sid=w['sid']
    model,last=snapshot(s)
    check(model==w['model'],'Model changed during window')
    if sid not in s['usage']:
        record(s['usage'],sid,0,w['base'],'Management','control')
        s.setdefault('controllers',[]).append(dict(sid=sid,model=model,start=w['at'],source='host'))
    seq=len(s['usage'][sid]['events'])
    u=record(s['usage'],sid,seq,last,'Management','control')
    check(sid not in u['missing'],'Lead counter reset or gap')
    part=u['parts'][sid]
    if close:
        check(part['total']>0 and not any(a['state']=='Running' for a in s['attempts'].values()),'Invalid usage or still running')
        s.setdefault('hostWindows',[]).append(dict(w,end=now(),last=last))
        del s['window']
    return part

def stop(c,epoch):
    with c.tx('Close lead accounting') as s:
        authority.access(s,c.token,epoch)
        part=checkpoint(s,True)
        s['_detail']=dict(sid=s['controller'],total=part['total'])
        return part

def economics(table):
    import compare
    result=compare.compare(table)
    b=result['arms']['github']['cost']['total']
    rc=result['arms']['rc']['cost']
    total=b*7//10
    return dict(ceiling=total,managementCeiling=total//5,actual=rc['total'],workers=rc['Engineering'],
                control=rc['Management'],workerExcessEvenIfManagementFree=max(0,rc['Engineering']-total),
                qualityComplete=result['qualityComparable'],targetsMet=result['targetsMet'])

def check_release(table,path=None):
    import compare
    result=compare.compare(table)
    missing=__import__('certify').verify(path,table) if path else ['Missing independent evidence directory']
    if path and not missing:missing.extend(__import__('certify').native_check(table))
    if result['arms']['github']['cost']['total']!=112701 or result['arms']['native']['cost']['total']!=74833:
        missing.append('Frozen baseline usage mismatch')
    for arm in ('native','github','rc'):
        for project,row in table[arm].items():
            if not all(x.get('matched') is True for x in row['sessions']):missing.append(arm+'/'+project+'/Native reconciliation')
            if project in ('game','web'):
                missing.extend(arm+'/'+issue for issue in compare.game_review(row))
                if not row.get('humanRef'):missing.append(arm+'/Human confirmation reference')
            if not row.get('evidence'):missing.append(arm+'/'+project+'/Acceptance report reference')
    for k,v in table['rc'].items():
        if not any(x['category']=='Management' for x in v['sessions']):missing.append(k+'/Management')
        if not any(x['category']=='Engineering' for x in v['sessions']):missing.append(k+'/Engineering')
        if not all(x.get('matched') is True for x in v['sessions']):missing.append(k+'/Usage')
        if v.get('frozenPlan') is not False:missing.append(k+'/Missing planning verification')
        if v.get('windowClosed') is not True:missing.append(k+'/Lead accounting')
        if v.get('build')!='2.0.0-rc.54':missing.append(k+'/Build version')
    if not result['qualityComparable']:missing.append('Quality or experience')
    if not result['targetsMet']:missing.append('Cost target')
    if missing:result.update(rcSavingsPercent=None,targetsMet=False)
    return dict(passed=not missing,missing=missing,comparison=result)

