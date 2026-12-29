import base64
import hashlib
import sys
import json
from pathlib import Path
from contextlib import closing
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import test_autonomy_project as fixture
from roadmap.autonomy_project import Project
from roadmap.autonomy_reexamine import reserve
from roadmap.autonomy_outbox import Outbox
from roadmap.requirement_intake import sha


class ProjectReexamination(unittest.TestCase):
    def setUp(self):
        self.f=fixture.UnifiedProject()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.child=self.f.state/'lanes'/'alpha'
        self.proof_file=self.f.root/'proof.json'
        self.evidence_file=self.f.root/'oracle-evidence'
        self.evidence=b'Independently reproduced wrong test expectation; private proof bytes.\n'
        self.evidence_file.write_bytes(self.evidence)

    def query(self,db,sql,*args):
        with closing(sqlite3.connect(db)) as conn, conn:
            return conn.execute(sql,args).fetchall()

    def childq(self,sql,*args):
        return self.query(self.child/'autonomy.sqlite',sql,*args)

    def projectq(self,sql,*args):
        return self.query(self.f.state/'project.sqlite',sql,*args)

    def fail(self,j):
        return dict(decision='fail',candidate_commit=j['payload']['candidate_commit'],
                    candidate_tree=j['payload']['candidate_tree'],evidence_id='first-oracle',
                    checks=[dict(id='upstream',passed=True),dict(id='oracle-check',passed=False)],
                    summary='Independent exam reported failing oracle')

    def new_verdict(self,j,decision='pass',**kw):
        r=dict(decision=decision,candidate_commit=j['payload']['candidate_commit'],
               candidate_tree=j['payload']['candidate_tree'],evidence_id='new-independent-evidence',
               checks=[dict(id='upstream',passed=True),dict(id='oracle-check',passed=decision=='pass')],
               summary='Independent full examination with repaired oracle')
        return r | kw

    def artifact(self,items,kind,raw):
        digest=hashlib.sha256(raw).hexdigest()
        items[digest]=dict(kind=kind,sha256=digest,content_b64=base64.b64encode(raw).decode())
        return digest

    def actual(self,items,label,code=0):
        script=f"print({label!r}); raise SystemExit({code})".encode()
        argv=[sys.executable,'-c',script.decode()]
        r=subprocess.run(argv,capture_output=True)
        return dict(test_sha256=self.artifact(items,'test',script),log_sha256=self.artifact(items,'log',r.stdout+r.stderr),
                    command=argv,exit_code=r.returncode)

    def oracle_bundle(self):
        items={}
        rows=[dict(id='upstream',passed=True,**self.actual(items,'upstream pass')),
              dict(id='oracle-check',passed=False,**self.actual(items,'original oracle fail',1))]
        rep=self.actual(items,'same upstream behavior')
        tid=rep.pop('test_sha256')
        proof=self.proof
        binding={k:proof[k] for k in ('lane','failed_job','failed_receipt_sha256','candidate_commit','candidate_tree')}
        tree=self.f.git('rev-parse','HEAD^{tree}')
        binding.update(baseline_commit=self.f.pin,baseline_tree=tree)
        # Freeze exact prospective test source and command BEFORE oracle review.
        # The controlled fixture test reads a mock result flag when later executed.
        outcome=self.f.root/'oracle-outcome'
        script=f"from pathlib import Path; passed=Path({str(outcome)!r}).read_text()=='pass'; print('oracle confirmed', passed); raise SystemExit(0 if passed else 1)".encode()
        tid2=self.artifact(items,'test',script)
        self.approved=[dict(id='upstream',test_sha256=rows[0]['test_sha256'],command=rows[0]['command']),
                       dict(id='oracle-check',test_sha256=tid2,command=[sys.executable,'-c',script.decode()])]
        obj=dict(schema='cpc.oracle-evidence.v2',binding=binding,original_checks=rows,
                 approved_fresh_checks=self.approved,
                 reproductions=[dict(id='oracle-check',test_sha256=tid,observation='same upstream behavior',
                                     baseline=dict(commit=self.f.pin,tree=tree,**rep),
                                     candidate=dict(commit=proof['candidate_commit'],tree=proof['candidate_tree'],**rep))],
                 artifacts=list(items.values()))
        self.evidence=json.dumps(obj,sort_keys=True).encode()
        self.evidence_file.write_bytes(self.evidence)
        self.proof['oracle_evidence_sha256']=hashlib.sha256(self.evidence).hexdigest()

    def oracle_review(self,j,decision='accept'):
        marker=j['payload']['reexamination']
        return {k:marker[k] for k in ('oracle_evidence_sha256','check_manifest_sha256','approved_manifest_sha256','correction_manifest_sha256','failed_job','failed_checks')} | dict(
            decision=decision,summary='Independent review of original and reproduced oracle evidence')

    def authorize(self):
        r=self.cmd();self.assertFalse(r['duplicate'])
        self.oracle=r['lane'];self.assertEqual(self.oracle['phase'],'oracle_review')
        self.f.result('alpha','reviewer',self.oracle,self.oracle_review)
        new=self.f.once()['alpha'];self.assertEqual(new['phase'],'examiner')
        return new

    def fresh(self,new,decision='pass',*,register=True):
        job=json.loads((self.child/'exchange/examiner/in'/(new['job']+'.json')).read_bytes())
        items={}
        (self.f.root/'oracle-outcome').write_text(decision)
        checks=[]
        for row in self.approved:
            script=row['command'][-1].encode()
            self.assertEqual(self.artifact(items,'test',script),row['test_sha256'])
            r=subprocess.run(row['command'],capture_output=True)
            checks.append(row|dict(passed=r.returncode==0,exit_code=r.returncode,log_sha256=self.artifact(items,'log',r.stdout+r.stderr)))
        marker=job['payload']['reexamination']
        data=dict(schema='cpc.reexamination-execution.v1',examiner_job=new['job'],
                  candidate_commit=new['candidate_commit'],candidate_tree=new['candidate_tree'],
                  check_manifest_sha256=marker['check_manifest_sha256'],approved_manifest_sha256=marker['approved_manifest_sha256'],
                  correction_manifest_sha256=marker['correction_manifest_sha256'],
                  oracle_review_receipt_sha256=job['payload']['oracle_review_receipt_sha256'],checks=checks,artifacts=list(items.values()))
        raw=json.dumps(data,sort_keys=True).encode()
        ef=self.f.root/'fresh-execution.json';ef.write_bytes(raw)
        digest=hashlib.sha256(raw).hexdigest()
        if register:
            result=self.f.call('reexamination-evidence','--lane','alpha','--evidence',ef,'--accept-local-supervisor')
            self.assertEqual(result['evidence_id'],digest)
        return lambda j:self.new_verdict(j,decision,evidence_id=digest)

    def prepare(self, phase='blocked'):
        f=self.f
        lanes=f.plan_pair()
        f.result('alpha','reviewer',lanes['alpha'],lambda j:f.review(j,'alpha.py','accept'))
        f.result('beta','reviewer',lanes['beta'],lambda j:f.review(j,'beta.py','block'))
        lanes=f.once()
        f.result('alpha','implementer',lanes['alpha'],lambda j:f.candidate(j,'alpha.py',3))
        lanes=f.once()
        self.old=lanes['alpha']
        if phase=='blocked':
            f.result('alpha','examiner',self.old,self.fail)
            self.old=f.once()['alpha']
            self.assertEqual(self.old['phase'],'blocked')
            self.sealed=self.childq('SELECT result FROM jobs WHERE job=?',self.old['job'])[0][0]
            canonical=sha(json.loads(self.sealed))
        else:canonical='a'*64
        self.proof=dict(schema='cpc.project-reexamination.v1',lane='alpha',failed_job=self.old['job'],
                         failed_receipt_sha256=canonical,candidate_commit=self.old['candidate_commit'],
                         candidate_tree=self.old['candidate_tree'],oracle_evidence_sha256=hashlib.sha256(self.evidence).hexdigest(),
                         reviewer='independent-oracle-auditor',decision='retest_same_candidate',
                         reason='Oracle contradicted independent baseline reproduction; repeat every check.')
        self.oracle_bundle()
        return self.old

    def cmd(self,proof=None,*,authorized=True,rc=0):
        self.proof_file.write_text(json.dumps(self.proof if proof is None else proof),encoding='utf-8')
        args=['--evidence',self.proof_file,'--oracle-evidence',self.evidence_file]
        if authorized:args.append('--accept-local-supervisor')
        return self.f.call('reexamine',*args,rc=rc)

    def verify_new_card(self,v):
        self.assertEqual(v['phase'],'examiner')
        self.assertNotEqual(v['job'],self.old['job'])
        self.assertEqual((v['candidate_commit'],v['candidate_tree']),
                         (self.old['candidate_commit'],self.old['candidate_tree']))
        card=json.loads((self.child/'exchange/examiner/in'/(v['job']+'.json')).read_bytes())
        self.assertEqual(card['epoch'],3)
        self.assertEqual(card['payload']['reexamination']['failed_job'],self.old['job'])
        self.assertEqual(card['payload']['reexamination']['previous_failure']['decision'],'fail')
        self.assertNotIn(self.evidence.decode().strip(),json.dumps(card))
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',self.old['job']),[('accepted',self.sealed)])
        return card

    def test_exact_retest_success_preserves_old_fail_and_peer_block(self):
        self.prepare()
        new=self.authorize()
        self.verify_new_card(new)
        repeat=self.cmd();self.assertTrue(repeat['duplicate']);self.assertEqual(repeat['lane'],new)
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_issued'"),[(1,)])
        self.assertEqual(self.projectq("SELECT count(*) FROM journal WHERE event='reexamination_authorized'"),[(1,)])
        # Old actor tries to overwrite the old result with a pass; immutable
        # sealed row doesn't change and the fresh examiner stays pending.
        self.f.result('alpha','examiner',self.old,self.new_verdict)
        self.assertEqual(self.f.once()['alpha']['phase'],'examiner')
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_old_receipt_rejected'"),[(1,)])
        self.f.result('alpha','examiner',new,self.fresh(new))
        end=self.f.once()
        self.assertEqual(end['alpha']['phase'],'accepted')
        self.assertEqual(end['alpha']['candidate_tree'],self.old['candidate_tree'])
        self.assertEqual(end['beta']['phase'],'blocked')
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',self.old['job']),[('accepted',self.sealed)])
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='accepted' AND item=?",self.old['job']),[(1,)])
        graph=json.loads((Path(end['alpha']['snapshot'])/'architecture.json').read_bytes())
        self.assertEqual(graph['reexamination']['failed_job'],self.old['job'])
        self.assertNotIn(self.evidence.decode().strip(),json.dumps(graph))
        self.assertEqual(self.f.git('rev-parse','HEAD'),self.f.pin)
        self.assertEqual(self.f.git('status','--porcelain'),'')

    def test_invalid_proof_inputs_and_no_authority_remain_blocked(self):
        self.prepare()
        for field,value in [
            ('decision','override_failure'),('failed_job','0'*64),('failed_receipt_sha256','0'*64),
            ('candidate_commit',self.f.pin),('candidate_tree','0'*40),
            ('oracle_evidence_sha256','0'*64),('reviewer','examiner'),('reason',' '),
        ]:
            with self.subTest(field=field):
                self.cmd(self.proof|{field:value},rc=2)
        self.cmd(self.proof|{'allow_pass':True},rc=2)
        self.cmd(authorized=False,rc=2)
        self.assertEqual(self.f.once()['alpha'],self.old)
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])
        self.assertEqual(self.projectq("SELECT count(*) FROM journal WHERE event='reexamination_authorized'"),[(0,)])

    def test_reject_nonterminal_and_reviewer_block(self):
        self.prepare(phase='examiner')
        self.cmd(rc=2)
        self.assertEqual(self.f.once()['alpha']['phase'],'examiner')
        beta=self.f.once()['beta']
        self.cmd(self.proof|{'lane':'beta','failed_job':beta['job']},rc=2)

    def test_real_second_failure_cannot_be_reopened_even_with_new_oracle_evidence(self):
        self.prepare()
        new=self.authorize()
        self.f.result('alpha','examiner',new,self.fresh(new,'fail'))
        end=self.f.once()['alpha'];self.assertEqual(end['phase'],'blocked')
        sealed=self.childq('SELECT result FROM jobs WHERE job=?',end['job'])[0][0]
        proof=self.proof|dict(failed_job=end['job'],failed_receipt_sha256=sha(json.loads(sealed)),
                              reason='Another claimed oracle error')
        self.assertIn('budget exhausted',self.cmd(proof,rc=2))
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(3,)])
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_issued'"),[(1,)])

    def test_new_examiner_cannot_omit_prior_failure_or_reuse_evidence(self):
        self.prepare()
        new=self.authorize()
        normal=self.fresh(new)
        self.f.result('alpha','examiner',new,lambda j:normal(j)|dict(checks=[dict(id='upstream',passed=True)]))
        end=self.f.once()['alpha']
        self.assertEqual(end['phase'],'quarantined')
        self.assertIn('registered actual execution evidence',end['reason'])
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',new['job']),[('pending',None)])

    def test_new_examiner_cannot_reuse_original_evidence_id(self):
        self.prepare()
        new=self.authorize()
        normal=self.fresh(new)
        self.f.result('alpha','examiner',new,lambda j:normal(j)|dict(evidence_id='first-oracle'))
        end=self.f.once()['alpha']
        self.assertEqual(end['phase'],'quarantined')
        self.assertIn('registered actual execution evidence',end['reason'])
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',new['job']),[('pending',None)])

    def test_wrong_git_head_rejected_after_reservation(self):
        self.prepare()
        project=Project(self.f.state)
        try:
            _,_,pending=reserve(project,self.proof,self.evidence,True)
            self.assertEqual(pending['phase'],'reexamine_pending')
            (self.f.repo/'alpha.py').write_text('def value(): return 99\n')
            self.f.git('add','alpha.py')
            self.f.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','new HEAD')
            with self.assertRaisesRegex(ValueError,'baseline no longer matches'):
                project.step('alpha')
            self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])
        finally:project.conn.close()

    def test_restart_before_child_commit_and_after_result_commit(self):
        self.prepare()
        project=Project(self.f.state)
        try:
            reserve(project,self.proof,self.evidence,True)
            with patch.object(Outbox,'issue',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
            self.assertEqual(self.childq('SELECT epoch FROM meta'),[(1,)])
            self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_oracle_issued'"),[(0,)])
            oracle=project.step('alpha');self.assertEqual(oracle['phase'],'oracle_review')
            self.f.result('alpha','reviewer',oracle,self.oracle_review)
            new=project.step('alpha');self.verify_new_card(new)
            self.f.result('alpha','examiner',new,self.fresh(new))
            with patch('roadmap.autonomy_project.publish',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
            self.assertEqual(self.childq("SELECT status FROM jobs WHERE job=?",new['job']),[('accepted',)])
        finally:project.conn.close()
        self.assertEqual(self.f.once()['alpha']['phase'],'accepted')
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='accepted' AND item=?",new['job']),[(1,)])
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_issued'"),[(1,)])

    def test_fresh_job_rejects_old_envelope(self):
        self.prepare()
        new=self.authorize()
        (self.child/'exchange/examiner/out'/(new['job']+'.json')).write_bytes(self.sealed)
        end=self.f.once()['alpha'];self.assertEqual(end['phase'],'quarantined')
        self.assertIn('not bound',end['reason'])
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',new['job']),[('pending',None)])

    def test_restart_after_project_intent_and_child_commit_recovers_exactly_once(self):
        self.prepare()
        project=Project(self.f.state)
        try:
            intent,duplicate,pending=reserve(project,self.proof,self.evidence,True)
            self.assertFalse(duplicate)
            self.assertEqual(pending['phase'],'reexamine_pending')
            # Stop after child transaction commits but before project can
            # publish the new card / commit its outer lane progress.
            with patch.object(Outbox,'publish_pending',side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):project.step('alpha')
        finally:project.conn.close()
        self.assertEqual(self.f.call('status')['requirements'][0]['phase'],'reexamine_pending')
        issued=self.childq("SELECT item FROM audit WHERE event='reexamination_oracle_issued'")
        self.assertEqual(len(issued),1)
        oracle=self.f.once()['alpha'];self.assertEqual(oracle['phase'],'oracle_review')
        self.assertEqual(oracle['job'],issued[0][0])
        self.f.result('alpha','reviewer',oracle,self.oracle_review)
        new=self.f.once()['alpha'];self.verify_new_card(new)
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_issued'"),[(1,)])
        self.assertTrue(self.cmd()['duplicate'])

    def test_duplicate_original_id_cannot_hide_a_sealed_failure(self):
        normal=self.fail
        self.fail=lambda j:normal(j)|dict(checks=[dict(id='oracle-check',passed=False),
                                  dict(id='upstream',passed=True),dict(id='oracle-check',passed=True)])
        self.prepare()
        self.assertIn('duplicate original check IDs',self.cmd(rc=2))
        self.assertEqual(self.f.once()['alpha'],self.old)

    def test_fresh_cannot_relabel_unchanged_failed_test_as_pass(self):
        self.prepare()
        new=self.authorize()
        self.fresh(new,register=False)
        ef=self.f.root/'fresh-execution.json'
        fresh=json.loads(ef.read_bytes())
        original=json.loads(self.evidence)
        failed=next(x for x in original['original_checks'] if not x['passed'])
        actual=next(x for x in fresh['checks'] if x['id']=='oracle-check')
        actual.update(test_sha256=failed['test_sha256'],command=failed['command'])
        fresh['artifacts'] += [a for a in original['artifacts'] if a['sha256']==failed['test_sha256']]
        ef.write_text(json.dumps(fresh),encoding='utf8')
        error=self.f.call('reexamination-evidence','--lane','alpha','--evidence',ef,'--accept-local-supervisor',rc=2)
        self.assertIn('independently approved check IDs',error)
        self.assertEqual(self.f.once()['alpha']['phase'],'examiner')

    def test_actual_empty_script_cannot_replace_original_passing_check(self):
        self.prepare()
        new=self.authorize()
        self.fresh(new,register=False)
        ef=self.f.root/'fresh-execution.json'
        data=json.loads(ef.read_bytes())
        items={a['sha256']:a for a in data['artifacts']}
        row=next(x for x in data['checks'] if x['id']=='upstream')
        row.update(self.actual(items,'arbitrary no-op called pass'))
        data['artifacts']=list(items.values())
        ef.write_text(json.dumps(data),encoding='utf8')
        error=self.f.call('reexamination-evidence','--lane','alpha','--evidence',ef,'--accept-local-supervisor',rc=2)
        self.assertIn('independently approved check IDs',error)
        self.assertEqual(self.f.once()['alpha']['phase'],'examiner')

    def test_cannot_approve_replacing_original_passing_test_source(self):
        self.prepare()
        obj=json.loads(self.evidence)
        passing=next(x for x in obj['approved_fresh_checks'] if x['id']=='upstream')
        failing=next(x for x in obj['approved_fresh_checks'] if x['id']=='oracle-check')
        passing['test_sha256']=failing['test_sha256']
        raw=json.dumps(obj).encode();self.evidence_file.write_bytes(raw)
        error=self.cmd(self.proof|dict(oracle_evidence_sha256=hashlib.sha256(raw).hexdigest()),rc=2)
        self.assertIn('passing test source must be unchanged',error)
        self.assertEqual(self.f.once()['alpha'],self.old)

    def test_cannot_smuggle_noop_argv_with_unchanged_passing_script_sha(self):
        self.prepare()
        obj=json.loads(self.evidence)
        passing=next(x for x in obj['approved_fresh_checks'] if x['id']=='upstream')
        passing['command']=[sys.executable,'-c',"print('unrelated no-op')"]
        raw=json.dumps(obj).encode();self.evidence_file.write_bytes(raw)
        error=self.cmd(self.proof|dict(oracle_evidence_sha256=hashlib.sha256(raw).hexdigest()),rc=2)
        self.assertIn('passing test command must be unchanged',error)
        self.assertEqual(self.f.once()['alpha'],self.old)

    def test_arbitrary_text_oracle_and_forged_manifest_rejected(self):
        self.prepare()
        bad=b'Arbitrary text; no baseline test or independent review performed'
        self.evidence_file.write_bytes(bad)
        self.cmd(self.proof|dict(oracle_evidence_sha256=hashlib.sha256(bad).hexdigest()),rc=2)
        # Structured shape but missing observed literal in both actual logs.
        fake=json.loads(self.evidence);fake['reproductions'][0]['observation']='not in transcript'
        raw=json.dumps(fake).encode();self.evidence_file.write_bytes(raw)
        self.cmd(self.proof|dict(oracle_evidence_sha256=hashlib.sha256(raw).hexdigest()),rc=2)
        self.assertEqual(self.f.once()['alpha'],self.old)

    def test_oracle_review_required_and_no_fresh_evidence_no_acceptance(self):
        self.prepare()
        oracle=self.cmd()['lane']
        self.assertEqual(oracle['phase'],'oracle_review')
        self.assertEqual(self.f.once()['alpha']['phase'],'oracle_review')
        self.f.result('alpha','reviewer',oracle,self.oracle_review)
        new=self.f.once()['alpha']
        self.f.result('alpha','examiner',new,lambda j:self.new_verdict(j,evidence_id='arbitrary-label-123'))
        self.assertEqual(self.f.once()['alpha']['phase'],'examiner')
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',new['job']),[('pending',None)])
        self.fresh(new)
        bad=self.f.once()['alpha']
        self.assertEqual(bad['phase'],'quarantined')
        self.assertIn('registered actual execution evidence',bad['reason'])

    def test_independent_oracle_review_can_block(self):
        self.prepare()
        oracle=self.cmd()['lane']
        self.f.result('alpha','reviewer',oracle,lambda j:self.oracle_review(j,'block'))
        end=self.f.once()['alpha']
        self.assertEqual(end['phase'],'blocked')
        self.assertEqual(self.childq("SELECT count(*) FROM audit WHERE event='reexamination_issued'"),[(0,)])
        self.assertEqual(self.childq('SELECT status,result FROM jobs WHERE job=?',self.old['job']),[('accepted',self.sealed)])

    def test_concurrent_identical_requests_single_new_epoch(self):
        self.prepare()
        self.proof_file.write_text(json.dumps(self.proof),encoding='utf8')
        argv=self.f.argv('reexamine','--evidence',self.proof_file,'--oracle-evidence',self.evidence_file,'--accept-local-supervisor')
        p=[subprocess.Popen(argv,cwd=self.f.root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for _ in range(2)]
        result=[]
        for call in p:
            stdout,stderr=call.communicate(timeout=30)
            self.assertEqual(call.returncode,0,stderr)
            result.append(json.loads(stdout))
        self.assertEqual({x['duplicate'] for x in result},{False,True})
        self.assertEqual(result[0]['lane']['job'],result[1]['lane']['job'])
        self.assertEqual(self.childq('SELECT epoch FROM meta'),[(2,)])
        self.assertEqual(self.projectq('SELECT count(*) FROM reexaminations'),[(1,)])


if __name__=='__main__': unittest.main()
