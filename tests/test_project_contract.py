"""Parent commitments survive graph changes and individual host decisions."""
import unittest
from pathlib import Path
import test_managed_project as managed
from roadmap import project_contract as contract


class ParentContract(unittest.TestCase):
    def test_all_constraints_apply_to_all_children(self):
        parts=[dict(id=n,brief='fix '+n,deps=[]) for n in ('alpha','beta')]
        text='fix both limits, no new files, do not touch docs/guide.md'
        allocation=contract.allocation('P',text,parts)
        project=dict(requests={'P':dict(parts=parts,brief=text,allocation=allocation,
                                         jobs={'P_alpha':'a','P_beta':'b'})})
        for part in parts:
            _,intent=contract.effective(project,dict(id='P_'+part['id'],brief=part['brief']))
            self.assertTrue(intent['no_create'])
            self.assertEqual(intent['deny'],['docs/guide.md'])
        for suffix in (', add "note" to docs/guide.md',', fix a third problem'):
            with self.assertRaises(ValueError):
                contract.allocation('P',text+suffix,parts)
        with self.assertRaises(ValueError):
            contract.effective(project,dict(id='P_alpha',brief='fix alpha, append "extra" to other.md'))

    def test_parent_drifts_or_loses_required_paths(self):
        p=[dict(id='A',deps=[],brief='fix alpha')]
        text='fix original.py'
        a=contract.allocation('P',text,p)
        req=dict(parts=p,brief=text,allocation=a,jobs={'P_A':'id'},approval=dict(decision='accept'))
        records=dict(P_A=dict(fact=dict(job_id='id'),plan=dict(path='other.py'),
                              coverage=[dict(kind='behavior',passed=True)]))
        with self.assertRaisesRegex(ValueError,'source missing'):
            contract.coverage(dict(requests=dict(P=req)),records)
        req['brief']='fix other.py'
        with self.assertRaisesRegex(ValueError,'review missing'):
            contract.coverage(dict(requests=dict(P=req)),records)


class ProjectDelivery(unittest.TestCase):
    setUp=managed.Managed.setUp
    cli=managed.Managed.cli

    def test_parent_must_not_create_files(self):
        self.cli('run','--brief','fix alpha beta gamma limits, add regression tests, no new files',rc=1)
        p=self.cli('status')
        self.assertIsNone(p['final'])
        self.assertFalse((self.tmp/'implement.log').exists())
        self.assertEqual(sorted(l['phase'] for l in p['lanes'].values()),
                         ['queued','scope_conflict','scope_conflict'])
