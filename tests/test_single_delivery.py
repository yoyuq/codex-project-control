"""True CLI pipeline with committed examples and the installed protected Python verifier."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CPC = Path(__file__).resolve().parents[1]/'cpc.py'
BRIEF = '修复订单导出漏掉最后一天的数据，补回归测试，改到当前项目'
SOURCE = '''def in_range(timestamp, start_day, end_day):
    """订单导出按自然日包含最后一天。
    >>> in_range("2025-02-01T00:00:00", "2025-02-01", "2025-02-28")
    True
    >>> in_range("2025-02-28T23:59:59.999", "2025-02-01", "2025-02-28")
    True
    >>> in_range("2025-03-01T00:00:00", "2025-02-01", "2025-02-28")
    False
    """
    day = timestamp[:10]
    return start_day <= day < end_day
'''


class SingleDelivery(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.root=Path(self.tmp)
        self.repo=self.root/'orders'
        self.state=self.root/'controller'
        self.repo.mkdir()
        (self.repo/'orders.py').write_bytes(SOURCE.encode())
        (self.repo/'notes.txt').write_bytes(b'base\n')
        (self.repo/'tests').mkdir()
        (self.repo/'tests/__init__.py').write_bytes(b'')
        self.git('init','-q','--template=')
        self.git('config','core.autocrlf','false')
        self.commit()
        (self.repo/'notes.txt').write_bytes(b'staged\n')
        self.git('add','notes.txt')
        (self.repo/'notes.txt').write_bytes(b'personal edits\n')
        (self.repo/'local.txt').write_bytes(b'untracked\n')
        self.index=(self.repo/'.git/index').read_bytes()

    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.repo),*args],env=dict(os.environ,
                GIT_CONFIG_COUNT='0',GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull))

    def commit(self):
        self.git('add','-A')
        self.git('-c','user.name=Fixture','-c','user.email=test@example.invalid','commit','-qm','contract')

    def cli(self,op,*args,rc=0):
        cmd=[sys.executable,'-B',str(CPC),op,'--state',str(self.state)]
        if op!='status':
            cmd.append('--accept-local-supervisor')
        proc=subprocess.run([*cmd,*map(str,args)],cwd=self.repo,capture_output=True,timeout=240)
        self.assertEqual(proc.returncode,rc,(proc.stdout.decode(),proc.stderr.decode(errors='replace')))
        return json.loads(proc.stdout)

    def test_autonomous_boundary_fix(self):
        pin=self.git('rev-parse','HEAD')
        result=self.cli('auto','--brief',BRIEF,'--apply')
        self.assertEqual(result['phase'],'completed')
        self.assertTrue(result['output']['applied'])
        self.assertEqual([x['passed'] for x in result['baseline_checks']],[True,False,True])
        self.assertEqual([x['id'] for x in result['coverage']],['case_1','case_2','case_3','regression'])
        self.assertIn('<= end_day',(self.repo/'orders.py').read_text(encoding='utf8'))
        self.assertIn('test_in_range_regression',(self.repo/'tests/test_orders.py').read_text())
        self.assertEqual(self.index,(self.repo/'.git/index').read_bytes())
        self.assertEqual(pin,self.git('rev-parse','HEAD'))
        self.assertEqual(self.git('show',':notes.txt'),b'staged\n')
        self.assertEqual((self.repo/'notes.txt').read_bytes(),b'personal edits\n')
        self.assertEqual((self.repo/'local.txt').read_bytes(),b'untracked\n')
        self.assertEqual(self.cli('status'),result)
        self.assertEqual(self.cli('resume'),result)
        self.assertEqual(self.cli('auto','--brief',BRIEF,'--apply'),result)

    def test_conflicting_expectations(self):
        (self.repo/'orders.py').write_bytes(SOURCE.replace('    """\n    day', '''    >>> in_range("2025-02-28T23:59:59.999", "2025-02-01", "2025-02-28")
    False
    """
    day''').encode())
        self.commit()
        result=self.cli('auto','--brief',BRIEF,'--apply',rc=1)
        self.assertEqual(result['phase'],'waiting_user')
        self.assertEqual(result['reason_code'],'ambiguous_requirements')
        self.assertFalse((self.state/'task').exists())
        self.assertFalse((self.repo/'tests/test_orders.py').exists())
        answer=result['question'].split(' expects ')[0].rsplit(' ',1)[-1]
        resumed=self.cli('resume','--answer',answer)
        self.assertEqual(resumed['request_id'],result['request_id'])
        self.assertEqual(resumed['phase'],'completed')


    def test_wrong_first_candidate_and_restart_after_last_write(self):
        # A deliberately wrong first boundary edit. The host has no path to the task state.
        adapter=self.root/'trusted_adapter.py'
        adapter.write_text("""import json,sys
msg=json.load(sys.stdin)
data=msg['payload']
out=dict(action_id=msg['action_id'])
if msg['action']=='plan':
    first=data['options'][0]
    out.update(path=first['path'], function=first['function'])
else:
    assert msg['action']=='implement'
    if data['epoch']==1:
        out['source']=data['original'].replace('start_day <= day','start_day < day')
    else:
        assert data['failed_checks']
        out['source']=data['original'].replace('day < end_day','day <= end_day')
print(json.dumps(out))
""")
        launcher=self.root/'interrupt.py'
        launcher.write_text("""import os,sys
sys.path.insert(0,sys.argv.pop(1))
from roadmap import single
real=single.workspace.replace_one
def fail_after_write(root,path,expected,new):
    real(root,path,expected,new)
    if path.endswith('test_orders.py'):
        os._exit(86)
single.workspace.replace_one=fail_after_write
sys.exit(single.main(sys.argv[1:]))
""")
        proc=subprocess.run([sys.executable,'-B',str(launcher),str(CPC.parent),'auto','--brief',BRIEF,
                             '--state',str(self.state),'--host',str(adapter),'--apply','--accept-local-supervisor'],
                             cwd=self.repo,capture_output=True,timeout=300)
        self.assertEqual(proc.returncode,86,(proc.stdout.decode(),proc.stderr.decode(errors='replace')))
        status=self.cli('status')
        self.assertEqual(status['phase'],'applying')
        self.assertIn('repairing',status['history'])
        self.assertEqual(status['attempts'],2)
        self.assertEqual(status['journal']['pending'],'tests/test_orders.py')
        paths=[self.repo/'orders.py',self.repo/'tests/test_orders.py']
        before=[p.stat().st_mtime_ns for p in paths]
        recovered=self.cli('resume')
        self.assertEqual(recovered['phase'],'completed')
        self.assertTrue(recovered['journal']['verified'])
        self.assertEqual(before,[p.stat().st_mtime_ns for p in paths])
        self.assertEqual(self.index,(self.repo/'.git/index').read_bytes())
        old=self.state/'receipt-1.json'
        cmd=[sys.executable,'-B',str(CPC),'task','submit','--state',str(self.state/'task'),
             '--observed-worker','configured-host','--receipt',str(old),'--accept-local-supervisor']
        self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)

    def test_overlap_preserves_user_work_and_exports_patch(self):
        file=self.repo/'orders.py'
        file.write_bytes(file.read_bytes()+b'\n# personal\n')
        dirty=file.read_bytes()
        result=self.cli('auto','--brief',BRIEF,'--apply',rc=1)
        self.assertEqual(result['phase'],'partial')
        self.assertEqual(result['reason_code'],'workspace_conflict')
        self.assertTrue(Path(result['patch']['path']).is_file())
        self.assertEqual(file.read_bytes(),dirty)
        self.assertFalse((self.repo/'tests/test_orders.py').exists())

    def test_read_only_does_not_open_project(self):
        result=self.cli('auto','--brief','只分析订单导出，先不改代码','--apply')
        self.assertEqual(result['phase'],'host_read_only')
        self.assertFalse(self.state.exists())
