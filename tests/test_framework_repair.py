"""Offline checks for the large-package adapter. No network or account needed."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from roadmap import framework_repair as api
from roadmap.contract import Blocked

SOURCE = '''# header
@register()
def wrap(text, width):
    return text


def other():
    return 3
'''


class FrameworkRepair(unittest.TestCase):
    def test_definition_index_and_untouched_neighbors(self):
        files = {f'framework/mod{i}.py':b'def dummy(): pass' for i in range(620)}
        files['framework/text.py'] = SOURCE.encode()
        files['../ignored.py'] = SOURCE.encode()
        chosen, = api.select_regions(files, 'Fix wrap')
        self.assertEqual(chosen['path'], 'framework/text.py')
        old = api.region(SOURCE, 'wrap')[1]
        new = old.replace('return text','return text.strip()')
        self.assertEqual(api.splice(SOURCE, 'wrap', new), SOURCE.replace(old, new))
        for proposal in [new.replace('@register()', '@other()'), new.replace('width', 'size'),
                         new+'def injected(): pass\n', new.replace('return','import os; return'),
                         new.rstrip(), new+'# appended\n']:
            with self.assertRaises(ValueError):
                api.splice(SOURCE,'wrap',proposal)

    def test_class_member_contract(self):
        cls = 'class Lookup(Mixin):\n    def compile(self, val):\n        return val\n'
        fixed = cls.replace('return val','return bool(val)')
        self.assertEqual(api.splice(cls,'Lookup',fixed),fixed)
        for text in [fixed.replace('Mixin','Base'), fixed.replace('compile','another'),
                     fixed+'    extra = 1\n', fixed.replace('self, val','self')]:
            with self.assertRaises(ValueError):
                api.splice(cls,'Lookup',text)

    def test_baseline_and_candidate_require_same_oracle_and_collection(self):
        failed = dict(oracle='pinned',tests=['A.test_a','A.test_b'],failed=['A.test_b'])
        api.validate_run(failed,['test_b'])
        good = failed | dict(failed=[])
        api.validate_run(good,['test_b'],failed)
        for change in [dict(tests=[]),dict(tests=['A.test_a']),dict(tests=['A.test_b']*2),
                       dict(oracle='replaced'),dict(failed=['unknown'])]:
            with self.assertRaises(ValueError):
                api.validate_run(good|change,['test_b'],failed)
        with self.assertRaises(ValueError):
            api.validate_run(good,['test_b'])

    def test_review_block_and_failed_suite_force_new_attempts(self):
        snippet = api.region(SOURCE, 'wrap')[1]
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        roles = dict(host='host',reviewer='reviewer')
        calls = []
        def invoke(role, action, fields):
            calls.append(action)
            if action == 'plan':
                return dict(path='lib/text.py',function='wrap')
            if action == 'implement':
                idx=len(fields['failed_checks'])
                return dict(source=snippet.replace('return text','return '+['1','2','3'][idx]))
            return dict(decision='block' if action=='review' and calls.count('review')==1 else 'accept',
                        reason='recheck width')
        def verify(path,data):
            return [dict(failed=[] if b'return 3\n\n\ndef' in data else ['A.test_b'])]
        with patch.object(api.host_adapter,'invoke',side_effect=invoke):
            result=api.repair(folder,roles,'pin','repair wrap',{'lib/text.py':SOURCE.encode()},verify)
        self.assertEqual(result[-1],3)
        self.assertEqual(calls.count('review'),3)
        self.assertFalse((folder/'attempt-1.json').exists())

    def test_refuse_depleted_attempts(self):
        with patch.object(api.host_adapter,'invoke',side_effect=[
                dict(path='text.py',function='wrap'),dict(decision='accept'),
                *[dict(source=SOURCE)]*3]), self.assertRaises(Blocked):
            api.repair(None,dict(host='host',reviewer='reviewer'),'pin','repair wrap',
                       {'text.py':SOURCE.encode()},None)

    def test_error_cannot_pass_as_a_known_failure_or_disappear_from_results(self):
        observed = dict(oracle='oracle', tests=['A.test_x'], failed=['A.test_x'],
                        errors=[dict(test='A.test_x', exception='AttributeError')])
        with self.assertRaises(ValueError):
            api.validate_run(observed, ['test_x'])
        base = observed | dict(errors=[])
        api.validate_run(observed, ['test_x'], base)
        with self.assertRaises(ValueError):
            api.validate_run(observed | dict(failed=[]), ['test_x'], base)

    def test_private_or_oversize_package_is_not_a_selection_fallback(self):
        for files in ({'../escape.py':SOURCE.encode()}, {'config.py':SOURCE.encode()},
                      {f'package/m{i}.py':b'' for i in range(5001)}):
            with self.assertRaises(ValueError):
                api.select_regions(files,'fix wrap')

