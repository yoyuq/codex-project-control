"""Real AppContainer stress runs. Use an empty external output directory on Windows."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def worker(args):
    from roadmap.task_capabilities import oracle_runner
    barrier=threading.Barrier(args.threads,timeout=60)
    def verify(index):
        # Reuse the same module name with different bytes in every request.
        value=1+index+args.worker*args.count
        expected='case_'+str(value)
        code=('import json,gamma\nprint(json.dumps(dict(checks=[dict(id=%r,passed=gamma.value()==%d)])))\n'
              %(expected,value)).encode()
        with tempfile.TemporaryDirectory(dir=args.out) as tmp:
            state=Path(tmp)/'state'/'requests'/'A.2'
            state.mkdir(parents=True)
            if index<args.threads:
                barrier.wait()
            begin=time.monotonic()
            proof=oracle_runner('oracle.python',ROOT,state,
                                {'gamma.py':('def value(): return %d\n'%value).encode()},code,[expected])
            ok=(proof.get('passed') is True and proof.get('guard')=='windows_appcontainer_job_readonly_probe'
                and proof.get('exit')==0 and proof.get('checks')==[dict(id=expected,passed=True)]
                and not list(state.iterdir()))
            return dict(case=value,pid=os.getpid(),passed=ok,seconds=round(time.monotonic()-begin,3),
                        reason=proof['reason'],diagnostic=proof.get('diagnostic'))
    print('ready',flush=True)
    if sys.stdin.readline().strip()!='start':
        raise RuntimeError('missing start signal')
    with concurrent.futures.ThreadPoolExecutor(args.threads) as pool:
        futures=[pool.submit(verify,i) for i in range(args.count)]
        with (args.out/f'worker-{args.worker}.jsonl').open('x') as log:
            for f in concurrent.futures.as_completed(futures):
                print(json.dumps(f.result()),file=log,flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('out',type=Path)
    p.add_argument('--processes',type=int,choices=range(1,5),default=2)
    p.add_argument('--threads',type=int,choices=range(1,5),default=4)
    p.add_argument('--count',type=int,default=12,help='total requests per process')
    p.add_argument('--worker',type=int,help=argparse.SUPPRESS)
    args=p.parse_args()
    args.out=args.out.resolve()
    if sys.platform!='win32' or args.count<args.threads or args.out.is_relative_to(ROOT):
        p.error('Windows, external directory and at least one request per thread required')
    if args.worker is not None:
        worker(args)
        return 0
    args.out.mkdir(parents=True,exist_ok=False)
    def fingerprint():
        return {p.name:hashlib.sha256(p.read_bytes().replace(b'\r\n',b'\n')).hexdigest()
                for p in [ROOT/'roadmap/windows_guard.py',ROOT/'roadmap/task_capabilities.py',Path(__file__)]}
    before=fingerprint()
    children=[]
    try:
        for i in range(args.processes):
            children.append(subprocess.Popen([sys.executable,'-B',__file__,str(args.out),
                          '--threads',str(args.threads),'--count',str(args.count),'--worker',str(i)],
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True))
        if any(child.stdout.readline().strip()!='ready' for child in children):
            raise RuntimeError('worker startup failed')
        start=time.monotonic()
        for child in children:
            child.stdin.write('start\n')
            child.stdin.close()
        if any(child.wait()!=0 for child in children):
            raise RuntimeError('worker failed')
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
                child.wait()
    rows=[json.loads(line) for f in args.out.glob('worker-*.jsonl') for line in f.read_text().splitlines()]
    count=args.count*args.processes
    valid=(sorted(r['case'] for r in rows)==list(range(1,count+1)) and before==fingerprint()
           and len({r['pid'] for r in rows})==args.processes and all(r['passed'] for r in rows))
    summary=dict(requests=count,passed=sum(r['passed'] for r in rows),valid=valid,
                 processes=args.processes,threads=args.threads,seconds=round(time.monotonic()-start,3),
                 slowest=max(r['seconds'] for r in rows),source=before)
    (args.out/'summary.json').write_text(json.dumps(summary,indent=2))
    print(summary)
    return int(not valid)


if __name__=='__main__':
    sys.exit(main())
