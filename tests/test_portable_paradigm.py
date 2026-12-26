import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1]


class ParadigmTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        (self.repo / 'main.py').write_text('def value(): return 1\n', encoding='utf-8')
        self.git('init', '-q')
        self.git('config', '--local', 'core.autocrlf', 'false')
        self.git('add', 'main.py')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'baseline')
        self.state = self.root / 'state'
        self.cli('autonomy-project', 'init', '--repo', self.repo, '--state', self.state)
        self.cli('autonomy-project', 'add', '--state', self.state, '--id', 'manual', '--brief', '无法定位的需求')
        self.cli('autonomy-project', 'run', '--state', self.state, '--once')
        self.job, = (self.state / 'lanes/manual/exchange/planner/in').glob('*.json')
        self.result = self.root / 'outcome.json'
        self.result.write_text(json.dumps(dict(decision='blocked', reason_code='missing_evidence', explanation='缺少证据'), ensure_ascii=False), encoding='utf-8')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args])

    def cli(self, *args, rc=0):
        p = subprocess.run([sys.executable, '-B', str(SRC / 'cpc.py'), *map(str, args)],
                           cwd=self.root, capture_output=True,
                           env=dict(os.environ, PYTHONIOENCODING="cp936"))
        self.assertEqual(p.returncode, rc, p.stderr.decode('utf-8', 'replace'))
        self.assertFalse(p.stdout.startswith(b"\xef\xbb\xbf"))
        if rc:
            self.assertTrue(p.stderr)
            self.assertEqual(p.stdout, b"")
        return p.stdout

    def test_portable_receipt_consumed_by_existing_project_ledger(self):
        before = self.git('status', '--porcelain')
        job = json.loads(self.job.read_bytes())
        proposal = json.loads(self.result.read_bytes())
        bound = self.cli('paradigm', 'binding', '--job', self.job)
        parsed = json.loads(bound)
        self.assertNotIn('payload', parsed)
        self.assertEqual(parsed['job_id'], job['job_id'])
        wire = self.cli('paradigm', 'receipt', '--job', self.job, '--result', self.result)
        manual = {'schema': 'cpc.autonomy-result.v1', 'result': proposal,
                  **{k: job[k] for k in ('job_id', 'role', 'revision', 'epoch')}}
        self.assertEqual(json.loads(wire), manual)
        target = self.job.parent.parent / 'out' / self.job.name
        self.assertFalse(target.exists())
        staged = self.root / 'staged-job.json'
        staged.write_bytes(wire)
        staged.replace(target)
        view = json.loads(self.cli('autonomy-project', 'run', '--state', self.state, '--once'))
        item, = view['requirements']
        self.assertEqual(item['phase'], 'blocked')
        self.assertEqual(item['planner_block']['reason_code'], 'missing_evidence')
        self.assertEqual(item['planner_block']['explanation'], proposal['explanation'])
        self.assertEqual(self.git('status', '--porcelain'), before)

    def test_bad_kind_and_non_object_duplicate_or_oversize_are_rejected(self):
        for bad in (b'[]', b'{"x": 1,"x": 2}', b'{"x":NaN}', b'{"x":1e999}', b' ' * 524290):
            with self.subTest(bad=bad[:20]):
                self.result.write_bytes(bad)
                self.assertEqual(self.cli('paradigm', 'receipt', '--job', self.job, '--result', self.result, rc=2), b'')
        integration = self.root / 'integration.json'
        integration.write_bytes(b'{"schema":"cpc.project-integration-card.v1"}')
        self.assertEqual(self.cli('paradigm', 'binding', '--job', integration, rc=2), b'')
