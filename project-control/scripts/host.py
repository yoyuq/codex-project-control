"""Read cumulative native counters only for the bound controller session."""
from core import check,now,summarize,record,ZERO
import runner,authority

def snapshot(s):
    sid=s['controller']
    model,_,usage=runner.native(sid,None)
    check(model and usage and all(type(usage.get(k))==int and usage[k]>=0 for k in ZERO)
          and usage['cached_input_tokens']<=usage['input_tokens'],'总控原生用量不明，不能按零处理')
    return model,{k:usage[k] for k in ZERO}

def start(c,epoch,full=False):
    with c.tx('总控计量起点') as s:
        authority.access(s,c.token,epoch)
        sid=s['controller']
        check('window' not in s and sid not in s['usage'],'窗口未关闭或已登记')
        model,base=snapshot(s)
        if full:
            check(model!='未知' and model==s['model'],'总控实际模型不符')
            base=dict(ZERO)
        s['window']=dict(sid=sid,model=model,base=base,at=now(),full=full)
        s['_detail']=dict(sid=sid,model=model)
        return dict(sid=sid,model=model,base=base)

def checkpoint(s,close=False):
    w=s.get('window')
    check(w and w['sid']==s['controller'],'无当前总控窗口')
    sid=w['sid']
    model,last=snapshot(s)
    check(model==w['model'],'计量窗口期间模型变化')
    if sid not in s['usage']:
        record(s['usage'],sid,0,w['base'],'管理','control')
        s.setdefault('controllers',[]).append(dict(sid=sid,model=model,start=w['at'],source='host'))
    seq=len(s['usage'][sid]['events'])
    u=record(s['usage'],sid,seq,last,'管理','control')
    check(sid not in u['missing'],'总控计数器重置或出现缺口')
    part=u['parts'][sid]
    if close:
        check(part['total']>0 and not any(a['state']=='执行中' for a in s['attempts'].values()),'无有效用量或仍在执行')
        s.setdefault('hostWindows',[]).append(dict(w,end=now(),last=last))
        del s['window']
    return part

def stop(c,epoch):
    with c.tx('关闭总控计量') as s:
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
    return dict(ceiling=total,managementCeiling=total//5,actual=rc['total'],workers=rc['工程'],
                control=rc['管理'],workerExcessEvenIfManagementFree=max(0,rc['工程']-total),
                qualityComplete=result['qualityComparable'],targetsMet=result['targetsMet'])

def check_release(table,path=None):
    import compare
    result=compare.compare(table)
    missing=__import__('certify').verify(path,table) if path else ['缺独立证据目录']
    if path and not missing:missing.extend(__import__('certify').native_check(table))
    if result['arms']['github']['cost']['total']!=112701 or result['arms']['native']['cost']['total']!=74833:
        missing.append('冻结对照用量不符')
    for arm in ('native','github','rc'):
        for project,row in table[arm].items():
            if not all(x.get('matched') is True for x in row['sessions']):missing.append(arm+'/'+project+'/原生对账')
            if project in ('game','web'):
                missing.extend(arm+'/'+issue for issue in compare.game_review(row))
                if not row.get('humanRef'):missing.append(arm+'/真人确认引用')
            if not row.get('evidence'):missing.append(arm+'/'+project+'/验收报告引用')
    for k,v in table['rc'].items():
        if not any(x['category']=='管理' for x in v['sessions']):missing.append(k+'/管理')
        if not any(x['category']=='工程' for x in v['sessions']):missing.append(k+'/工程')
        if not all(x.get('matched') is True for x in v['sessions']):missing.append(k+'/计量')
        if v.get('frozenPlan') is not False:missing.append(k+'/缺少实际规划验证')
        if v.get('windowClosed') is not True:missing.append(k+'/总控结算')
        if v.get('build')!='2.0.0-rc.54':missing.append(k+'/构建版本')
    if not result['qualityComparable']:missing.append('质量或体验')
    if not result['targetsMet']:missing.append('成本目标')
    if missing:result.update(rcSavingsPercent=None,targetsMet=False)
    return dict(passed=not missing,missing=missing,comparison=result)

