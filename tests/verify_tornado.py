"""Explicit public-source live Codex campaign, simultaneous full regression and guard load."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from run_checkpoint import ROOT,snapshot

sys.path.insert(0,str(ROOT))
from roadmap import framework_runtime as runtime
from roadmap.task import need,rawsha

PROFILE={
    "base": "d2bd3a854e16c47d4a16b68ab92207ec2cd9b51b",
    "roots": [
        "tornado"
    ],
    "test_roots": [
        "tornado/test"
    ],
    "overlays": {
        "tornado/test/httputil_test.py": "241f499d3de6f1e49f48b9a6f434b242a01b1232",
        "tornado/test/web_test.py": "81ae6b0135ffa150a3df55a9905a83c497b9fb09"
    },
    "labels": [
        "tornado.test.httputil_test.HTTPHeadersTest",
        "tornado.test.web_test.URLSpecReverseTest",
        "tornado.test.httputil_test.TestUrlConcat"
    ],
    "expected": [
        "tornado.test.httputil_test.HTTPHeadersTest.test_delitem",
        "tornado.test.web_test.URLSpecReverseTest.test_reverse_percent_literals"
    ],
    "count": 29
}
BRIEFS=[
    '反向生成路由地址时，静态路径中已经编码的百分号和看起来像格式占位符的字面量都要原样保留，捕获组参数仍按原规则编码，并兼容没有捕获组的路由。同时修复多值 HTTP 头在从未读取合并值时按不同大小写移除会报错的问题，确保缓存与实际值保持一致，移除不存在的头仍应抛出 KeyError。只交付补丁。',
    '把 HTTP 多值头的移除语义修好，没取过合并值也能忽略大小写移除，已缓存的值不能残留，不存在的键保持 KeyError。反向拼接 URL 时还要保留路径中的百分号转义和字面格式符，无参数和带捕获参数都要正确，参数继续按原规则编码。只交付补丁。',
    '请一起处理两个问题。路由反向生成地址时，静态文本里的 %、%s 和 %20 必须原样保留，不影响捕获组参数的转义和无捕获组的路径。多值请求头在首次读取之前就按不同大小写移除也应成功，缓存要同步，缺失键仍抛 KeyError。只交付补丁。'
]


def peak(pairs):
    events=sorted((t,delta) for a,b in pairs for t,delta in ((a,1),(b,-1)))
    current=highest=0
    for _,delta in events:
        current+=delta
        highest=max(highest,current)
    return highest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--authorize-public-tornado',required=True,action='store_true')
    for name in ('repo','codex','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--minutes',default=60,type=int)
    parser.add_argument('--rounds',default=3,type=int)
    args=parser.parse_args()
    repo,out=args.repo.resolve(),args.out.resolve()
    need(sys.platform=='win32' and args.minutes>=60 and args.rounds>=3 and
         not out.is_relative_to(ROOT) and not out.is_relative_to(repo),'campaign settings')
    before=snapshot()
    out.mkdir(parents=True)
    profile=out/'profile.json'
    profile.write_text(json.dumps(PROFILE))
    files,_=runtime.project(repo,out,PROFILE)
    need(not runtime.git(repo,'status','--porcelain'),'clean detached checkout required')
    python=[sys.executable,'-B']
    env=dict(os.environ,PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')

    def request(i):
        state=out/('request-%d'%i)
        cmd=python+[ROOT/'cpc.py','run','--repo',repo,'--state',state,'--framework-profile',profile,
                    '--brief',BRIEFS[i%len(BRIEFS)],'--codex',args.codex,'--accept-local-supervisor','--jobs','2']
        def run(name):
            proc=subprocess.run(cmd,env=env,cwd=repo,capture_output=True)
            (out/f'{i}-{name}.log').write_bytes(proc.stdout+proc.stderr)
            if proc.returncode:
                print('blocked request',i,name,flush=True)
            need(proc.returncode==0,'blocked request %d %s'%(i,name))
            return json.loads(proc.stdout)
        result=run('initial')
        patch=(state/'delivery.patch').read_bytes()
        need(result['phase']=='completed' and result['parallel']==len(result['lanes'])==2 and
             rawsha(patch)==result['patch_sha256'] and not result['final']['problems'],'invalid delivery')
        runtime.git(repo,'apply','--check','-',data=patch)
        def stamps():
            return {p:p.stat().st_mtime_ns for p in state.rglob('*.json')}
        original=stamps()
        need(run('replay')==result and stamps()==original,'non-idempotent replay')
        ops=[json.loads((state/path).read_bytes()) for path in result['operations']]
        result['intervals']=[(o['started_ns'],o['finished_ns']) for o in ops]
        result['actions']=[o['action'] for o in ops]
        need({'locate','review_plan','revise','review'}<=set(result['actions']),'missing host role')
        print('verified',i,len(ops),flush=True)
        return result

    def stress(i):
        target=out/f'stress-{i}'
        with (out/f'stress-{i}.log').open('xb') as log:
            subprocess.run(python+[ROOT/'tests/stress_windows_guard.py',target,'--processes','2',
                           '--threads','2','--count','3'],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
        return json.loads((target/'summary.json').read_bytes())

    def regression():
        start=time.time_ns()
        with (out/'full.log').open('xb') as log:
            code=subprocess.call(python+[ROOT/'tests/run_checkpoint.py',out/'full','--jobs','2'],
                                 env=env,stdout=log,stderr=subprocess.STDOUT)
        return start,time.time_ns(),code

    start=time.monotonic()
    results=[]
    stress_runs=[]
    with ThreadPoolExecutor(5) as pool:
        full=pool.submit(regression)
        for wave in range(args.rounds):
            load=pool.submit(stress,wave)
            group=list(pool.map(request,range(3*wave,3*wave+3)))
            stress_runs.append(load.result())
            need(peak([v for r in group for v in r['intervals']])>=2,'no simultaneous Codex actions')
            results.extend(group)
            print('wave',wave,'complete',flush=True)
        versions=[files|{row['path']:runtime.git(repo,'show',r['tree']+':'+row['path'])
                         for row in r['lanes']} for r in results]

        def verify(i):
            folder=out/('soak-%d'%i)
            folder.mkdir()
            n=0
            with (folder/'runs.jsonl').open('x') as log:
                while not n or time.monotonic()-start<args.minutes*60 or not full.done():
                    j=(i+n)%len(versions)
                    try:
                        proof=runtime.check(folder,versions[j],PROFILE)
                        metrics=proof.pop('metrics')
                        need(proof=={k:v for k,v in results[j]['final'].items() if k!='metrics'},
                             'soak drift '+str(proof['problems']))
                    except Exception as exc:
                        failure=dict(client=i,version=j,completed=n,at_ns=time.time_ns(),
                                     reason=str(exc)[:1200],error=type(exc).__name__)
                        (folder/'failure.json').write_text(json.dumps(failure))
                        print(failure,flush=True)
                        raise
                    print(json.dumps(dict(version=j,metrics=metrics)),file=log,flush=True)
                    n+=1
            return n
        counts=list(pool.map(verify,range(4)))
        first,last,code=full.result()
    intervals=[v for r in results for v in r['intervals']]
    samples=[r[k]['metrics'] for r in results for k in ('baseline','final')]
    samples.extend(m for r in results for lane in r['lanes'] for m in lane['checks'])
    samples.extend(json.loads(line)['metrics'] for log in out.glob('soak-*/runs.jsonl')
                   for line in log.read_text().splitlines())
    windows=[(m['admitted_ns'],m['finished_ns']) for m in samples]
    report=dict(seconds=round(time.monotonic()-start,2),requests=len(results),replays=len(results),
                stress=stress_runs,operations=len(intervals),peak_host=peak(intervals),
                host_during_regression=sum(a<last and b>first for a,b in intervals),
                checks_during_regression=sum(a<last and b>first for a,b in windows),
                soak=counts,checks=len(samples),peak_guard=peak(windows),
                endpoint_reallocations=[item for m in samples for item in m.get('endpoint_reallocations',[])],
                maxima={k:max(m[k] for m in samples) for k in ('queue_ms','runtime_ms','probe_ms','startup_ms',
                                                             'business_ms','cpu_ms','oracle_ms','total_ms')},
                full_exit=code,unchanged=before==snapshot() and not runtime.git(repo,'status','--porcelain'))
    (out/'report.json').write_text(json.dumps(report,indent=2))
    print(report,flush=True)
    need(report['unchanged'] and code==0 and report['peak_guard']>=2 and
         report['host_during_regression'] and report['checks_during_regression'],'campaign failed')


if __name__=='__main__':
    main()
