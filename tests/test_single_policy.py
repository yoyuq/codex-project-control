import unittest
from unittest.mock import patch
from pathlib import Path
from roadmap import contract, host_adapter


class Policy(unittest.TestCase):
    def discover(self, files, text, answer=None):
        with patch.object(contract, 'inventory', return_value=files):
            return contract.discover(Path('.'),'pin',text,answer=answer)

    def test_literal_clarification(self):
        files={'calc.py':'def subtract(a,b): return a+b'}
        with self.assertRaisesRegex(contract.Blocked,'No literal'):
            self.discover(files,'fix subtract')
        item=self.discover(files,'fix subtract','subtract(5,2) == 3')
        self.assertEqual(item['cases'][0]['evidence'],'clarification')
        self.assertEqual(item['cases'][0]['expected'],3)
        for unsafe in ('subtract(input(),2) == 3','subtract(1,2) == run()'):
            with self.assertRaises(contract.Blocked):
                self.discover(files,'fix subtract',unsafe)

    def test_existing_test_examples(self):
        files={'calc.py':'def subtract(a,b): return a+b',
               'tests/test_calc.py':'import calc\ndef test_diff():\n    assert calc.subtract(5,2) == 3\n'}
        plan=self.discover(files,'fix subtract')
        self.assertEqual(plan['cases'][0]['evidence'],'tests/test_calc.py')
        new=host_adapter.propose(plan,files['calc.py'],0)
        self.assertIn('a-b',new)
        host_adapter.independent_review(plan,files['calc.py'],new)
        for invalid in ('def subtract(a,b): return 3', 'def subtract(a,b): return a-b\nprint(3)'):
            with self.assertRaises(ValueError):
                host_adapter.independent_review(plan,files['calc.py'],invalid)

    def test_no_unrelated_match_or_risk_downgrade(self):
        files={'calc.py':'def subtract(a,b): return a+b'}
        for text in ('fix different service','fix payment subtract','修复登录 subtract'):
            with self.assertRaises(contract.Blocked):
                self.discover(files,text)
