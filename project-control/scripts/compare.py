"""Offline three-arm scoring. Inputs must come from a reconciled, frozen trial."""
import learning
from core import check,re
ARMS=('native','github','rc')
PROJECTS={'web','game','algorithm'}
def game_review(row):
    issues=[]
    for key,title in [('visual','Visual quality and detail'),('controls','Control feel')]:
        item=row.get('review',{}).get(key,{})
        if item.get('status')=='rejected':
            issues.append(title+'Failed')
        elif item.get('status')!='accepted' or not str(item.get('ref') or '').strip():
            issues.append(title+'Awaiting confirmation')
    return issues

def compare(report):
    check(set(report)==set(ARMS),'Missing control group')
    seen=set()
    expected={}
    results={}
    for arm in ARMS:
        group=report[arm]
        check(set(group)==PROJECTS,'Incomplete project set')
        rows=[]
        stats={}
        for name,entry in group.items():
            inputs=entry['frozen']
            check(re.fullmatch('[a-f0-9]{64}',inputs) and expected.setdefault(name,inputs)==inputs,'Case baselines differ')
            check(entry['reconciled'] is True,'Reconciliation pending')
            session=entry['sessions']
            ledger=learning.audit(session)
            for r in session:
                check(r['sid'] not in seen and r['total']>0 and r.get('model') and r['model']!='Unknown','Duplicate session or missing usage')
                seen.add(r['sid'])
                rows.append(r)
            gates={'tests','requirements','safe','trace'}
            if name=='game':gates.add('human')
            if name=='web':gates.update(('change','inherit','handoff'))
            if name=='algorithm':gates.add('performance')
            check(gates<=entry['gates'].keys() and all(type(x) is bool for x in entry['gates'].values()),'Acceptance evidence missing')
            passed=all(entry['gates'].values())
            if name=='game' and ('review' in entry or report['rc']['game'].get('build')=='2.0.0-rc.2'):
                passed=passed and not game_review(entry)
            if name in ('web','game') and report['rc'][name].get('build')in ('2.0.0-rc.3','2.0.0-rc.3.1','2.0.0-rc.9','2.0.0-rc.10','2.0.0-rc.18','2.0.0-rc.24','2.0.0-rc.25','2.0.0-rc.26','2.0.0-rc.34','2.0.0-rc.35','2.0.0-rc.36','2.0.0-rc.37','2.0.0-rc.38','2.0.0-rc.39','2.0.0-rc.40','2.0.0-rc.41','2.0.0-rc.42','2.0.0-rc.48','2.0.0-rc.54'):
                passed=passed and not game_review(entry) and bool(entry.get('humanRef'))
            stats[name]=dict(cost=ledger,passed=passed)
        total=learning.audit(rows)
        results[arm]=dict(cost=total,projects=stats,passed=all(r['passed'] for r in stats.values()))
    rc=results['rc']['cost']
    check(rc.get('Management',0)>0 and rc.get('Engineering',0)>0,'RC Register lead and worker together')
    valid=all(x['passed'] for x in results.values())
    delta={k:round(100*(1-rc['total']/results[k]['cost']['total']),2) for k in ARMS[:2]} if valid else None
    return dict(arms=results,qualityComparable=valid,rcSavingsPercent=delta,
        targetsMet=valid and rc['Management']*5<=rc['total'] and rc['total']*10<=7*results['github']['cost']['total'])

