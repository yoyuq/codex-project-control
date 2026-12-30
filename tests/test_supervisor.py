"""CLI integration against real Git roots, process adapters and native verification."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from roadmap import supervisor
from roadmap.contract import Blocked
from test_managed_project import CPC, HOST, REVIEW, EXAM, INTEGRATE


class Routing(unittest.TestCase):
    def test_contract_counts_behaviors_only(self):
        for brief in ('修复 alpha，补回归测试，禁止新增文件',
                      'fix alpha, alpha(4) == True, alpha(5) == False',
                      '修复 alpha，将 rules.md 中的“旧”改为“修复 beta，修复 gamma”'):
            self.assertEqual(supervisor.decide(brief, False)['route'], 'single')
        for brief in ('修复 alpha，修复 beta', 'fix alpha and fix beta',
                      'fix boundaries, alpha(4) == True, beta(4) == True'):
            self.assertEqual(supervisor.decide(brief, False)['route'], 'project')
        self.assertFalse(supervisor.decide('fix alpha, patch only', True)['apply'])

    def test_fail_closed(self):
        for brief, apply, reason in [('fix login', False, 'risk_review'),
                                     ('修复 alpha，改到当前项目', False, 'workspace_authorization'),
                                     ('fix alpha and fix beta', True, 'unsupported_delivery'),
                                     ('修复 alpha，禁止测试，补测试', False, 'scope_conflict'),
                                     ('fix alpha, publish it', False, 'unmapped_requirement')]:
            with self.assertRaises(Blocked) as exc:
                supervisor.decide(brief, apply)
            self.assertEqual(exc.exception.code, reason)


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.tmp / 'repo'
        self.state = self.tmp / 's'
        (self.repo / 'tests').mkdir(parents=True)
        (self.repo / 'tests/__init__.py').write_bytes(b'')
        for name in ['alpha', 'beta']:
            (self.repo / (name + '.py')).write_bytes(
                f'def {name}(x):\n    """Inclusive limit.\n    >>> {name}(4)\n    True\n    """\n    return x < 4\n'.encode())
        for cmd in ['init --template= -q', 'config core.autocrlf false', 'add .',
                    '-c user.name=Test -c user.email=test@example.org commit -qm base']:
            subprocess.check_call(['git', *cmd.split()], cwd=self.repo)

    def cli(self, *args, rc=0, entry=('run',)):
        cmd = [sys.executable, '-B', str(CPC), *entry, '--state', str(self.state), *map(str, args)]
        if '--status' not in args:
            cmd.append('--accept-local-supervisor')
        proc = subprocess.run(cmd, cwd=self.repo, capture_output=True, timeout=900)
        self.assertEqual(proc.returncode, rc, (proc.stdout.decode(), proc.stderr.decode(errors='replace')))
        return json.loads(proc.stdout)

    def team(self, override=None):
        host = override or HOST[:HOST.index("if a=='decompose'")] + """
if a=='decompose':
    result=dict(action_id=m['action_id'], parts=[
        dict(id=n,brief='fix '+n,deps=[],covers=['requirement_'+str(i)])
        for i,n in enumerate(('alpha','beta'),1)])
    Path(m['action_id']).write_text(json.dumps(result))
    r.update(status='running')
""" + HOST[HOST.index("elif a=='plan'"):]
        review = REVIEW.replace("assert [n.split('_')[-1] for n in p['parts'][-1]['deps']]==['A','B']",
                                "assert len(p['parts'])==2 and len(p['allocation']['owners'])==2")
        args = []
        for role, code in zip(supervisor.ROLES, (host, review, EXAM, INTEGRATE)):
            path = self.tmp / (role + '.py')
            path.write_text(code + '\nprint(json.dumps(r))\n')
            args.extend(['--' + role, path])
        self.state = self.tmp / 'team'
        self.cli(*args, entry=('project', 'init'))
        self.state = self.tmp / 's'
        return self.tmp / 'team'

    def test_project_observe_and_replay(self):
        team = self.team()
        args = ('--brief', 'fix alpha and fix beta', '--team', team)
        first = self.cli(*args, '--wait', 0, rc=1)
        self.assertEqual(first['phase'], 'running')
        self.assertEqual(self.cli('--status')['phase'], 'running')
        result = self.cli('--resume')
        self.assertEqual(result['decision']['route'], 'project')
        self.assertEqual(len(result['lanes']), 2)
        patch = Path(result['final']['patch'])
        subprocess.check_call(['git', 'apply', '--check', str(patch)], cwd=self.repo)
        self.assertEqual(self.cli(*args)['final'], result['final'])
        for op in ('decompose', 'observe', 'integrate'):
            self.assertEqual(len((self.tmp / (op + '.log')).read_text().splitlines()), 1)
        self.assertFalse(json.loads((team / 'managed.json').read_bytes())['lanes'])
        patch.write_bytes(b'changed')
        self.assertEqual(self.cli('--status')['phase'], 'delivery_drift')
        (self.state / 'engine/managed.json').rename(self.state / 'saved.json')
        self.assertEqual(self.cli('--resume', rc=1)['reason_code'], 'missing_engine')
        self.assertFalse((self.state / 'engine/managed.json').exists())

    def test_single_apply_and_binding(self):
        args = ('--brief', '修复 alpha，改到当前项目', '--apply', '--request-id', 'msg-1')
        result = self.cli(*args)
        self.assertTrue(result['output']['applied'])
        self.assertIn('x <= 4', (self.repo / 'alpha.py').read_text())
        self.assertEqual(self.cli('--resume')['receipt'], result['receipt'])
        self.cli('--brief', 'fix beta', '--request-id', 'msg-1', rc=2)
        (self.repo / 'alpha.py').write_bytes(b'changed')
        self.assertEqual(self.cli('--status')['phase'], 'delivery_drift')

    def test_no_partial_fallback(self):
        self.assertEqual(self.cli('--brief', '只分析，不改代码')['phase'], 'host_read_only')
        self.assertEqual(self.cli('--brief', 'fix alpha and fix beta', rc=2)['reason_code'], 'missing_team')
        self.assertFalse(self.state.exists())
        team = self.team()
        (self.tmp / 'host.py').write_bytes(b'raise SystemExit')
        self.cli('--brief', 'fix alpha and fix beta', '--team', team, rc=2)
        self.assertFalse((self.state / 'engine').exists())

    def test_auto_observe_and_live_status(self):
        from roadmap import task
        host = HOST[:HOST.index("if a=='decompose'")] + """
if a=='plan':
    r.update(status='running')
elif a=='observe':
    k=p['original_action_id']
    r.update(original_action_id=k,response=dict(action_id=k,question='Which boundary?'))
else:
    raise AssertionError(a)
"""
        team = self.team(host)
        result = self.cli('--brief', 'fix alpha', '--team', team, rc=1)
        self.assertEqual(result['phase'], 'waiting_user')
        self.assertEqual(result['question'], 'Which boundary?')
        with task.locked(self.state):
            self.assertEqual(self.cli('--status')['phase'], 'waiting_user')
        for op in ('plan', 'observe'):
            self.assertEqual(len((self.tmp / (op + '.log')).read_text().splitlines()), 1)
        (self.tmp / 'host.py').write_bytes(b'raise SystemExit')
        self.cli('--resume', rc=2)
        self.assertEqual(self.cli('--status')['phase'], 'waiting_user')
