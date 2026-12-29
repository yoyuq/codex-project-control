"""Fast safety and routing checks, independent of a real model host."""
import unittest
from pathlib import Path

from roadmap.acceptance import repair
from roadmap.coordinator import describe
from roadmap.change_set import check_pair


class CoordinatorRules(unittest.TestCase):
    def test_non_business_failures_never_reissue(self):
        for reason, exitcode in (('oracle_failed', 1), ('oracle_timeout', None),
                                 ('guard_unavailable', None), ('oracle_output_limit', 0)):
            with self.subTest(reason=reason):
                state = dict(request={'spec': {}}, phase='needs_upgrade', route={'mode':'small'},
                             verification=dict(reason=reason, exit=exitcode, passed=False))
                self.assertFalse(repair(Path('.'), state))
                self.assertNotIn('epoch', state)

    def test_repeated_or_stale_negative_evidence_never_reissues(self):
        state = dict(request={'spec': {}, 'oracle':dict(sha256='a', checks=['x'])},
                     phase='needs_upgrade', route={'mode':'standard'},
                     verification=dict(reason='oracle_failed', exit=0, passed=False,
                                       oracle_sha256='a', tree='t', commit='c',
                                       checks=[{'id':'x', 'passed':False}]),
                     candidate=dict(tree='t', commit='c'), history=[{'repair_checks':['x']}])
        self.assertFalse(repair(Path('.'), state))
        state['history'] = []
        state['candidate']['tree'] = 'other'
        self.assertFalse(repair(Path('.'), state))

    def test_host_interlock_precedes_verification(self):
        view = dict(phase='examiner', current_job='active')
        for action in ('wait_for_host_approval', 'inspect_checkout_drift', 'controller_reconcile'):
            self.assertEqual(describe(view, {'action':action}, oracle_required=True)['next_action'], action)
        current = {'action':'verify_receipt'}
        self.assertEqual(describe(view, current, oracle_required=True)['next_action'], 'verify_candidate')
        view['verification_attempt'] = {'status':'running'}
        self.assertEqual(describe(view, current, oracle_required=True)['next_action'], 'reconcile_attempt')

    def test_only_exact_companion_is_allowed(self):
        for path in ('tests/test_other.py', 'test_alpha.py', 'tests/sub/test_alpha.py'):
            with self.assertRaises(ValueError):
                check_pair(['alpha.py', path], path)
        with self.assertRaises(ValueError):
            check_pair(['alpha.py', 'beta.py', 'tests/test_alpha.py'], 'tests/test_alpha.py')
