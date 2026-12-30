"""End to end with process hosts and the actual protected verifier."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

CPC=Path(__file__).resolve().parents[1]/'cpc.py'
COMMON='''
import ast,sys,json
from pathlib import Path
m=json.load(sys.stdin.buffer)
a=m['action']
p=m['payload']
r=dict(action_id=m['action_id'])
with Path(a+'.log').open('a') as log:
    print(m['action_id'],file=log)
'''
HOST=COMMON+'''
if a=='decompose':
    r.update(parts=[dict(id=n,brief='fix '+f,deps=['A','B'] if n=='C' else [])
                    for n,f in zip('ABC',['alpha','beta','gamma'])])
elif a=='plan':
    o=next(x for x in p['options'] if x['function'] in p['brief'])
    r.update(path=o['path'],function=o['function'])
elif a=='implement':
    if p['providers']:
        assert set(p['providers'])=={'alpha.py','beta.py'}
        assert all('x <= 4' in v for v in p['providers'].values())
    r.update(source=p['original'].replace('x < 4','x <= 4'))
    if 'wait' in p['brief']:
        Path(m['action_id']).write_text(json.dumps(r))
        r=dict(action_id=m['action_id'],status='approval_wait')
elif a=='observe':
    k=p['original_action_id']
    r.update(original_action_id=k,response=json.loads(Path(k).read_text()))
else:
    raise ValueError(a)
'''
REVIEW=COMMON+'''
if a=='review_graph':
    assert [n.split('_')[-1] for n in p['parts'][-1]['deps']]==['A','B']
elif a=='review_plan':
    assert p['paths']==[p['plan']['path'],p['plan']['test']] and p['plan']['cases']
elif a=='review':
    assert p['source'].replace('x <= 4','x < 4')==p['original']
    assert p['plan']['test_name'] in p['regression']
else:
    raise ValueError(a)
r.update(decision='accept',reason='Scope, examples or boundary edit checked.')
'''
EXAM=COMMON+'''
assert a=='examine'
assert any(isinstance(n,ast.LtE) for n in ast.walk(ast.parse(p['source'])))
r.update(decision='accept',reason='Probe above the inclusive limit',cases=[dict(args=[5],expected=False)])
'''
INTEGRATE=COMMON+'''
assert a=='integrate'
assert len({plan['test'] for plan in p['plans'].values()})==len(p['plans'])
r.update(decision='accept',reason='Distinct regression files, probe both sides',
         cases={n:[dict(args=[-1],expected=True),dict(args=[6],expected=False)] for n in p['plans']})
'''


class Managed(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo=self.tmp/'repo'
        self.state=self.tmp/'state'
        (self.repo/'tests').mkdir(parents=True)
        (self.repo/'tests/__init__.py').write_bytes(b'')
        for name in ['alpha','beta','gamma']:
            (self.repo/(name+'.py')).write_bytes(f'def {name}(x):\n    """Inclusive limit.\n    >>> {name}(4)\n    True\n    """\n    return x < 4\n'.encode())
        for cmd in ['init --template= -q','config core.autocrlf false','add .',
                    '-c user.name=Test -c user.email=test@example.org commit -qm base']:
            subprocess.check_call(['git',*cmd.split()],cwd=self.repo)
        args=[]
        for role,code in zip(('host','reviewer','examiner','integrator'),(HOST,REVIEW,EXAM,INTEGRATE)):
            f=self.tmp/(role+'.py')
            f.write_text(code+'\nprint(json.dumps(r))\n')
            args+=['--'+role,str(f)]
        self.cli('init',*args)

    def cli(self,op,*args,rc=0):
        cmd=[sys.executable,'-B',str(CPC),'project',op,'--state',str(self.state),*args]
        if op!='status':
            cmd.append('--accept-local-supervisor')
        proc=subprocess.run(cmd,cwd=self.repo,capture_output=True,timeout=900)
        self.assertEqual(proc.returncode,rc,(proc.stdout.decode(),proc.stderr.decode(errors='replace')))
        return json.loads(proc.stdout)

    def test_reader_replanned_after_writer(self):
        source=self.repo/'alpha.py'
        source.write_bytes(b'from beta import beta\n'+source.read_bytes())
        subprocess.check_call(['git','-c','user.name=Test','-c','user.email=test@example.org',
                               'commit','-qam','reader'],cwd=self.repo)
        self.state=self.tmp/'dependent'
        self.cli('init','--examiner',str(self.tmp/'examiner.py'),'--integrator',str(self.tmp/'integrator.py'))
        for n,fn in [('A','alpha'),('B','beta')]:
            self.cli('add','--id',n,'--brief','fix '+fn)
        result=self.cli('run','--jobs','2')
        a,b=result['lanes'].values()
        self.assertEqual(a['inputs'],{'B':b['job']})
        self.assertEqual([a['generation'],b['generation']],[2,1])
        plan=json.loads((self.state/'requests/A.2/flow.json').read_bytes())
        self.assertIn('x <= 4',plan['providers']['beta.py'])
        self.assertEqual(self.cli('status'),result)

    def test_shared_source(self):
        alpha=self.repo/'alpha.py'
        beta=self.repo/'beta.py'
        alpha.write_bytes(alpha.read_bytes()+b'\n'+beta.read_bytes())
        beta.unlink()
        subprocess.check_call(['git','-c','user.name=Test','-c','user.email=test@example.org',
                               'commit','-qam','shared module'],cwd=self.repo)
        self.state=self.tmp/'shared'
        actor=self.tmp/'shared_exam.py'
        actor.write_text(INTEGRATE.replace("==len(p['plans'])","==1")+'\nprint(json.dumps(r))\n')
        self.cli('init','--examiner',str(self.tmp/'examiner.py'),'--integrator',str(actor))
        for n,fn in [('A','alpha'),('B','beta')]:
            self.cli('add','--id',n,'--brief','fix '+fn)
        result=self.cli('run','--jobs','2')
        a,b=result['lanes'].values()
        self.assertEqual(b['inputs'],{'A':a['job']})
        self.assertEqual(b['generation'],2)
        self.assertEqual(self.cli('run'),result)
        stats=[json.loads(f.read_bytes()) for f in (self.state/'metrics').glob('*.json')]
        self.assertEqual(len(stats),2)
        self.assertEqual(sum(row['replans'] for row in stats),1)
        self.assertEqual(sum(row['calls'].get('integrate',0) for row in stats),1)
        self.assertTrue(any(not row['scan'] and not row['calls'] for row in stats))
        patch=Path(result['final']['patch'])
        subprocess.check_call(['git','apply','--check',str(patch)],cwd=self.repo)
        for fn in ['alpha','beta']:
            self.assertIn('test_'+fn+'_regression',patch.read_text())

    def test_delivery(self):
        self.cli('add','--id','A','--brief','fix alpha wait','--mode','full')
        self.cli('add','--id','B','--brief','fix beta')
        p=self.cli('run',rc=1)
        self.assertEqual([x['phase'] for x in p['lanes'].values()],['approval_wait','accepted'],p)
        self.assertEqual(p,self.cli('status'))
        b=p['lanes']['B']
        original=(self.tmp/'implement.log').read_bytes()
        out=self.cli('run')
        self.assertEqual(original,(self.tmp/'implement.log').read_bytes())
        self.assertEqual(out['lanes']['B'],b)
        self.assertEqual(self.cli('run'),out)
        self.assertFalse(out['final']['applied'])
        patch=Path(out['final']['patch'])
        subprocess.check_call(['git','apply','--check',str(patch)],cwd=self.repo)
        self.cli('change','--id','A','--generation','0','--brief','fix gamma',rc=2)
        revised=self.cli('change','--id','A','--generation','1','--brief','fix gamma')
        self.assertIsNone(revised['final'])
        self.assertEqual(revised['lanes']['B'],b)
        self.assertNotEqual(revised['lanes']['A']['job'],p['lanes']['A']['job'])
        done=self.cli('run')
        self.assertEqual(done['lanes']['B'],b)
        self.assertNotIn(b'alpha.py',Path(done['final']['patch']).read_bytes())
        self.cli('add','--id','C','--brief','fix beta too')
        self.assertEqual(self.cli('run',rc=1)['lanes']['C']['phase'],'conflict')
        record=self.state/'requests/B.1/accepted.json'
        record.write_bytes(b'{}')
        self.cli('run',rc=2)


    def test_join(self):
        started=time.monotonic()
        p=self.cli('run','--id','order','--brief','fix alpha beta gamma limits','--jobs','2')
        parallel=time.monotonic()-started
        a,b,c=p['lanes'].values()
        self.assertEqual(c['inputs'],{'order_A':a['job'],'order_B':b['job']})
        self.assertGreater(b['knowledge']['hits'],0)
        self.assertGreater(c['context_bytes'],0)
        self.assertNotIn(c['input_tree'],[a['tree'],b['tree']])
        patch=Path(p['final']['patch'])
        subprocess.check_call(['git','apply','--check',str(patch)],cwd=self.repo)
        q=self.cli('change','--id','order_A','--generation','1','--brief','repair alpha carefully')
        self.assertEqual(q['lanes']['order_B'],b)
        self.assertEqual([l['generation'] for l in q['lanes'].values()],[2,1,2])
        done=self.cli('run','--no-cache')
        self.assertEqual(done['final']['candidate_tree'],p['final']['candidate_tree'])
        self.assertEqual(Path(done['final']['patch']).read_bytes(),patch.read_bytes())
        self.assertEqual(done['lanes']['order_A']['knowledge']['hits'],0)
        self.state=self.tmp/'serial'
        actors=[x for role in ('host','reviewer','examiner','integrator') for x in ('--'+role,str(self.tmp/(role+'.py')))]
        self.cli('init',*actors)
        started=time.monotonic()
        serial=self.cli('run','--brief','fix alpha beta gamma limits','--no-cache')
        elapsed=time.monotonic()-started
        self.assertEqual(Path(serial['final']['patch']).read_bytes(),patch.read_bytes())
        self.assertEqual(serial['final']['candidate_tree'],p['final']['candidate_tree'])
        print('parallel_cached_s',round(parallel,2),'serial_cold_s',round(elapsed,2),
              'provider_bytes',c['context_bytes'],'retries',sum(l['retries'] for l in (a,b,c)))
        Path(serial['final']['patch']).write_bytes(b'drift')
        self.cli('run',rc=2)
        drift=self.cli('status')
        self.assertIsNone(drift['final'])
        self.assertEqual(drift['phase'],'delivery_drift')

    def test_controls(self):
        self.cli('add','--id','A','--brief','fix alpha')
        self.cli('add','--id','B','--brief','fix beta','--depends-on','A')
        opts=['--id','A','--generation','1']
        self.cli('change',*opts,'--brief','fix gamma','--depends-on','B',rc=2)
        self.cli('pause',*opts)
        self.assertEqual(self.cli('run',rc=1)['lanes']['B']['phase'],'queued')
        self.cli('resume',*opts)
        self.cli('cancel',*opts)
        p=self.cli('change',*opts,'--brief','fix gamma')
        self.assertEqual([l['generation'] for l in p['lanes'].values()],[2,2])
        self.cli('add','--id','a','--brief','fix beta',rc=2)
        self.cli('add','--id','D','--brief','不要修改 gamma',rc=2)
        subprocess.check_call(['git','-c','user.name=Test','-c','user.email=test@example.org',
                               'commit','--allow-empty','-qm','new'],cwd=self.repo)
        self.cli('run',rc=2)
        refreshed=self.cli('refresh')
        self.assertNotEqual(p['pin'],refreshed['pin'])
        self.assertEqual([l['generation'] for l in refreshed['lanes'].values()],[3,3])


class Journal(unittest.TestCase):
    def test_recovery_stale_and_cancel(self):
        from roadmap import host_adapter as adapter
        from roadmap.contract import Blocked
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        script=tmp/'actor.py'
        script.write_text(COMMON+'''
if a=='observe':
    r.update(original_action_id=p['original_action_id'],response=dict(action_id='old'))
elif a=='cancel':
    r.update(original_action_id=p['original_action_id'],cancelled=True)
else:
    r.update(status='running')
print(json.dumps(r))
''')
        actor=adapter.identity(script,tmp/'repo',tmp/'state')
        with adapter.channel(tmp/'state','job'):
            with self.assertRaises(Blocked):
                adapter.invoke(actor,'implement',{})
            with self.assertRaisesRegex(ValueError,'stale host receipt'):
                adapter.invoke(actor,'implement',{})
            adapter.cancel_pending(tmp/'state','job',[actor])
            self.assertEqual(list(adapter.pending(tmp/'state','job')),[])
        self.assertEqual(len((tmp/'implement.log').read_text().splitlines()),1)
