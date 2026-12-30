"""Run every unittest module on one snapshot. Never reuse a previous run."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot():
    return {str(p.relative_to(ROOT).as_posix()):digest(p.read_bytes().replace(b'\r\n',b'\n'))
            for p in [ROOT/'cpc.py',ROOT/'pyproject.toml',
                      *(p for d in ('roadmap','tests','integrations') for p in (ROOT/d).rglob('*.py'))]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs',type=int,choices=range(1,5),default=3)
    args=parser.parse_args()
    folder=args.out.resolve()
    if folder.is_relative_to(ROOT):
        parser.error('use a new external directory for logs')
    folder.mkdir(parents=True,exist_ok=False)
    before=snapshot()
    dirs=[ROOT/'tests',ROOT/'integrations/portable/tests']
    names=[p.stem for d in dirs for p in sorted(d.glob('test_*.py'))]
    if len(names)!=len(set(names)):
        raise ValueError('duplicate test module')
    env=dict(os.environ, PYTHONPATH=os.pathsep.join(map(str,[ROOT,*dirs])),PYTHONDONTWRITEBYTECODE='1',
             PYTHONUTF8='1',GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_COUNT='0',GIT_CONFIG_GLOBAL=os.devnull)
    def run(name):
        log=folder/(name+'.log')
        start=time.monotonic()
        with log.open('xb') as stream:
            rc=subprocess.call([sys.executable,'-B','-m','unittest','-v',name],cwd=ROOT,
                               env=env,stdout=stream,stderr=subprocess.STDOUT)
        data=log.read_bytes()
        text=data.decode('utf8',errors='replace')
        count=re.findall(r'^Ran (\d+) tests? in ',text,re.M)
        skips=re.findall(r'^(test_\w+) .*? \.\.\. skipped ',text,re.M)
        ok=rc==0 and len(count)==1 and int(count[0])>0 and bool(re.search(r'^OK(?:\s|$)',text,re.M))
        print(name,'OK' if ok else 'FAIL',flush=True)
        return name,dict(ok=ok,total=int(count[0]) if count else 0,skip=skips,log_sha256=digest(data),
                         seconds=round(time.monotonic()-start,2))

    # Start long suites first. Limit competing native runtimes during protected tests.
    priority=['test_managed_project','test_autonomy_reexamination','test_autonomy_project_interrupt',
              'test_autonomy_host','test_obligations','test_single_delivery','test_m1_gate']
    jobs=sorted(names,key=lambda n: priority.index(n) if n in priority else len(priority))
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        results=dict(pool.map(run,[n for n in jobs if n!='test_adaptive_task']))
    results.update([run('test_adaptive_task')])
    errors=[k for k,v in results.items() if not v['ok']]
    summary=dict(platform=sys.platform,python=sys.version.split()[0],unchanged=before==snapshot(),
                 total=sum(v['total'] for v in results.values()),skipped=sum(len(v['skip']) for v in results.values()),
                 failed_modules=errors)
    print(summary)
    (folder/'checkpoint.json').write_text(json.dumps(dict(**summary,source=before,modules=results),indent=2),
                                         encoding='utf8')
    return int(bool(errors) or not summary['unchanged'])


if __name__=='__main__':
    sys.exit(main())
