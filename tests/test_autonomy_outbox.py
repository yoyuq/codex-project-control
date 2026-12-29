import json, tempfile, unittest
from contextlib import ExitStack
from pathlib import Path
from roadmap.autonomy_outbox import Outbox, RESULT
from roadmap.requirement_intake import encoded


class OutboxRecovery(unittest.TestCase):
    def test_issue_recover_retire_exact_receipt_only(self):
        with tempfile.TemporaryDirectory() as t, ExitStack() as cleanup:
            state=Path(t)/'run'; out=Outbox(state,create=True)
            cleanup.callback(out.conn.close)
            with out.transaction():
                out.baseline('a'*40)
                args=dict(role='planner',kind='blind_requirement_plan',payload={'brief':'demo'},logical='first')
                old=out.issue(**args)
            out.conn.close()  # committed but not yet published
            out=Outbox(state)
            cleanup.callback(out.conn.close)
            with out.transaction(): self.assertEqual(out.issue(**args),old)
            out.publish_pending(); out.publish_pending()
            self.assertEqual(len(list((state/'exchange/planner/in').glob('*.json'))),1)
            with out.transaction():
                out.advance('a'*40,reason='test interruption without write')
                new=out.issue(**args)
            out.publish_pending()
            self.assertEqual(new['epoch'],old['epoch']+1)
            self.assertNotEqual(new['job_id'],old['job_id'])
            def receipt(job):
                return {k:job[k] for k in ('role','job_id','revision','epoch')} | dict(schema=RESULT,result={'ok':True})
            out.path('planner','out',old['job_id']).write_bytes(encoded(receipt(old)))
            with self.assertRaisesRegex(ValueError,'stale'):
                with out.transaction():out.accept(old['job_id'],validate=lambda _:None)
            p=out.path('planner','out',new['job_id'])
            p.write_bytes(encoded(receipt(old) | {'job_id':new['job_id']}))
            with self.assertRaisesRegex(ValueError,'not bound'):
                with out.transaction():out.accept(new['job_id'],validate=lambda _:None)
            p.write_bytes(encoded(receipt(new)))
            with out.transaction():self.assertTrue(out.accept(new['job_id'],validate=lambda _:None))
            with self.assertRaisesRegex(ValueError,'completed'):
                with out.transaction():out.accept(new['job_id'],validate=lambda _:None)
            self.assertEqual(out.conn.execute("SELECT count(*) FROM audit WHERE event='accepted'").fetchone()[0],1)
