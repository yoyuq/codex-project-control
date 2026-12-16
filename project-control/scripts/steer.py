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
        if x['state']=='Failure':rows.setdefault(k,[]).append(x['ticket'])
        elif x['state']=='Verification passed' and r.get('published') and not r.get('rolledBack'):rows.pop(k,None)
    return rows

def prevent(s,t):
    check(len(failures(s).get(identity(t),[]))<2,'Same approach failed twice, Retain counterexample and revise approach')

def recommend(c):
    s=c.status()
    check(s.get('mission'),'Use launch to initialize full control')
    b=mission.brief(s)
    r=s['rounds'][-1] if s['rounds'] else {}
    p=r.get('plan',{})
    review=r.get('review',{})
    advice=[]
    attempts=[a for a in s['attempts'].values() if a['rev']==s['rev']]
    if s.get('journal'):advice.append('Recover interrupted version action first')
    if s.get('external_gate') or any(x.get('state')!='Verified' for x in s['facts'].values()):advice.append('Check external changes and stale facts')
    if 'rejected' in (review.get('visual'),review.get('controls')):advice.append('Keep rejected version, Revise from feedback and request approval again')
    if not b['reviewed']:advice.append('Review project facts, Get independent score for this version')
    if any(a['state']=='Running' for a in attempts):advice.append('Check pending work first, Avoid duplicate dispatch')
    if any(a['state']=='Blocked' for a in attempts):advice.append('Resolve worker objections first, then draft revision')
    if any(a['state']=='Failure' for a in attempts):advice.append('Extract counterexample, Review dependencies and breakdown')
    state=r.get('state')
    if state=='Awaiting user evaluation' and set(p.get('suiteBaseline',{}))-r.get('reports',{}).keys():advice.append('Complete independent integration report first')
    if state=='Awaiting user evaluation':advice.append('Compare both viewports, Review controls and visuals')
    if state=='Awaiting confirmation':advice.append('Show plan and await approval')
    if state=='Accepted' and not r.get('published'):advice.append('Verify merge authorization')
    if not advice:
        if state=='Approved':advice.append('Check current assignments and verification')
        elif b['untouched']:advice.append('Plan uncovered goals first')
        else:advice.append('Review final acceptance, Do not auto-assign more work')
    return dict(goal=b['goal'],epoch=s['epoch'],rev=s['rev'],state=state,missing=b['untouched'],next=advice,
        issues=review.get('notes','')[:180],retryStops=[ids[-2:] for ids in failures(s).values() if len(ids)>=2][:5],
        signals=[x['id'] for x in learning.candidates(s) if x['status']=='Awaiting confirmation'][:6],
        changed=p.get('targets',{}),modelCalls=0)

