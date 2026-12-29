"""CLI regressions with real Git objects and the public adaptive actor protocol."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

import test_adaptive_task as fixture


class CoordinatorStatus(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.Adaptive()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def preview(self, *paths, oracle=True, extra=()):
        fx = self.fx
        args = ['preflight', '--repo', fx.repo, '--brief', 'Improve numeric behavior']
        for path in paths:
            args.extend(['--write', path])
        if oracle:
            args.extend(['--oracle', fx.oracle, '--oracle-kind', 'python', '--check', 'value'])
        return fx.task(*args, *extra, state=False)

    def test_planner_question_survives_restart(self):
        fx = self.fx
        fx.start(oracle=False)
        question = '采用哪种舍入规则？'
        staged = fx.reply(dict(decision='blocked', reason_code='ambiguous_requirements',
                               explanation=question))
        self.assertEqual(staged['next_action'], 'verify_receipt')
        fx.task('run')
        status = fx.task('status')
        self.assertEqual(status['phase'], 'blocked')
        self.assertEqual(status['planner_block']['explanation'], question)
        self.assertEqual(status['reason_code'], 'ambiguous_requirements')
        self.assertEqual(status['owner'], 'user')
        self.assertEqual(status['next_action'], 'clarify_requirement')
        self.assertEqual(status['message'], question)

    def test_source_and_test_limit_detected_before_dispatch(self):
        fx = self.fx
        test = fx.repo / 'tests/test_alpha.py'
        test.parent.mkdir()
        test.write_text('def test_value(): pass\n')
        fx.git('add', 'tests/test_alpha.py')
        fx.git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
               'commit', '-qm', 'regression')
        result = self.preview('alpha.py', 'tests/test_alpha.py')
        self.assertEqual(result['mode'], 'complex')
        self.assertEqual(result['issues'][0]['code'], 'unsupported_production_scope')
        self.assertEqual(result['issues'][0]['path'], 'tests/test_alpha.py')
        self.assertFalse(fx.state.exists())

    def test_preview_matches_normal_start_without_state_or_index_write(self):
        fx = self.fx
        before = set(fx.root.iterdir())
        result = self.preview('alpha.py')
        self.assertEqual(result['mode'], 'small')
        self.assertFalse(result['runtime_probed'])
        self.assertEqual(set(fx.root.iterdir()), before)
        self.assertEqual((fx.repo / '.git/index').read_bytes(), fx.index)
        self.assertNotIn('value_b64', json.dumps(result))
        self.assertEqual(result['route'], fx.start()['route'])

    def test_missing_inputs_and_unsupported_operations(self):
        self.assertEqual(self.preview('alpha.py', oracle=False)['next_action'], 'prepare_acceptance')
        self.assertEqual(self.preview('new.py')['issues'][0]['code'], 'missing_tracked_file')
        self.assertEqual(self.preview('entry.js', extra=['--force-complex'])['issues'][0]['code'],
                         'unsupported_complex_language')
        self.assertEqual(self.preview('alpha.py', extra=['--require', 'missing'])['issues'][0]['code'],
                         'unsupported_capability')

    def test_approval_wait_is_not_a_retry(self):
        fx = self.fx
        fx.start()
        fx.reply(dict(decision='approval_wait', reason='Host pending'))
        state = fx.task('status')
        self.assertEqual(state['next_action'], 'wait_for_host_approval')
        self.assertFalse(state['approval_authorized'])

    def call(self, *args, rc=0):
        result = subprocess.run([sys.executable, '-B', str(fixture.CPC), *map(str, args)],
                                capture_output=True, timeout=90)
        self.assertEqual(result.returncode, rc, (result.stdout, result.stderr))
        return json.loads(result.stdout) if not rc else result.stderr.decode()

    def test_read_and_unclassified_intent_are_inert(self):
        fx = self.fx
        for options, action in (([], 'interpret_request'), (['--kind', 'read'], 'answer_request')):
            result = self.call('start', '--brief', '先只做设计', *options)
            self.assertEqual(result['next_action'], action)
            self.assertFalse(result['project_state_created'])
        self.call('start', '--brief', 'query', '--kind', 'read', '--write', 'alpha.py', rc=2)
        self.assertFalse(fx.state.exists())

    def test_coordinated_request_and_actual_verification(self):
        fx = self.fx
        common = ['--state', fx.state, '--accept-local-supervisor']
        args = ['start', '--kind', 'change', '--repo', fx.repo, '--brief', 'Fix numeric behavior',
                '--constraint', 'Preserve signature', '--deliverable', 'Return five', '--request-id',
                'REQ-1', '--write', 'alpha.py', *common]
        self.assertEqual(self.call(*args)['next_action'], 'prepare_acceptance')
        self.assertFalse(fx.state.exists())
        args += ['--oracle', fx.oracle, '--oracle-kind', 'python', '--check', 'value']
        initial = self.call(*args)
        self.assertEqual(initial['next_action'], 'implement')
        self.assertTrue(self.call(*args)['duplicate'])
        self.call(*args, '--deliverable', 'Different outcome', rc=2)
        card = fx.card()
        self.assertEqual(card['request_spec'], initial['request_spec'])
        first = dict(schema='cpc.task-result.v1',
                     **{k:card[k] for k in ('task_id','epoch','card_id','worker')},
                     **fx.candidate(**{'alpha.py':'def value():\n    return 4\n'}))
        fx.rcpt.write_text(json.dumps(first))
        repair = self.call('resume', *common, '--receipt', fx.rcpt, '--observed-worker', 'current-host')
        self.assertEqual(repair['epoch'], 2)
        self.assertEqual(repair['mode'], 'small')
        self.assertEqual(repair['evidence']['repair_count'], 1)
        self.call('resume', *common, '--receipt', fx.rcpt, '--observed-worker', 'current-host', rc=2)
        card = fx.card()
        self.assertEqual(card['previous'][0]['repair_checks'], ['value'])
        reply = dict(schema='cpc.task-result.v1',
                     **{k:card[k] for k in ('task_id','epoch','card_id','worker')},
                     **fx.candidate(**{'alpha.py':'def value():\n    return 5\n'}))
        fx.rcpt.write_text(json.dumps(reply))
        completed = self.call('resume', *common, '--receipt', fx.rcpt, '--observed-worker', 'current-host')
        self.assertEqual(completed['phase'], 'verified_candidate')
        self.assertEqual(completed['next_action'], 'inspect_delivery')
        self.assertTrue(completed['verification']['passed'])
        self.assertEqual(self.call('resume', *common), completed)
        self.assertEqual(fx.git('rev-parse','HEAD'), fx.pin)
        self.assertEqual(fx.git('status','--porcelain'), '')

    def test_full_receipt_consumed_once_by_resume(self):
        fx = self.fx
        common = ['--state', fx.state, '--accept-local-supervisor']
        self.call('start', '--kind', 'change', '--repo', fx.repo, '--brief', 'Analyze change',
                  '--force-complex', *common)
        fx.reply(dict(decision='blocked', reason_code='missing_evidence', explanation='Missing fixture'))
        self.call('resume', '--state', fx.state, rc=2)
        self.assertEqual(self.call('status', '--state', fx.state)['next_action'], 'verify_receipt')
        result = self.call('resume', *common)
        self.assertEqual(result['next_action'], 'collect_evidence')
        self.assertEqual(self.call('resume', *common), result)

    def pair(self, existing=False):
        fx = self.fx
        folder = fx.repo / 'tests'
        folder.mkdir()
        (folder / '__init__.py').write_bytes(b'')
        if existing:
            (folder / 'test_alpha.py').write_bytes(b'import alpha\n')
        fx.git('add', 'tests')
        fx.git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.invalid',
               'commit', '-qm', 'test directory')
        return ['start', '--kind', 'change', '--brief', 'Fix numeric result and add regression',
                '--repo', fx.repo, '--state', fx.state, '--write', 'alpha.py',
                '--regression-test', 'tests/test_alpha.py', '--oracle', fx.oracle,
                '--oracle-kind', 'python', '--check', 'value', '--accept-local-supervisor']

    def test_new_test_candidate_and_independent_review(self):
        fx = self.fx
        args = self.pair()
        fx.oracle.write_text("import alpha, json, runpy\n"
                             "runpy.run_path('tests/test_alpha.py')['test_value']()\n"
                             "print(json.dumps({'checks':[{'id':'value','passed':alpha.value()==5}]}))\n")
        start = self.call(*args)
        self.assertEqual(start['mode'], 'standard', start)
        self.assertEqual(fx.card()['context'][1]['operation'], 'create')
        source = {'alpha.py': 'def value():\n    return 5\n'}
        fx.reply(fx.candidate(**source), rc=2)
        test = 'import alpha\n\ndef test_value():\n    assert alpha.value() == 5\n'
        submitted = fx.reply(fx.candidate(**source, **{'tests/test_alpha.py': test}))
        self.assertEqual(submitted['phase'], 'awaiting_review')
        self.assertEqual(fx.git('show', submitted['candidate']['commit'] + ':tests/test_alpha.py'), test.strip())
        self.assertFalse((fx.repo/'tests/test_alpha.py').exists())
        export = ['deliver', '--state', fx.state, '--accept-local-supervisor']
        self.call(*export, rc=2)
        fx.confirm(submitted)
        result = self.call('resume', '--state', fx.state, '--accept-local-supervisor')
        self.assertEqual(result['phase'], 'verified_candidate')
        before = (fx.repo/'.git/index').read_bytes()
        patch = self.call(*export)
        self.assertEqual(patch['tree'], submitted['candidate']['tree'])
        self.assertEqual(self.call(*export), patch)
        self.assertEqual((fx.repo/'.git/index').read_bytes(), before)
        self.assertFalse(patch['applied'])
        artifact = Path(patch['path'])
        self.assertIn(b'new file mode', artifact.read_bytes())
        artifact.write_bytes(b'other')
        self.call(*export, rc=2)
        self.assertEqual(artifact.read_bytes(), b'other')

    def test_existing_test_preserved_and_no_unrelated_pair(self):
        fx = self.fx
        args = self.pair(existing=True)
        self.assertTrue(self.call(*args, '--force-complex')['issues'])
        wrong = ['tests/test_beta.py' if s == 'tests/test_alpha.py' else s for s in args]
        self.assertTrue(self.call(*wrong)['issues'])
        self.assertEqual(self.call(*args)['mode'], 'standard')
        change = {'alpha.py': 'def value():\n    return 5\n',
                  'tests/test_alpha.py': 'def test_value():\n    assert True\n'}
        fx.reply(fx.candidate(**change), rc=2)
        change['tests/test_alpha.py'] = 'import alpha\n\ndef test_value():\n    assert alpha.value()==5\n'
        self.assertEqual(fx.reply(fx.candidate(**change))['phase'], 'awaiting_review')
