import json
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from roadmap.autonomy_outbox import Outbox, RESULT
from roadmap.autonomy_tick import PLANNER_BLOCK_EXPLANATION_BYTES, planner_block_valid, tick
from roadmap.requirement_intake import encoded, sha


BLOCK = {
    'decision': 'blocked',
    'reason_code': 'missing_evidence',
    'explanation': '未找到可核验的业务入口。',
}


class PlannerBlockedTest(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.repo = Path(tmp) / 'project'
        self.repo.mkdir()
        self.git('init', '-q')
        (self.repo / 'app.py').write_text('VALUE = 1\n')
        self.git('add', 'app.py')
        self.git('-c','user.name=CPC','-c','user.email=cpc@localhost',
                 'commit','-qm','Initial source')
        self.revision = self.git('rev-parse', 'HEAD')
        self.base = {'repo': str(self.repo), 'source_tree': self.git('rev-parse', 'HEAD^{tree}')}
        self.out = Outbox(Path(tmp) / 'run', create=True)
        self.addCleanup(self.out.conn.close)
        with self.out.transaction():
            self.out.baseline(self.revision)
            self.out.conn.execute('CREATE TABLE pipeline (id INTEGER PRIMARY KEY, body BLOB NOT NULL)')
            self.job = self.out.issue(role='planner', kind='blind_requirement_plan',
                                      payload=self.base, logical='planner')
            self.out.conn.execute('INSERT INTO pipeline VALUES (1,?)', (encoded({
                'phase': 'planner', 'job': self.job['job_id'], 'base': self.base,
            }),))
        self.out.publish_pending()

    def git(self, *arguments):
        return subprocess.check_output(['git', '-C', str(self.repo), *arguments]).decode().strip()

    def respond(self, result, job=None):
        job = job or self.job
        raw = {k: job[k] for k in ('job_id','role','revision','epoch')}
        raw.update(schema=RESULT,result=result)
        self.out.path('planner', 'out', job['job_id']).write_bytes(encoded(raw))
        return raw

    def tick(self, out=None):
        out = out or self.out
        with out.transaction():
            result = tick(out)
        out.publish_pending()
        return result

    def count(self, event):
        return self.out.conn.execute('SELECT count(*) FROM audit WHERE event=?',(event,)).fetchone()[0]

    def test_block_is_sealed_once_in_same_epoch_and_never_dispatches(self):
        raw = self.respond(BLOCK)
        state = self.tick()
        self.assertEqual(state['phase'], 'blocked')
        self.assertEqual(state['job'], self.job['job_id'])
        self.assertEqual(state['planner_block'], {
            'reason_code': BLOCK['reason_code'],
            'explanation': BLOCK['explanation'],
            'receipt_id': sha(raw),
        })
        for key in ('plan', 'plan_id', 'candidate_commit', 'acceptance', 'planner_rejections'):
            self.assertNotIn(key, state)
        self.assertEqual(self.out.current()[1], self.job['epoch'])
        saved = self.out.conn.execute('SELECT status,result FROM jobs').fetchall()
        self.assertEqual(saved, [('accepted', encoded(raw))])

        # A restarted supervisor must retain the exact stop and never accept a replaced reply.
        self.respond(BLOCK | {'reason_code': 'approval_required'})
        out = Outbox(self.out.root)
        with closing(out.conn):
            self.assertEqual(self.tick(out), state)
            self.assertEqual(self.tick(out), state)
        self.assertEqual(self.count('planner_blocked'), 1)
        self.assertEqual(self.count('accepted'), 1)
        self.assertEqual(self.count('issued'), 1)
        self.assertEqual(self.count('advanced'), 0)
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_bad_mixed_and_oversize_keep_the_original_retry_budget(self):
        job = self.job
        invalid = (
            BLOCK | {'reason_code': 'self_approved'},
            BLOCK | {'paths': ['app.py'], 'tasks': []},
            BLOCK | {'explanation': '唐' * (PLANNER_BLOCK_EXPLANATION_BYTES // 3 + 1)},
        )
        for number, result in enumerate(invalid):
            with self.subTest(number=number):
                self.respond(result, job)
                state = self.tick()
                self.assertEqual(len(state['planner_rejections']), number + 1)
                self.assertNotIn('planner_block', state)
                if number < 2:
                    self.assertEqual(state['phase'], 'planner')
                    job = json.loads(self.out.path('planner', 'in', state['job']).read_bytes())
                else:
                    self.assertEqual(state['phase'], 'blocked')
                    self.assertEqual(state['reason'], 'planner correction budget exhausted')
        self.assertEqual(self.count('planner_rejected'), 3)
        self.assertEqual(self.count('planner_blocked'), 0)
        self.assertEqual(self.count('accepted'), 0)
        self.assertEqual(self.count('advanced'), 2)

    def test_validation_only_permits_short_visible_text_and_known_codes(self):
        planner_block_valid(BLOCK | {'explanation': 'x' * PLANNER_BLOCK_EXPLANATION_BYTES})
        for fields in (
            {'decision': 'accept'}, {'reason_code': []}, {'explanation': ''},
            {'explanation': '   '}, {'explanation': 'first\nsecond'},
            {'explanation': '\ud800'}, {'approval': True}, {'evidence': 'synthetic'},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                planner_block_valid(BLOCK | fields)

    def test_original_plan_still_issues_the_reviewer_job(self):
        plan = {'modules': [{'id':'app','paths':['app.py'],'responsibility':'Application'}],
                'links': [],
                'tasks': [{'id':'change','module':'app','paths':['app.py'],'description':'Change',
                           'depends_on':[]}], 'unknowns': []}
        self.respond(plan)
        state = self.tick()
        self.assertEqual(state['phase'], 'reviewer')
        self.assertEqual(state['plan_id'], sha(plan))
        self.assertTrue(self.out.path('reviewer', 'in', state['job']).is_file())
