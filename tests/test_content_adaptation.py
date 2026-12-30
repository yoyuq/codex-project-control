"""Content contracts from real briefs, through Git and the protected CLI."""
import unittest
import test_single_delivery as fixture
from roadmap import obligations, project_contract, test_adapter


class Content(unittest.TestCase):
    def test_examples_do_not_consume_restrictions(self):
        brief='fix freight, freight(5, 3) == 8, no new files, do not touch notes.txt'
        intent=obligations.parse(brief)
        self.assertEqual([r['kind'] for r in intent['clauses']],['behavior','example','constraint','constraint'])
        self.assertEqual(intent['deny'],['notes.txt'])
        self.assertTrue(intent['no_create'])
        for bad in ['fix freight, freight(1,2)==3 # no new files',
                    'fix freight, append "total" delete old to guide.md',
                    'fix freight, append "unfinished to guide.md',
                    'fix freight, freight(1,2)==3 and deploy',
                    'fix freight, freight(1,2)==3 or remove()']:
            with self.assertRaises(ValueError,msg=bad):
                obligations.parse(bad)

    def test_quoted_document_and_parent_restrictions(self):
        text='fix freight, append "First, second and third." to guide.md, no new files'
        parent=project_contract.allocation('F',text,[dict(id='A',brief='fix freight',deps=[])])
        self.assertEqual(parent['intent']['documents'],{'guide.md':'First, second and third.'})
        self.assertTrue(parent['intent']['no_create'])
        self.assertEqual(parent['owners']['requirement_2'],['F_A'])

    def test_replacement_ambiguity(self):
        plan=dict(path='shipping.py',test='tests/test_shipping.py')
        intent=obligations.parse('fix freight, replace "Old" with "New" in guide.md')
        for data in (b'Old value\n',b'Old\nOld\n',b'New\nOld\n'):
            with self.assertRaises(obligations.Blocked):
                obligations.bind(intent,plan,{'shipping.py':b'x',plan['test']:None,'guide.md':data})

    def test_child_cannot_change_another_owners_document(self):
        brief='fix both, replace "Old" with "New" in guide.md'
        parts=[dict(id='A',brief='fix alpha',deps=[],covers=['requirement_2']),
               dict(id='B',brief='fix beta',deps=[])]
        allocation=project_contract.allocation('P',brief,parts)
        p=dict(requests={'P':dict(brief=brief,parts=parts,jobs={'P_A':'a','P_B':'b'},allocation=allocation)})
        for job,suffix in [('P_B','replace "Old" with "New" in guide.md'),
                           ('P_A','replace "Other" with "New" in guide.md')]:
            with self.assertRaisesRegex(ValueError,'unapproved child document'):
                project_contract.effective(p,dict(id=job,brief='fix value, '+suffix))

    def test_scope_and_example_provenance(self):
        from roadmap import contract
        text='修复 freight 禁止新增文件'
        self.assertTrue(obligations.parse(text)['no_create'])
        text='fix freight, append "Use '+chr(96)+'extra'+chr(96)+', then add." to guide.md'
        self.assertIn(chr(96)+'extra'+chr(96),obligations.parse(text)['documents']['guide.md'])
        src='def credit(x): return x'
        tests=('import unittest\nfrom credits import credit\nclass A(unittest.TestCase):\n'
               '    def helper(self): self.assertEqual(credit(2), 0)\n'
               '    def test_x(self):\n        if False: self.assertEqual(credit(2), 1)\n'
               '        self.assertEqual(2, credit(2))\n')
        result=contract.analyze('credits.py',src,{'tests/test_credits.py':tests})
        self.assertEqual([c['expected'] for c in result[0]['cases']],[2])

    def test_invalid_unittest_discovery(self):
        for test in ('    async def test_x(self): pass','    def test_x(self): yield 1',
                     '    def test_x(self): pass\n    def test_x(self): pass'):
            with self.assertRaises(ValueError):
                test_adapter.catalog('test_bad.py','import unittest\nclass X(unittest.TestCase):\n'+test)


class Delivery(unittest.TestCase):
    setUp=fixture.SingleDelivery.setUp
    git=fixture.SingleDelivery.git
    commit=fixture.SingleDelivery.commit
    cli=fixture.SingleDelivery.cli

    def test_inline_example_and_exact_document_replacement(self):
        (self.repo/'shipping.py').write_bytes(b'def freight(base, extra):\n    return base - extra\n')
        doc=self.repo/'guide.md'
        doc.write_bytes('# 说明\r\n旧规则\r\n旧规则备注\r\n'.encode())
        self.commit()
        brief='修复 freight 运费，freight(5, 3) == 8，补回归测试，将 guide.md 中的“旧规则”替换为“运费包含基础费用，另加附加费。”，禁止修改 notes.txt'
        result=self.cli('auto','--brief',brief,'--apply')
        self.assertEqual(doc.read_bytes(),'# 说明\r\n运费包含基础费用，另加附加费。\r\n旧规则备注\r\n'.encode())
        self.assertIn('base + extra',(self.repo/'shipping.py').read_text())
        self.assertIn('freight(5, 3) == 8',(self.repo/'tests/test_shipping.py').read_text())
        self.assertEqual(result,self.cli('status'))
        self.assertEqual(result['obligations'][1]['evidence'],['case_1'])

    def test_importlib_consumer_can_veto(self):
        (self.repo/'tests/test_plugin.py').write_bytes(
            b'from importlib import import_module as load\n'
            b'def test_plugin():\n    orders=load("orders")\n'
            b'    assert orders.in_range("2025-02-28","2025-02-01","2025-02-28") is False\n')
        self.commit()
        out=self.cli('auto','--brief','fix in_range','--apply',rc=1)
        self.assertNotIn('patch',out)
        self.assertEqual((self.repo/'orders.py').read_bytes(),fixture.SOURCE.encode())
        import json
        task=json.loads((self.state/'task/task.json').read_bytes())
        check=task['repair_evidence'][0]['verification']['checks'][-1]
        self.assertEqual(check,dict(id='affected_0',passed=False))

    def test_dynamic_target_unknown_before_dispatch(self):
        (self.repo/'tests/test_plugin.py').write_bytes(
            b'from importlib import import_module as load\n'
            b'def test_plugin():\n    assert load(choose())\n')
        self.commit()
        out=self.cli('auto','--brief','fix in_range','--apply',rc=1)
        self.assertEqual(out['reason_code'],'unknown_dependency')
        self.assertEqual(out['attempts'],0)
        self.assertFalse((self.state/'task/task.json').exists())

    def test_unittest_is_only_contract(self):
        (self.repo/'credits.py').write_bytes(b'def credit(balance, cost):\n    return balance + cost\n')
        t=self.repo/'tests/test_credits.py'
        t.write_bytes(b'import unittest\nfrom credits import credit\nclass Credit(unittest.TestCase):\n'
                      b'    def test_debit(self): self.assertEqual(credit(10, 3), 7)\n')
        self.commit()
        original=t.read_bytes()
        r=self.cli('auto','--brief','fix credit, no new files, do not edit tests/test_credits.py','--apply')
        self.assertEqual(r['output']['paths'],['credits.py'])
        self.assertEqual(t.read_bytes(),original)
        self.assertEqual(r['coverage'][0]['source'],'tests/test_credits.py')
        self.assertIn('balance - cost',(self.repo/'credits.py').read_text())


class ProjectContent(unittest.TestCase):
    def test_project_receipt_covers_inline_example_and_document(self):
        import subprocess
        import test_managed_project as managed
        from pathlib import Path

        case=managed.Managed('test_join')
        self.addCleanup(case.doCleanups)
        case.setUp()
        (case.repo/'guide.md').write_bytes(b'# Limits\nOld value\n')
        subprocess.check_call(['git','add','guide.md'],cwd=case.repo)
        subprocess.check_call(['git','-c','user.name=Test','-c','user.email=test@example.org',
                               'commit','-qm','guide'],cwd=case.repo)
        case.state=case.tmp/'content'
        host=managed.COMMON+"""
if a=='decompose':
    r.update(parts=[dict(id='limit',brief='fix alpha',deps=[])])
elif a=='plan':
    r.update(path='alpha.py',function='alpha')
elif a=='implement':
    r.update(source=p['original'].replace('x < 4','x <= 4'))
else:
    raise ValueError(a)
"""
        reviewer=managed.COMMON+"""
if a=='review_graph':
    assert len(p['allocation']['intent']['clauses'])==4
elif a=='review_plan':
    assert set(p['paths'])=={'alpha.py','guide.md','tests/test_alpha.py'}
    assert p['plan']['scope']['intent']['replace_lines']=={'guide.md':'Old value'}
elif a=='review':
    assert p['source'].replace('x <= 4','x < 4')==p['original']
else:
    raise ValueError(a)
r.update(decision='accept',reason='Reviewed the exact behavior and authorized document line.')
"""
        for role,code in [('host',host),('reviewer',reviewer)]:
            (case.tmp/(role+'.py')).write_text(code+'\nprint(json.dumps(r))\n')
        case.cli('init',*[v for role in ('host','reviewer','examiner','integrator')
                          for v in ('--'+role,str(case.tmp/(role+'.py')))])
        text='fix alpha, alpha(3) == True, add regression tests, replace "Old value" with "Valid, up to and including 4." in guide.md'
        out=case.cli('run','--id','limit','--brief',text)
        self.assertEqual(len(out['final']['requirements']['limit']),4)
        patch=Path(out['final']['patch'])
        subprocess.check_call(['git','apply','--check',str(patch)],cwd=case.repo)
        self.assertIn('-Old value\n+Valid, up to and including 4.',patch.read_text())
        self.assertEqual(out,case.cli('status'))
