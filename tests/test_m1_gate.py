import json
import unittest
from pathlib import Path

import test_single_delivery as fixture
from roadmap import obligations, test_adapter


class Gate(unittest.TestCase):
    setUp=fixture.SingleDelivery.setUp
    git=fixture.SingleDelivery.git
    commit=fixture.SingleDelivery.commit
    cli=fixture.SingleDelivery.cli

    def test_new_domain_with_fixture_and_inline_restrictions(self):
        (self.repo/'balance.py').write_text('def balance(total, used):\n    """\n    >>> balance(7, 2)\n    5\n    """\n    return total + used\n')
        test=self.repo/'tests/test_balance.py'
        test.write_text('import unittest\nfrom balance import balance\nclass Account(unittest.TestCase):\n'
                        '    def setUp(self): self.remaining=6\n'
                        '    def test_remaining(self): self.assertEqual(balance(10,4),self.remaining)\n')
        self.commit()
        data=test.read_bytes()
        r=self.cli('auto','--brief','fix balance do not touch tests/test_balance.py, no new files',
                   '--request-id','test-42','--apply')
        self.assertEqual(r['output']['paths'],['balance.py'])
        self.assertIn('affected_0',[c['id'] for c in r['coverage']])
        self.assertIn('total - used',(self.repo/'balance.py').read_text())
        self.assertEqual(data,test.read_bytes())
        self.assertEqual(self.cli('status'),r)
        (self.repo/'balance.py').write_text('# personal change')
        self.assertEqual(self.cli('status')['phase'],'delivery_drift')

    def test_skipped_test_not_delivered(self):
        (self.repo/'tests/test_orders.py').write_text('import unittest\nclass Quality(unittest.TestCase):\n'
                          '    @unittest.skip("requires server")\n    def test_ready(self): pass\n')
        self.commit()
        result=self.cli('auto','--brief','fix in_range','--apply',rc=1)
        self.assertNotIn('patch',result)
        self.assertEqual((self.repo/'orders.py').read_bytes(),fixture.SOURCE.encode())
        self.assertEqual(result['attempts'],1,result)


class ClauseChecks(unittest.TestCase):
    def test_missing_punctuation(self):
        for text in ('fix balance no new files','修复余额禁止新建文件','修复余额不允许新增任何文件'):
            self.assertTrue(obligations.parse(text)['no_create'])
        for text in ('fix balance do not edit helper.py','修复余额禁止修改 helper.py'):
            self.assertEqual(obligations.parse(text)['deny'],['helper.py'])
        for text in ('fix ../test.py','fix balance, only modify ./balance.py','fix balance nor edit anything',
                     'fix x, patch only, apply to workspace'):
            with self.assertRaises(ValueError,msg=text):
                obligations.parse(text)

    def test_unsafe_discovery(self):
        for src in ('def test_x(value): pass','class TestFake:\n def test_x(self): pass',
                    'def test_x(): yield 1','async def test_one(): pass'):
            with self.assertRaises(ValueError):
                test_adapter.catalog('test.py',src)
