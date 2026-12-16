"""External suites are separate from unit tests. Bind all results to the reviewed build."""
from core import check,sha,stamp,local,Path,scan,dump
from mission import digest
import re,json

def validate(c,s,p):
    checks=p.get('integrationTests',{})
    check(isinstance(checks,dict),'Integration tests must be a mapping')
    if s['mission']['domain']=='game':
        check('frames' in checks and 'viewport' in checks,'Games require frame times and small-screen evidence')
    if s['mission']['domain']=='web':
        check('browser' in checks,'Sites require independent browser checks')
    units={x for t in p['tasks'].values() for x in t['tests']}
    writes={x for t in p['tasks'].values() for x in t['writes']}
    for name in units:
        path=local(c.root,name)
        if name.endswith(('.js','.mjs','.cjs')) and path.is_file():
            check(not re.search(r'\.listen\s*\(|\bfetch\s*\(',path.read_text('utf8')),'Move service or request tests into independent integration '+name)
    for name,rule in checks.items():
        check(name and p.get('human') and rule.get('criterion','').strip(),'Include integration evidence in human review')
        inputs=rule.get('files')
        check(isinstance(inputs,list) and inputs and set(inputs).isdisjoint(units|writes),'Test file missing or conflicts with assignment')
        hashes=stamp(c.root,inputs)
        check(all(hashes.values()),'Missing integration basis')
        check(set(rule.get('needs',[]))<=writes|s['head'].keys(),'Unbound integration dependency')
    return {k:stamp(c.root,v['files']) for k,v in checks.items()}

def preflight(rows,controllers,workers,limit):
    import learning,statistics
    learning.audit(rows)
    check(all(r.get('matched') is True and r['total']>0 for r in rows),'Unreconciled sample')
    check(all(type(x) is int and x>0 for x in (controllers,workers,limit)),'Invalid run count or limit')
    def cost(cat):
        v=[r['total'] for r in rows if r['category']==cat]
        check(v,'Missing role sample')
        return statistics.median(v)
    management=controllers*cost('Management')
    total=management+workers*cost('Engineering')
    return dict(projected=total,management=management,perController=limit//5/controllers,highRisk=total>limit or management*5>limit,method='Median of similar runs, Excludes extra reviews and rework, Warning only')

def validate_result(name,v):
    from strategy import metric,benchmark,layout
    if name=='benchmark':benchmark(v)
    check(v.get('passed') is True,'Failures present '+name)
    if name=='frames':
        rows=v['samples']
        check(len(rows)>=3 and all(metric(x['p95Frame']) and metric(x['p95Input']) and 0<x['p95Frame']<=50 and 0<x['p95Input']<=150 for x in rows),'Frame time or input failed')
    if name in ('browser','viewport'):
        check({x['width'] for x in v['samples']}=={390,1440} and all(layout(x) for x in v['samples']),'Overflow or missing viewport evidence')

def bind(c,r):
    for key,files in r['plan'].get('suiteBaseline',{}).items():
        check(stamp(c.root,files)==files,'Integration basis changed '+key)

def attach(c,path):
    path=Path(path).resolve()
    data=json.loads(path.read_text('utf-8-sig'))
    with c.tx('Independent integration report') as s:
        r=s['rounds'][-1]
        check(r['state']=='Awaiting user evaluation','Generate a candidate first')
        c.check_binding(s,r)
        check(scan(Path(r['candidate']))==r['proof']['files'],'Candidate changed')
        fingerprint=digest(r['proof']['files'])
        check(data['candidate']==fingerprint and data['plan']==r['hash'],'Candidate or round mismatch')
        checks=r['plan']['suiteBaseline']
        check(checks and set(data['results'])==set(checks),'Missing integration results')
        evidence={}
        for key,v in data['results'].items():
            f=local(path.parent,v['file'])
            check(f.is_file() and 0<f.stat().st_size<=4000000,'Invalid evidence file')
            raw=f.read_bytes()
            report=json.loads(raw.decode('utf-8-sig'))
            check(report['candidate']==fingerprint and report['plan']==r['hash'] and report['suite']==checks[key] and report['name']==key,'Report differs from signed tests')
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
        check(h and sha((c.home/'reports'/h).read_bytes())==h,'Missing valid integration proof '+k)

