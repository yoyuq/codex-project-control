"""Public CLI tests for durable observed host metadata, not native dispatch."""
import hashlib
import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import subprocess
import sys
import tempfile
import unittest

CPC=Path(__file__).resolve().parents[1]/'cpc.py'


class HostLedger(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo=self.root/'repo';self.repo.mkdir()
        (self.repo/'alpha.py').write_text('def a(): return 1\n')
        (self.repo/'beta.py').write_text('def b(): return 2\n')
        self.git('init','-q','--template=');self.git('config','--local','core.autocrlf','false');self.git('add','-A')
        self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','base')
        self.pin=self.git('rev-parse','HEAD')
        self.state=self.root/'state'

    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.repo),*args],text=True,env=dict(os.environ,GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull)).strip()

    def argv(self,cmd,op,*args,state=None):
        return [sys.executable,'-B',str(CPC),cmd,op,'--state',str(state or self.state),*map(str,args)]

    def run_cli(self,*args,rc=0,state=None):
        done=subprocess.run(self.argv(*args,state=state),cwd=self.root,capture_output=True,timeout=30)
        self.assertEqual(done.returncode,rc,(done.stdout,done.stderr))
        if rc:
            self.assertEqual(done.stdout,b'');return done.stderr.decode('utf-8','replace')
        return json.loads(done.stdout.splitlines()[-1])

    def proj(self,op,*args,**kw):return self.run_cli('autonomy-project',op,*args,**kw)
    def host(self,op,*args,**kw):return self.run_cli('autonomy-host',op,*args,**kw)
    def state_hash(self):return hashlib.sha256((self.state/'project.sqlite').read_bytes()).hexdigest()

    def init(self):
        self.proj('init','--repo',self.repo)
        self.proj('add','--id','alpha','--brief','Alpha requirement')
        self.proj('add','--id','beta','--brief','Beta requirement')
        st=self.host('status')
        self.assertEqual([x['action'] for x in st['lanes']],['controller_reconcile']*2)
        self.proj('run','--once')
        return self.statuses()

    def statuses(self):return {x['lane']:x for x in self.host('status')['lanes']}
    def idargs(self,v):
        j=v['job'];args=['--job',j['job_id'],'--role',j['role'],'--revision',j['revision'],'--epoch',str(j['epoch'])]
        if v['lane']:args+=['--lane',v['lane']]
        return args

    def bind(self,v,session,*,host='native-codex',trusted=True,**kw):
        return self.host('bind',*self.idargs(v),'--host',host,'--session',session,
                         *(['--accept-local-supervisor'] if trusted else []),**kw)

    def observe(self,v,b,s,seq,*,note=None,**kw):
        if note is None:note='Observed state in scripted fixture'
        return self.host('observe',*self.idargs(v),'--binding-id',b['binding_id'],
                         '--expected-seq',str(seq),'--observed-state',s,'--note',note,
                         '--accept-local-supervisor',**kw)

    def receipt(self,v,body=None):
        j=v['job'];result=body or dict(decision='blocked',reason_code='missing_evidence',explanation='Actual fixture blocker')
        Path(v['receipt_path']).write_text(json.dumps(dict(schema='cpc.autonomy-result.v1',result=result,
                       **{k:j[k] for k in ('job_id','role','revision','epoch')})))

    def test_read_only_status_restart_binding_approval_and_peer(self):
        views=self.init();a,b=views['alpha'],views['beta'];before=self.state_hash()
        self.assertEqual(a['action'],'dispatch_unbound')
        self.assertEqual(self.state_hash(),before)
        self.assertIn('explicit trusted',self.bind(a,'a-host',trusted=False,rc=2))
        self.assertEqual(self.state_hash(),before)
        ba=self.bind(a,'a-host')['metadata'];bb=self.bind(b,'b-host')['metadata']
        self.assertFalse(ba['duplicate']);self.assertEqual(ba['seq'],0)
        self.assertEqual(self.statuses()['alpha']['action'],'reconcile_host_before_send')
        self.assertTrue(self.bind(a,'a-host')['metadata']['duplicate'])
        self.assertIn('different session',self.bind(a,'new-host',rc=2))
        self.observe(a,ba,'running',0)
        self.observe(a,ba,'approval_wait',1,note='Native control must be handled in its own host')
        self.assertEqual(self.statuses()['alpha']['action'],'wait_for_host_approval')
        self.assertEqual(self.statuses()['beta']['action'],'reconcile_host_before_send')
        # Repeating an exact observation after process restart is idempotent.
        self.assertTrue(self.observe(a,ba,'approval_wait',1,note='Native control must be handled in its own host')['metadata']['duplicate'])
        self.assertIn('sequence changed',self.observe(a,ba,'failed',0,rc=2))
        self.assertFalse(self.host('status')['approval_authorized'])
        self.observe(b,bb,'finished',0)
        self.assertEqual(self.statuses()['beta']['action'],'recover_missing_receipt')
        self.receipt(b)
        self.assertEqual(self.statuses()['beta']['action'],'verify_receipt')
        self.proj('run','--once')
        s=self.statuses();self.assertEqual(s['alpha']['action'],'wait_for_host_approval')
        self.assertEqual((s['beta']['phase'],s['beta']['action']),('blocked','no_active_actor'))
        hist=self.host('history','--job',a['job']['job_id'])
        self.assertEqual([e['host_state'] for e in hist['observations']],['bound','running','approval_wait'])
        self.assertEqual(self.git('rev-parse','HEAD'),self.pin);self.assertEqual(self.git('status','--porcelain'),'')

    def test_duplicate_concurrent_binding_and_same_session_rejected(self):
        views=self.init();a,b=views['alpha'],views['beta']
        args=lambda session:self.argv('autonomy-host','bind',*self.idargs(a),'--host','native-codex',
                                   '--session',session,'--accept-local-supervisor')
        workers=[subprocess.Popen(args(s),stdout=subprocess.PIPE,stderr=subprocess.PIPE) for s in ('one','two')]
        results=[p.communicate(timeout=30) for p in workers]
        self.assertEqual(sorted(p.returncode for p in workers),[0,2],results)
        binding=self.statuses()['alpha']['binding'];self.assertFalse(binding is None)
        self.assertIn('still assigned',self.bind(b,binding['session'],rc=2))
        self.assertEqual(len(self.host('history','--job',a['job']['job_id'])['observations']),1)

    def test_interruption_recovery_old_job_cannot_be_reactivated(self):
        a=self.init()['alpha'];ba=self.bind(a,'a-host')['metadata'];self.observe(a,ba,'failed',0)
        self.assertEqual(self.statuses()['alpha']['action'],'inspect_failure_before_interrupt')
        self.assertIn('terminal host observations',self.observe(a,ba,'running',1,rc=2))
        j=a['job'];self.proj('interrupt','--lane','alpha','--job',j['job_id'],'--role',j['role'],
                         '--epoch',j['epoch'],'--reason','Trusted host failure without receipt','--accept-local-supervisor')
        new=self.statuses()['alpha'];self.assertNotEqual(j['job_id'],new['job']['job_id'])
        self.assertEqual(new['job']['epoch'],j['epoch']+1);self.assertIsNone(new['binding'])
        self.assertIn('not the exact',self.bind(a,'fresh',rc=2))
        self.assertIn('not the exact',self.observe(a,ba,'failed',1,rc=2))
        self.receipt(a) # stale artifact exists, not current queue
        self.assertEqual(self.statuses()['alpha']['action'],'dispatch_unbound')
        nb=self.bind(new,'a-new-host')['metadata'];self.assertNotEqual(nb['binding_id'],ba['binding_id'])
        self.assertEqual(self.host('history','--job',j['job_id'])['binding']['host_state'],'failed')
        self.proj('run','--once')
        self.assertEqual(self.statuses()['alpha']['job'],new['job'])

    def test_unterminated_old_session_and_project_child_guard(self):
        a=self.init()['alpha'];ba=self.bind(a,'a-host')['metadata'];self.observe(a,ba,'running',0)
        j=a['job'];args=['--lane','alpha','--job',j['job_id'],'--role',j['role'],
                         '--epoch',j['epoch'],'--reason','Unreachable session','--accept-local-supervisor']
        self.assertIn('not been observed terminated',self.proj('interrupt',*args,rc=2))
        self.observe(a,ba,'approval_wait',1)
        self.assertIn('not been observed terminated',self.proj('interrupt',*args,rc=2))
        self.assertEqual(self.statuses()['alpha']['job'],j)
        # Even a newly appeared result cannot skip the observed wait. Only a
        # trusted observation that the original host is no longer waiting releases it.
        self.receipt(a);self.assertTrue(self.statuses()['alpha']['receipt_present'])
        self.proj('run','--once');self.assertEqual(self.statuses()['alpha']['action'],'wait_for_host_approval')
        self.assertIn('owning project state',self.host('status',state=self.state/'lanes'/'alpha',rc=2))
        self.assertIn('brief observed fact',self.observe(a,ba,'running',2,note='',rc=2))
        self.observe(a,ba,'running',2);self.observe(a,ba,'finished',3)
        self.proj('run','--once');self.assertEqual(self.statuses()['alpha']['phase'],'blocked')

    def test_receipt_or_invalid_card_never_authorizes_new_dispatch(self):
        a=self.init()['alpha'];card=Path(a['card_path']);original=card.read_bytes();card.unlink()
        self.assertEqual(self.statuses()['alpha']['action'],'controller_publish_card')
        self.assertIn('not ready',self.bind(a,'host',rc=2))
        self.proj('run','--once');self.assertEqual(card.read_bytes(),original)
        card.write_bytes(b'tampered')
        self.assertEqual(self.statuses()['alpha']['action'],'inspect_controller_card')
        self.assertIn('not ready',self.bind(a,'host',rc=2))
        card.write_bytes(original);Path(a['receipt_path']).write_bytes(b'not valid JSON')
        self.assertEqual(self.statuses()['alpha']['action'],'verify_receipt')
        self.assertIn('not ready',self.bind(a,'host',rc=2))
        self.assertFalse(self.host('status')['grants_candidate_acceptance'])
        self.proj('run','--once')
        self.assertEqual(self.statuses()['alpha']['phase'],'quarantined')

    def test_role_separation_and_wrong_current_identity(self):
        a=self.init()['alpha'];ba=self.bind(a,'same-host')['metadata'];self.observe(a,ba,'finished',0)
        plan=dict(modules=[dict(id='alpha',paths=['alpha.py'],responsibility='Alpha')],links=[],unknowns=[],
                  tasks=[dict(id='change',module='alpha',description='Change alpha',paths=['alpha.py'],depends_on=[])])
        self.receipt(a,plan);self.proj('run','--once');review=self.statuses()['alpha']
        self.assertEqual(review['job']['role'],'reviewer')
        self.assertIn('different role',self.bind(review,'same-host',rc=2))
        bad=review|{'job':review['job']|dict(epoch=999)}
        self.assertIn('not the exact',self.bind(bad,'fresh',rc=2))
        self.assertIn('bounded opaque labels',self.bind(review,'https://example.com?secret=1',rc=2))
        self.assertIsNotNone(self.bind(review,'review-host')['metadata'])

    def test_project_snapshot_gap_does_not_offer_stale_card(self):
        a=self.init()['alpha']
        # Simulate a crash after a normal child commit but before project row
        # reconciliation. This fixture only changes a test DB; host status does not repair it.
        with closing(sqlite3.connect(self.state/'project.sqlite')) as conn, conn:
            raw=conn.execute("SELECT body FROM lanes WHERE id='alpha'").fetchone()[0]
            view=json.loads(raw);view['job']='a'*64
            conn.execute("UPDATE lanes SET body=? WHERE id='alpha'",(json.dumps(view),))
        got=self.statuses()['alpha'];self.assertEqual(got['action'],'controller_reconcile');self.assertIsNone(got['job'])
        self.assertIn('not the exact',self.bind(a,'host',rc=2))

    def test_standalone_public_cli(self):
        p=subprocess.run([sys.executable,'-B',str(CPC),'autonomy-start','--state',str(self.state),
                          '--repo',str(self.repo),'--brief','standalone'],capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        a=self.host('status')['lanes'][0];self.assertIsNone(a['lane'])
        before=hashlib.sha256((self.state/'autonomy.sqlite').read_bytes()).hexdigest()
        self.host('history','--job',a['job']['job_id'])
        self.assertEqual(hashlib.sha256((self.state/'autonomy.sqlite').read_bytes()).hexdigest(),before)
        ba=self.bind(a,'standalone-session')['metadata'];self.observe(a,ba,'approval_wait',0)
        self.assertEqual(self.host('status')['lanes'][0]['action'],'wait_for_host_approval')
        intr=subprocess.run([sys.executable,'-B',str(CPC),'autonomy-interrupt','--state',str(self.state),
                   '--expected-job',a['job']['job_id'],'--reason','Try to bypass wait'],capture_output=True)
        self.assertEqual(intr.returncode,2,intr.stderr)
        self.receipt(a)
        self.assertEqual(self.host('status')['lanes'][0]['action'],'wait_for_host_approval')
        p=subprocess.run([sys.executable,'-B',str(CPC),'autonomy-tick','--state',str(self.state)],capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr);self.assertEqual(json.loads(p.stdout)['phase'],'planner')
        self.observe(a,ba,'running',1);self.observe(a,ba,'finished',2)
        self.assertEqual(self.host('status')['lanes'][0]['action'],'verify_receipt')
        p=subprocess.run([sys.executable,'-B',str(CPC),'autonomy-tick','--state',str(self.state)],capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(self.host('status')['lanes'][0]['phase'],'blocked')


    def test_checkout_drift_refuses_bind_but_retains_readable_status(self):
        a=self.init()['alpha']
        self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','--allow-empty','-qm','new head')
        st=self.statuses()['alpha'];self.assertTrue(st['checkout_drift']);self.assertEqual(st['action'],'inspect_checkout_drift')
        self.assertIn('frozen checkout',self.bind(a,'host',rc=2))

    def test_child_ledger_missing_does_not_stop_peer_observation(self):
        s=self.init();a,b=s['alpha'],s['beta'];db=self.state/'lanes'/'alpha'/'autonomy.sqlite';db.rename(db.with_suffix('.held'))
        view=self.statuses();self.assertEqual(view['alpha']['action'],'controller_reconcile')
        self.assertEqual(view['beta']['action'],'dispatch_unbound')
        self.assertIsNotNone(self.bind(b,'beta-session')['metadata'])
        self.assertIn('not the exact',self.bind(a,'alpha-session',rc=2))

    def test_selective_change_cannot_retire_waiting_or_running_host(self):
        import test_autonomy_selective as sf
        f=sf.Selective();f.setUp();self.addCleanup(f.doCleanups)
        self.root,self.repo,self.state=f.root,f.repo,f.state
        initial,event=f.fixture();v=self.statuses();a,b,g=v['alpha'],v['beta'],v['gamma']
        ba=self.bind(a,'alpha-session')['metadata'];self.observe(a,ba,'approval_wait',0)
        bb=self.bind(b,'beta-session')['metadata'];self.observe(b,bb,'running',0)
        bg=self.bind(g,'gamma-session')['metadata'];self.observe(g,bg,'running',0)
        # alpha is directly impacted; gamma would be retired into hold. Beta
        # is independently preserved by original closed-set contract evidence.
        self.assertIn('not been observed terminated',f.change(event,rc=2))
        self.assertEqual(self.statuses()['alpha']['job'],a['job'])
        self.observe(a,ba,'failed',1,note='Scripted old session terminated')
        self.assertIn('not been observed terminated',f.change(event,rc=2))
        self.assertEqual(self.statuses()['gamma']['job'],g['job'])
        self.observe(g,bg,'failed',1)
        result=f.change(event);self.assertEqual({r['lane']:r['disposition'] for r in result['outcomes']},
                {'alpha':'reissued','beta':'preserved','gamma':'hold'})
        f.once();fresh=self.statuses()
        self.assertNotEqual(fresh['alpha']['job'],a['job']);self.assertIsNone(fresh['alpha']['binding'])
        self.assertEqual(fresh['beta']['binding']['binding_id'],bb['binding_id'])
        self.assertEqual(fresh['gamma']['phase'],'impact_hold')
        self.assertFalse(fresh['alpha'].get('checkout_drift',False))
        self.assertIsNotNone(self.bind(fresh['alpha'],'alpha-fresh-session')['metadata'])


    def test_consumed_old_runner_can_replan_after_impact_hold(self):
        import test_autonomy_selective as sf
        f=sf.Selective();f.setUp();self.addCleanup(f.doCleanups)
        self.root,self.repo,self.state=f.root,f.repo,f.state
        initial,event=f.fixture();g=self.statuses()['gamma']
        self.receipt(g,f.candidate(json.loads(Path(g['card_path']).read_bytes()),'gamma.py',8));f.once()
        exam=self.statuses()['gamma'];binding=self.bind(exam,'gamma-exam')['metadata'];self.observe(exam,binding,'running',0)
        self.receipt(exam,f.independent(json.loads(Path(exam['card_path']).read_bytes())));f.once()
        self.assertEqual(self.statuses()['gamma']['phase'],'accepted')
        outcome=f.change(event);f.once();self.assertEqual(self.statuses()['gamma']['phase'],'impact_hold')
        proof=dict(schema='cpc.project-hold-resolution.v1',lane='gamma',held_job=exam['job']['job_id'],
                   change_id=outcome['change_id'],target_commit=event['new_commit'],target_tree=event['new_tree'],
                   reviewer='separate-review-role',decision='new_planning_only',reason='New review requests fresh planning')
        path=self.root/'held.json';path.write_text(json.dumps(proof))
        self.assertEqual(f.call('resolve-hold','--evidence',path,'--accept-local-supervisor')['phase'],'queued')
        f.once();fresh=self.statuses()['gamma'];self.assertEqual(fresh['job']['role'],'planner')
        self.assertNotEqual(fresh['job'],exam['job'])

    def test_observation_sequence_over_128_keeps_terminal_recovery_path(self):
        from roadmap import autonomy_host as module
        from types import SimpleNamespace
        a=self.init()['alpha'];binding=self.bind(a,'long-running')['metadata'];v=self.statuses()['alpha']
        with closing(sqlite3.connect(self.state/'project.sqlite')) as conn, conn:
            for seq in range(130):
                arg=SimpleNamespace(lane='alpha',job=a['job']['job_id'],role=a['job']['role'],
                     revision=a['job']['revision'],epoch=a['job']['epoch'],binding_id=binding['binding_id'],
                     expected_seq=seq,observed_state='running',note=f'Scripted observation {seq}')
                v['binding']=module.observe(conn,[v],arg,True)
        self.assertEqual(self.statuses()['alpha']['binding']['seq'],130)
        terminal=self.observe(a,binding,'failed',130)['metadata'];self.assertEqual(terminal['seq'],131)
        self.assertEqual(self.statuses()['alpha']['action'],'inspect_failure_before_interrupt')
