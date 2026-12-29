import json
from contextlib import closing
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import test_autonomy_project as fixture
import test_autonomy_reexamination as reexam_fixture
from roadmap.autonomy_project import Project
from roadmap.autonomy_project_interrupt import reserve
from roadmap.autonomy_outbox import Outbox


class ProjectPendingInterrupt(unittest.TestCase):
    def setUp(self):
        self.f=fixture.UnifiedProject();self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.path=self.f.state/'lanes'/'alpha'
        self.reason='Independently observed interrupted host, no accepted receipt'

    def query(self,db,sql,*args):
        with closing(sqlite3.connect(db)) as conn, conn:return conn.execute(sql,args).fetchall()

    def childq(self,sql,*args):
        return self.query(self.path/'autonomy.sqlite',sql,*args)

    def projectq(self,sql,*args):
        return self.query(self.f.state/'project.sqlite',sql,*args)

    def card(self,view,role):
        return json.loads((self.path/'exchange'/role/'in'/(view['job']+'.json')).read_bytes())

    def args(self,old,role,epoch=1,reason=None,authorized=True):
        args=['--lane','alpha','--job',old['job'],'--role',role,'--epoch',str(epoch),
              '--reason',self.reason if reason is None else reason]
        if authorized:args.append('--accept-local-supervisor')
        return args

    def interrupt(self,old,role,epoch=1,reason=None,authorized=True,rc=0):
        return self.f.call('interrupt',*self.args(old,role,epoch,reason,authorized),rc=rc)

    def examiner(self):
        lanes=self.f.plan_pair()
        self.f.result('alpha','reviewer',lanes['alpha'],lambda j:self.f.review(j,'alpha.py','accept'))
        self.f.result('beta','reviewer',lanes['beta'],lambda j:self.f.review(j,'beta.py','accept'))
        lanes=self.f.once()
        self.f.result('alpha','implementer',lanes['alpha'],lambda j:self.f.candidate(j,'alpha.py',3))
        return self.f.once()['alpha']

    def assert_resumed(self,old,new,role):
        before=self.card(old,role);after=self.card(new,role)
        self.assertNotEqual(old['job'],new['job'])
        self.assertEqual(after,before|dict(job_id=new['job'],epoch=before['epoch']+1))
        self.assertEqual(old['phase'],new['phase'])
        self.assertEqual((old.get('candidate_commit'),old.get('candidate_tree')),
                         (new.get('candidate_commit'),new.get('candidate_tree')))
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',old['job']),[('retired',None)])
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',new['job']),[('pending',None)])
        self.assertEqual(self.f.git('rev-parse','HEAD'),self.f.pin)
        self.assertEqual(self.f.git('status','--porcelain'),'')

    def test_pending_planner_duplicate_and_late_old_reply(self):
        old=self.f.once()['alpha']
        r=self.interrupt(old,'planner');new=r['lane'];self.assertFalse(r['duplicate'])
        self.assert_resumed(old,new,'planner')
        dup=self.interrupt(old,'planner');self.assertTrue(dup['duplicate']);self.assertEqual(dup['lane'],new)
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='project_interrupt_issued'"),[(1,)])
        self.f.result('alpha','planner',old,lambda j:self.f.plan('alpha.py'))
        pending=self.f.once()['alpha']
        self.assertEqual(pending['job'],new['job'])
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='late_receipt_rejected' AND item=?",old['job']),[(1,)])
        self.f.result('alpha','planner',new,lambda j:self.f.plan('alpha.py'))
        next_job=self.f.once()['alpha']
        self.assertEqual(next_job['phase'],'reviewer')
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',old['job']),[('retired',None)])

    def test_pending_examiner_unchanged_candidate_then_valid_acceptance(self):
        old=self.examiner()
        new=self.interrupt(old,'examiner')['lane'];self.assert_resumed(old,new,'examiner')
        self.f.result('alpha','examiner',new,self.f.independent)
        end=self.f.once()['alpha']
        self.assertEqual(end['phase'],'accepted')
        self.assertEqual(end['candidate_commit'],old['candidate_commit'])
        self.assertEqual(end['candidate_tree'],old['candidate_tree'])

    def test_wrong_role_epoch_job_and_no_supervisor(self):
        old=self.f.once()['alpha']
        self.interrupt(old,'reviewer',rc=2)
        self.interrupt(old,'planner',epoch=2,rc=2)
        self.interrupt(old|dict(job='a'*64),'planner',rc=2)
        self.interrupt(old,'planner',authorized=False,rc=2)
        self.assertEqual(self.f.once()['alpha'],old)
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])

    def test_sealed_failure_cannot_be_interrupt_reopened(self):
        old=self.examiner()
        def fail(j):
            return self.f.independent(j)|dict(decision='fail',checks=[dict(id='actual-failure',passed=False)])
        self.f.result('alpha','examiner',old,fail)
        end=self.f.once()['alpha'];self.assertEqual(end['phase'],'blocked')
        self.interrupt(end,'examiner',rc=2)
        self.assertEqual(self.f.once()['alpha'],end)
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])
        self.assertEqual(self.childq('SELECT status FROM jobs WHERE job=?',old['job']),[('accepted',)])

    def test_existing_actor_result_never_retired(self):
        old=self.f.once()['alpha']
        self.f.result('alpha','planner',old,lambda j:self.f.plan('alpha.py'))
        self.assertIn('result already present',self.interrupt(old,'planner',rc=2))
        end=self.f.once()['alpha'];self.assertEqual(end['phase'],'reviewer')
        self.assertEqual(self.childq('SELECT status FROM jobs WHERE job=?',old['job']),[('accepted',)])
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])

    def test_result_between_reservation_and_child_transition_cancels(self):
        old=self.f.once()['alpha'];project=Project(self.f.state)
        try:
            iid,duplicate,pending=reserve(project,lane='alpha',job=old['job'],role='planner',epoch=1,
                                           reason=self.reason,authorized=True)
            self.assertEqual(pending['phase'],'interrupt_pending')
            self.f.result('alpha','planner',old,lambda j:self.f.plan('alpha.py'))
            # Cancellation committed child but parent projection interrupted.
            with patch.object(Outbox,'publish_pending',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
        finally:project.conn.close()
        self.assertEqual(self.f.call('status')['requirements'][0]['phase'],'interrupt_pending')
        resumed=self.f.once()['alpha'];self.assertEqual(resumed['job'],old['job'])
        self.assertEqual(resumed['interrupt']['status'],'cancelled_receipt_present')
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])
        end=self.f.once()['alpha'];self.assertEqual(end['phase'],'reviewer')
        self.assertEqual(self.childq('SELECT status FROM jobs WHERE job=?',old['job']),[('accepted',)])

    def test_restart_before_child_commit_and_after_child_commit(self):
        old=self.examiner();project=Project(self.f.state)
        try:
            reserve(project,lane='alpha',job=old['job'],role='examiner',epoch=1,reason=self.reason,authorized=True)
            with patch.object(Outbox,'issue',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
            self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])
            with patch.object(Outbox,'publish_pending',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
        finally:project.conn.close()
        self.assertEqual(self.f.call('status')['requirements'][0]['phase'],'interrupt_pending')
        issued=self.childq("SELECT item FROM audit WHERE event='project_interrupt_issued'")
        self.assertEqual(len(issued),1)
        new=self.f.once()['alpha'];self.assert_resumed(old,new,'examiner')
        self.assertEqual(new['job'],issued[0][0])
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='project_interrupt_issued'"),[(1,)])

    def test_stale_old_envelope_on_fresh_path_quarantines_not_consumes(self):
        old=self.examiner();new=self.interrupt(old,'examiner')['lane']
        self.f.result('alpha','examiner',old,self.f.independent)
        wire=(self.path/'exchange/examiner/out'/(old['job']+'.json')).read_bytes()
        (self.path/'exchange/examiner/out'/(new['job']+'.json')).write_bytes(wire)
        end=self.f.once()['alpha']
        self.assertEqual(end['phase'],'quarantined')
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',new['job']),[('pending',None)])
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',old['job']),[('retired',None)])

    def test_registered_reexamination_failure_cannot_be_interrupted(self):
        # Use the existing concrete reexamination fixture, including actual
        # execution subprocess evidence, not a forged SQLite row.
        r=reexam_fixture.ProjectReexamination()
        r.setUp();self.addCleanup(r.doCleanups)
        r.prepare();new=r.authorize()
        verdict=r.fresh(new,'fail')
        error=r.f.call('interrupt','--lane','alpha','--job',new['job'],'--role','examiner',
                       '--epoch','3','--reason',self.reason,'--accept-local-supervisor',rc=2)
        self.assertIn('actual reexamination execution evidence already registered',error)
        self.assertEqual(r.f.once()['alpha']['job'],new['job'])
        r.f.result('alpha','examiner',new,verdict)
        end=r.f.once()['alpha'];self.assertEqual(end['phase'],'blocked')
        self.assertEqual(r.childq("SELECT status FROM jobs WHERE job=?",new['job']),[('accepted',)])
        self.assertEqual(r.childq('SELECT epoch FROM meta'),[(3,)])

    def test_execution_registration_cannot_interleave_pending_interrupt(self):
        r=reexam_fixture.ProjectReexamination()
        r.setUp();self.addCleanup(r.doCleanups)
        r.prepare();new=r.authorize()
        r.fresh(new,'fail',register=False)
        project=Project(r.f.state)
        try:
            reserve(project,lane='alpha',job=new['job'],role='examiner',epoch=3,
                    reason=self.reason,authorized=True)
            out=r.f.call('reexamination-evidence','--lane','alpha','--evidence',r.f.root/'fresh-execution.json',
                         '--accept-local-supervisor',rc=2)
            self.assertIn('current lane is not a reexamination examiner',out)
            # No registered evidence existed at the explicit observation
            # boundary. A crash before issuance leaves the reserved intent.
            with patch.object(Outbox,'issue',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
        finally:project.conn.close()
        resumed=r.f.once()['alpha'];self.assertNotEqual(resumed['job'],new['job'])
        self.assertEqual(resumed['phase'],'examiner')
        self.assertEqual(r.childq('SELECT epoch FROM meta'),[(4,)])

    def test_concurrent_same_intent_and_different_old_intent(self):
        old=self.f.once()['alpha']
        args=self.f.argv('interrupt',*self.args(old,'planner'))
        procs=[subprocess.Popen(args,cwd=self.f.root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(2)]
        result=[]
        for p in procs:
            stdout,stderr=p.communicate(timeout=30);self.assertEqual(p.returncode,0,stderr)
            result.append(json.loads(stdout))
        self.assertEqual({r['duplicate'] for r in result},{False,True})
        self.assertEqual(result[0]['lane']['job'],result[1]['lane']['job'])
        self.interrupt(old,'planner',reason='different reason',rc=2)
        self.assertEqual(self.projectq('SELECT count(*) FROM interruptions'),[(1,)])
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(2,)])


if __name__=='__main__': unittest.main()
