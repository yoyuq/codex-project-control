"""Repeated four-way protected project comparison on a single pinned Git repository."""
import json
from pathlib import Path
import subprocess
import sys
import time

import test_managed_project as fixture


def compare(output):
    output.mkdir(exist_ok=False)
    test=fixture.Managed('test_join')
    rows=[]
    try:
        test.setUp()
        variants=[(1,False),(2,True),(1,True),(2,False)]
        for jobs,cache in variants+variants[::-1]:
            test.state=test.tmp/('run'+str(len(rows)))
            args=[]
            for role in ('host','reviewer','examiner','integrator'):
                args.extend(['--'+role,str(test.tmp/(role+'.py'))])
            test.cli('init',*args)
            start=time.monotonic()
            p=test.cli('run','--id','order','--brief','fix alpha beta gamma limits',
                       '--jobs',str(jobs),*(() if cache else ('--no-cache',)))
            seconds=round(time.monotonic()-start,2)
            final=p['final']
            patch=Path(final['patch'])
            subprocess.check_call(['git','apply','--check',str(patch)],cwd=test.repo)
            receipt=json.loads((patch.parent/'receipt.json').read_bytes())
            metrics,=test.state.joinpath('metrics').glob('*.json')
            stats=json.loads(metrics.read_bytes())
            result=dict(pin=p['pin'],patch=final['sha256'],tree=receipt['composition']['candidate_tree'],
                        checks=receipt['proof']['checks'])
            if rows:
                test.assertEqual(rows[0]['result'],result)
            test.assertEqual(stats['scan']['hits']>0,cache)
            test.assertTrue(stats['delivered'])
            row=dict(jobs=jobs,cache=cache,seconds=seconds,scan=stats['scan'],retries=stats['retries'],
                     calls=stats['calls'],result=result)
            print(len(rows)+1,jobs,cache,seconds,stats['scan'],flush=True)
            rows.append(row)
            (output/'measurements.json').write_text(json.dumps(rows,indent=2)+'\n')
    finally:
        test.doCleanups()


if __name__=='__main__':
    compare(Path(sys.argv[1]))
