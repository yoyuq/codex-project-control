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
        if t.get('approach'):need(isinstance(t['approach'],str) and 4<=len(t['approach'].strip())<=240,'修正方案需简要说明')
        role=t.get('role','logic')
        roles[k]=role
        need(role in ('logic','visual','diagnosis','test','data'),'职责不明 '+k)
        if any(f.lower().endswith(('.css','.html','.jsx','.tsx','.vue','.svg')) for f in t['writes']):need(role=='visual','界面文件需归属视觉任务')
        if role=='visual':ui=True
        if role=='visual':
            need(t.get('model') in ('auto','gpt-6.3-astra'),'视觉任务需要高能力模型')
            need(t.get('separate') and not p.get('oneCall'),'视觉任务需独立派单')
        need(all(str(ac).strip() for ac in t['ac']),'验收项为空')
        for other,u in tasks.items():
            if k==other:continue
            if set(t['reads']) & set(u['writes']):
                need(other in t['deps'],'缺少生产者依赖 '+other+' → '+k)
            if k<other and t['module']==u['module'] and set(t['refs'])==set(u['refs']) and role==u.get('role','logic'):
                need(p.get('splitReason','').strip(),'同模块同需求拆分需解释')
    if ui:
        need(p.get('human') and not p.get('oneCall'),'界面工程必须人工验收且不能合批')
        spec=p.get('design',{})
        need(all(isinstance(spec.get(k),str) and spec[k].strip() for k in ('reference','hierarchy','details','states')),'缺视觉基准、层次、细节或交互状态')
        if 'visual' not in roles.values():
            need(p.get('unchangedUI','').strip() and not any(f.lower().endswith(('.html','.css','.jsx','.tsx','.vue','.svg')) for f in writes),'视觉改动须单独派单，纯逻辑需说明界面不变依据')
    covered={x for t in tasks.values() for x in t['tests']}
    missing=set(report['downstream'])-covered-set(p.get('impactReview',{}))
    need(not missing,'漏审下游 '+','.join(sorted(missing)[:8]))
    need(all(isinstance(v,str) and v.strip() for v in p.get('impactReview',{}).values()),'缺下游复核结论')
    if report['partial'] or report['skipped']:need(p.get('manualScope','').strip(),'扫描有缺口，需补充人工影响分析')
    notes=[]
    if len(tasks)>1 and all(t.get('complexity')=='deep' for t in tasks.values()):
        notes.append('全部任务判为高难度，请分别核对。需要保留画面质量，不用高难度代替可观察的验收条件。')
    return dict(issues=issues,ui=ui,roles=roles,impact=report,notes=notes)

def bind(c,s,p):
    audit=inspect(c,s,p)
    check(not audit['issues'],' / '.join(audit['issues']))
    return dict(p,critique=audit)

def attach(c,data,folder):
    with c.tx('体验复核') as s:
        r=s['rounds'][-1]
        check(r['state']=='待体验' and r['plan'].get('critique',{}).get('ui'),'无待审界面')
        check(scan(Path(r['candidate']))==r['proof']['files'],'候选已变')
        check(data['candidate']==mission.digest(r['proof']['files']),'引用错误版本')
        for k in ('visual','controls'):
            check(data[k] in ('accepted','rejected','pending'),'结论无效')
        check(data['ref'].strip() and data['notes'].strip(),'缺人工来源或差异说明')
        shots={}
        for width in (390,1440):
            name=str(width)+'.png'
            f=local(folder,name)
            check(f.stat().st_size<=12000000,'截图过大')
            b=f.read_bytes()
            check(b.startswith(b'\x89PNG\r\n\x1a\n') and int.from_bytes(b[16:20],'big')==width and int.from_bytes(b[20:24],'big')>0,'截图格式或尺寸异常')
            dest=c.home/'review'/sha(b)
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(b)
            shots[name]=sha(b)
        r['review']=dict(candidate=data['candidate'],screens=shots,**{k:data[k] for k in ('visual','controls','notes','ref')})
        if 'rejected' in (data['visual'],data['controls']):r['state']='已暂停'
        s['_detail']=dict(review=r['review'])
        return r['state']

def verify(c,r):
    if not r['plan'].get('critique',{}).get('ui'):return
    v=r.get('review',{})
    check(v.get('candidate')==mission.digest(r['proof']['files']) and v.get('controls')==v.get('visual')=='accepted','尚无双项人工通过')
    for h in v['screens'].values():check(sha((c.home/'review'/h).read_bytes())==h,'截图已变')

