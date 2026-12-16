"""External suites are separate from unit tests. Bind all results to the reviewed build."""
from core import check,sha,stamp,local,Path,scan,dump
from mission import digest
import re,json

def validate(c,s,p):
    checks=p.get('integrationTests',{})
    check(isinstance(checks,dict),'集成测试须为映射')
    if s['mission']['domain']=='game':
        check('frames' in checks and 'viewport' in checks,'游戏需要帧时间与小屏布局证据')
    if s['mission']['domain']=='web':
        check('browser' in checks,'网站需独立浏览器验收')
    units={x for t in p['tasks'].values() for x in t['tests']}
    writes={x for t in p['tasks'].values() for x in t['writes']}
    for name in units:
        path=local(c.root,name)
        if name.endswith(('.js','.mjs','.cjs')) and path.is_file():
            check(not re.search(r'\.listen\s*\(|\bfetch\s*\(',path.read_text('utf8')),'涉及服务或请求的测试应移入独立集成阶段 '+name)
    for name,rule in checks.items():
        check(name and p.get('human') and rule.get('criterion','').strip(),'集成证据须列入人工审批')
        inputs=rule.get('files')
        check(isinstance(inputs,list) and inputs and set(inputs).isdisjoint(units|writes),'集成测试缺文件或与派单冲突')
        hashes=stamp(c.root,inputs)
        check(all(hashes.values()),'集成依据不存在')
        check(set(rule.get('needs',[]))<=writes|s['head'].keys(),'集成依赖未绑定')
    return {k:stamp(c.root,v['files']) for k,v in checks.items()}

def preflight(rows,controllers,workers,limit):
    import learning,statistics
    learning.audit(rows)
    check(all(r.get('matched') is True and r['total']>0 for r in rows),'未对账样本')
    check(all(type(x) is int and x>0 for x in (controllers,workers,limit)),'计划次数和上限无效')
    def cost(cat):
        v=[r['total'] for r in rows if r['category']==cat]
        check(v,'缺角色样本')
        return statistics.median(v)
    management=controllers*cost('管理')
    total=management+workers*cost('工程')
    return dict(projected=total,management=management,perController=limit//5/controllers,highRisk=total>limit or management*5>limit,method='按历史同类中位数，不含额外复核或返工，仅预警')

def validate_result(name,v):
    from strategy import metric,benchmark,layout
    if name=='benchmark':benchmark(v)
    check(v.get('passed') is True,'存在失败 '+name)
    if name=='frames':
        rows=v['samples']
        check(len(rows)>=3 and all(metric(x['p95Frame']) and metric(x['p95Input']) and 0<x['p95Frame']<=50 and 0<x['p95Input']<=150 for x in rows),'帧时间或输入不达标')
    if name in ('browser','viewport'):
        check({x['width'] for x in v['samples']}=={390,1440} and all(layout(x) for x in v['samples']),'界面溢出或屏宽证据不全')

def bind(c,r):
    for key,files in r['plan'].get('suiteBaseline',{}).items():
        check(stamp(c.root,files)==files,'集成依据变更 '+key)

def attach(c,path):
    path=Path(path).resolve()
    data=json.loads(path.read_text('utf-8-sig'))
    with c.tx('独立集成报告') as s:
        r=s['rounds'][-1]
        check(r['state']=='待体验','须先生成候选')
        c.check_binding(s,r)
        check(scan(Path(r['candidate']))==r['proof']['files'],'候选已变')
        fingerprint=digest(r['proof']['files'])
        check(data['candidate']==fingerprint and data['plan']==r['hash'],'候选或轮次不符')
        checks=r['plan']['suiteBaseline']
        check(checks and set(data['results'])==set(checks),'缺集成测试结果')
        evidence={}
        for key,v in data['results'].items():
            f=local(path.parent,v['file'])
            check(f.is_file() and 0<f.stat().st_size<=4000000,'证据文件无效')
            raw=f.read_bytes()
            report=json.loads(raw.decode('utf-8-sig'))
            check(report['candidate']==fingerprint and report['plan']==r['hash'] and report['suite']==checks[key] and report['name']==key,'报告与签署测试不匹配')
            validate_result(key,report)
            h=sha(raw)
            dest=c.home/'reports'/h
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(raw)
            evidence[key]=h
        r['reports']=evidence
        s['_detail']=dict(reports=evidence)
        return evidence

def require(c,r):
    bind(c,r)
    for k in r['plan'].get('suiteBaseline',{}):
        h=r.get('reports',{}).get(k)
        check(h and sha((c.home/'reports'/h).read_bytes())==h,'缺有效集成证据 '+k)

