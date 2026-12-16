"""Plan critique and artifact-bound review. No calls to model endpoints."""
from core import check,scan,Path,sha,local
import knowledge,mission,re
from collections import defaultdict,deque

def impact(c,s,writes):
    inv=knowledge.inventory(c,s)
    rev=defaultdict(set)
    for src,dst in inv['edges']:rev[dst.casefold()].add(src)
    seen={w.casefold() for w in writes}
    q=deque(seen)
    affected=[]
    while q:
        for name in sorted(rev[q.popleft()]):
            if name.casefold() not in seen:
                seen.add(name.casefold());affected.append(name);q.append(name.casefold())
    return dict(hashes=__import__('core').stamp(c.root,affected),downstream=sorted(affected),skipped=inv['skipped'],partial=inv['truncated'],unregistered=[x for x in inv['review'] if x[1].casefold() in seen])

def inspect(c,s,p):
    tasks=p['tasks']
    writes={f for t in tasks.values() for f in t['writes']}
    report=impact(c,s,writes)
    issues=[]
    def need(ok,msg):
        if not ok:issues.append(msg)
    ui=s['mission']['domain'] in ('web','game') or any(f.lower().endswith(('.html','.css','.jsx','.tsx','.vue','.svg')) for f in writes)
    roles={}
    for k,t in tasks.items():
        if t.get('approach'):need(isinstance(t['approach'],str) and 4<=len(t['approach'].strip())<=240,'Explain revised approach briefly')
        role=t.get('role','logic')
        roles[k]=role
        need(role in ('logic','visual','diagnosis','test','data'),'Unclear responsibility '+k)
        if any(f.lower().endswith(('.css','.html','.jsx','.tsx','.vue','.svg')) for f in t['writes']):need(role=='visual','UI files require a visual task')
        if role=='visual':ui=True
        if role=='visual':
            need(t.get('model') in ('auto','gpt-6.3-astra'),'Visual tasks require a capable model')
            need(t.get('separate') and not p.get('oneCall'),'Assign visual tasks separately')
        need(all(str(ac).strip() for ac in t['ac']),'Empty acceptance criteria')
        for other,u in tasks.items():
            if k==other:continue
            if set(t['reads']) & set(u['writes']):
                need(other in t['deps'],'Missing producer dependency '+other+' → '+k)
            if k<other and t['module']==u['module'] and set(t['refs'])==set(u['refs']) and role==u.get('role','logic'):
                need(p.get('splitReason','').strip(),'Explain split for same module and requirement')
    if ui:
        need(p.get('human') and not p.get('oneCall'),'UI work needs human acceptance and separate dispatch')
        spec=p.get('design',{})
        need(all(isinstance(spec.get(k),str) and spec[k].strip() for k in ('reference','hierarchy','details','states')),'Missing visual baseline, hierarchy, details or interaction states')
        if 'visual' not in roles.values():
            need(p.get('unchangedUI','').strip() and not any(f.lower().endswith(('.html','.css','.jsx','.tsx','.vue','.svg')) for f in writes),'Assign visual changes separately, Explain why logic edits leave UI unchanged')
    covered={x for t in tasks.values() for x in t['tests']}
    missing=set(report['downstream'])-covered-set(p.get('impactReview',{}))
    need(not missing,'Missing downstream review '+','.join(sorted(missing)[:8]))
    need(all(isinstance(v,str) and v.strip() for v in p.get('impactReview',{}).values()),'Missing downstream conclusion')
    if report['partial'] or report['skipped']:need(p.get('manualScope','').strip(),'Incomplete scan, Manual impact assessment required')
    notes=[]
    if len(tasks)>1 and all(t.get('complexity')=='deep' for t in tasks.values()):
        notes.append('All tasks rated difficult, Check individually. Preserve visual quality, Difficulty cannot replace observable criteria. ')
    return dict(issues=issues,ui=ui,roles=roles,impact=report,notes=notes)

def bind(c,s,p):
    audit=inspect(c,s,p)
    check(not audit['issues'],' / '.join(audit['issues']))
    return dict(p,critique=audit)

def attach(c,data,folder):
    with c.tx('Experience review') as s:
        r=s['rounds'][-1]
        check(r['state']=='Awaiting user evaluation' and r['plan'].get('critique',{}).get('ui'),'No pending UI')
        check(scan(Path(r['candidate']))==r['proof']['files'],'Candidate changed')
        check(data['candidate']==mission.digest(r['proof']['files']),'Wrong version referenced')
        for k in ('visual','controls'):
            check(data[k] in ('accepted','rejected','pending'),'Invalid conclusion')
        check(data['ref'].strip() and data['notes'].strip(),'Missing human source or difference summary')
        shots={}
        for width in (390,1440):
            name=str(width)+'.png'
            f=local(folder,name)
            check(f.stat().st_size<=12000000,'Screenshot too large')
            b=f.read_bytes()
            check(b.startswith(b'\x89PNG\r\n\x1a\n') and int.from_bytes(b[16:20],'big')==width and int.from_bytes(b[20:24],'big')>0,'Invalid screenshot format or dimensions')
            dest=c.home/'review'/sha(b)
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(b)
            shots[name]=sha(b)
        r['review']=dict(candidate=data['candidate'],screens=shots,**{k:data[k] for k in ('visual','controls','notes','ref')})
        if 'rejected' in (data['visual'],data['controls']):r['state']='Paused'
        s['_detail']=dict(review=r['review'])
        return r['state']

def verify(c,r):
    if not r['plan'].get('critique',{}).get('ui'):return
    v=r.get('review',{})
    check(v.get('candidate')==mission.digest(r['proof']['files']) and v.get('controls')==v.get('visual')=='accepted','Both human checks not yet passed')
    for h in v['screens'].values():check(sha((c.home/'review'/h).read_bytes())==h,'Screenshot changed')

