"""End-to-end delivery obligations are checked against the user's actual request."""
from pathlib import Path
import json
import unittest

import test_single_delivery as fixture


class OriginalRequest(unittest.TestCase):
    setUp = fixture.SingleDelivery.setUp
    git = fixture.SingleDelivery.git
    commit = fixture.SingleDelivery.commit
    cli = fixture.SingleDelivery.cli

    def test_document_is_delivered(self):
        doc = self.repo/'README.md'
        doc.write_bytes(b'# Orders\n')
        self.commit()
        brief = '修复订单导出漏掉最后一天的数据，补回归测试，并在 README.md 中注明导出范围包含结束日。'
        result = self.cli('auto','--brief',brief,'--apply')
        self.assertEqual(sorted(result['output']['paths']),['README.md','orders.py','tests/test_orders.py'])
        self.assertIn('导出范围包含结束日', doc.read_text(encoding='utf8'))
        self.assertEqual(result['phase'],'completed')
        self.assertTrue(all(x['passed'] for x in result['obligations']))
        self.assertEqual(self.cli('status'),result)

    def test_only_allowed_source(self):
        brief = '修复订单导出漏掉最后一天的数据。补丁只允许修改 orders.py，禁止新增文件。'
        result = self.cli('auto','--brief',brief)
        self.assertEqual(result['patch']['changed_paths'],['orders.py'])
        self.assertIn('regression',[x['id'] for x in result['coverage']])
        self.assertFalse((self.repo/'tests/test_orders.py').exists())
        patch=Path(result['patch']['path'])
        patch.write_bytes(b'changed after verification')
        self.assertNotEqual(self.cli('status')['phase'],'completed')

    def test_unhandled_second_behavior(self):
        result = self.cli('auto','--brief','修复订单导出漏掉最后一天的数据，同时增加按地区筛选功能',rc=1)
        self.assertFalse((self.state/'task').exists())
        self.assertNotIn('patch',result)

    def test_conflicting_scope_never_dispatches(self):
        result = self.cli('auto','--brief','修复订单导出，补回归测试，只能修改 orders.py',rc=1)
        self.assertFalse((self.state/'task').exists())
        self.assertEqual(result['reason_code'],'scope_conflict')


    def test_indirect_consumer_can_veto_delivery(self):
        (self.repo/'summary.py').write_text('from orders import in_range\ndef summary():\n'
                      '    return in_range("2025-02-28","2025-02-01","2025-02-28")\n')
        (self.repo/'tests/test_summary.py').write_text('from summary import summary\n'
                      'def test_invariant():\n    assert summary() is False\n')
        self.commit()
        out=self.cli('auto','--brief','修复订单导出漏掉最后一天的数据','--apply',rc=1)
        self.assertNotIn('patch',out)
        self.assertFalse((self.repo/'tests/test_orders.py').exists())
        state=json.loads((self.state/'task/task.json').read_bytes())
        self.assertIn('affected_0',state['repair_evidence'][0]['verification']['checks'][-1]['id'])
        self.assertFalse(state['repair_evidence'][0]['verification']['checks'][-1]['passed'])

    def test_process_reconciliation(self):
        host=self.root/'pending.py'
        host.write_text("""import json,sys
from pathlib import Path
m=json.load(sys.stdin)
p=m['payload']
key=m['action_id']
r=dict(action_id=key)
if m['action']=='plan':
    item=p['options'][0]
    r.update(path=item['path'],function=item['function'])
elif m['action']=='implement':
    with Path('issued').open('x') as f:
        json.dump(dict(action_id=key,source=p['original'].replace('day < end_day','day <= end_day')),f)
    r.update(status='approval_wait')
else:
    assert m['action']=='observe'
    r.update(response=json.loads(Path('issued').read_text()),original_action_id=p['original_action_id'])
print(json.dumps(r))
""")
        out=self.cli('auto','--brief','fix in_range, no new files','--host',host,rc=1)
        self.assertEqual(out['phase'],'approval_wait',out)
        done=self.cli('resume')
        self.assertEqual(done['phase'],'completed')
        self.assertEqual(done['patch']['changed_paths'],['orders.py'])
        self.assertEqual(len(list((self.state/'exchange').glob('*.json'))),2)


class Obligations(unittest.TestCase):
    def test_unknown_or_conflicting_instructions(self):
        from roadmap import obligations as o
        for text in ('不要修改 gamma','请不要改动这个文件','do not edit alpha.py'):
            self.assertIsNotNone(o.READ_ONLY.search(text))
        self.assertIsNone(o.READ_ONLY.search('修复 alpha，不要修改 beta.py'))
        for brief in ('fix alpha and fix beta','fix alpha, update changelog','修复函数并新增导出功能',
                      '修复 alpha，禁止编辑 ../other.py','修复 alpha 并删除 beta','fix x; deploy',
                      'fix a without modifying other components'):
            with self.subTest(brief=brief),self.assertRaises(ValueError):
                o.parse(brief)
        plan=dict(path='alpha.py',test='tests/test_alpha.py')
        original={'alpha.py':b'x',plan['test']:None}
        for deny in ('禁止修改 alpha.py','only edit beta.py','do not touch alpha.py'):
            with self.assertRaises(o.Blocked):
                o.bind(o.parse('fix alpha, '+deny),plan,original)
        for deny in ('禁止新增文件','不得改测试','do not create files','no new files','only edit alpha.py'):
            self.assertEqual(o.bind(o.parse('fix alpha, '+deny),plan,original)['paths'],['alpha.py'])
        intent=o.parse('fix alpha, append "inclusive range" to docs/guide.txt, no new files')
        self.assertEqual(intent['documents'],{'docs/guide.txt':'inclusive range'})
