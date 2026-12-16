"""Decide what needs attention, without launching agents or approving revisions."""
from core import check,sha,dump
import mission,learning,scheduler

def identity(t):
    return mission.digest([t['module'],sorted(t['writes']),t['result'].strip(),t.get('approach','')])

def failures(s):
    rows={}
    for x in sorted(s['attempts'].values(),key=lambda a:a['seq']):
        r=s['rounds'][x['rev']-1]
        k=identity(r['plan']['tasks'][x['task']])
        if x['state']=='失败':rows.setdefault(k,[]).append(x['ticket'])
        elif x['state']=='复验通过' and r.get('published') and not r.get('rolledBack'):rows.pop(k,None)
    return rows

def prevent(s,t):
    check(len(failures(s).get(identity(t),[]))<2,'同一方案已失败两次，须保留反例并调整方案')

def recommend(c):
    s=c.status()
    check(s.get('mission'),'请使用 launch 初始化完整总控')
    b=mission.brief(s)
    r=s['rounds'][-1] if s['rounds'] else {}
    p=r.get('plan',{})
    review=r.get('review',{})
    advice=[]
    attempts=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    if s.get('journal'):advice.append('先恢复中断的版本操作')
    if s.get('external_gate') or any(x.get('state')!='已核实' for x in s['facts'].values()):advice.append('核对外部变更和过期事实')
    if 'rejected' in (review.get('visual'),review.get('controls')):advice.append('保留被拒版本，按反馈修订并重新审批')
    if not b['reviewed']:advice.append('核对项目事实，取得本版本独立评分')
    if any(a['state']=='执行中' for a in attempts):advice.append('先核对在途状态，避免重复派单')
    if any(a['state']=='阻塞' for a in attempts):advice.append('先裁定执行异议，再拟修订')
    if any(a['state']=='失败' for a in attempts):advice.append('提取反例，复查依赖与拆分')
    state=r.get('state')
    if state=='待体验' and set(p.get('suiteBaseline',{}))-r.get('reports',{}).keys():advice.append('先补齐独立集成报告')
    if state=='待体验':advice.append('对照双屏，核对操作和视觉')
    if state=='待确认':advice.append('展示本轮计划并等待批准')
    if state=='已验收' and not r.get('published'):advice.append('核对合入授权')
    if not advice:
        if state=='已批准':advice.append('先核对当前派单和复验状态')
        elif b['untouched']:advice.append('优先规划未覆盖目标')
        else:advice.append('核对最终验收，不自动加派任务')
    return dict(goal=b['goal'],epoch=s['epoch'],rev=s['rev'],state=state,missing=b['untouched'],next=advice,
        issues=review.get('notes','')[:180],retryStops=[ids[-2:] for ids in failures(s).values() if len(ids)>=2][:5],
        signals=[x['id'] for x in learning.candidates(s) if x['status']=='待确认'][:6],
        changed=p.get('targets',{}),modelCalls=0)

