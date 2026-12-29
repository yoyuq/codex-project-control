from contextlib import closing
import json,sqlite3,subprocess,sys,tempfile,unittest
from pathlib import Path
import test_autonomy_project as previous
from roadmap.implementation_handoff import gitstr
from roadmap.portable_exchange import build_candidate
from roadmap.requirement_intake import sha


class Selective(previous.UnifiedProject):
    test_two_pending_and_idempotent_intake=None
    test_real_restart_keeps_existing_jobs=None
    test_blocked_lane_does_not_block_peer_protocol=None
    test_conflicting_candidates_stay_explicitly_separate=None
    test_partial_child_state_is_quarantined_without_blocking_peer=None
    test_planner_block_schema_is_advertised_and_exposed=None

    def setUp(self):
        scratch=tempfile.TemporaryDirectory();self.addCleanup(scratch.cleanup)
        self.root=Path(scratch.name);self.repo=self.root/'repo';self.repo.mkdir();self.state=self.root/'program'
        for name in ('alpha.py','beta.py','gamma.py'):
            (self.repo/name).write_bytes(b'def value(): return 1\n')
        (self.repo/'wire.py').write_bytes(b'def encode(value):\n    return {"old": value}\n')
        self.git('init','-q');self.git('add','-A');self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','baseline')
        self.pin=self.git('rev-parse','HEAD');self.tree=self.git('rev-parse','HEAD^{tree}')
        self.call('init','--repo',self.repo)
        for lane in ('alpha','beta','gamma'):
            self.call('add','--id',lane,'--brief','Independent fixture requirement '+lane)

    def fixture(self):
        lanes=self.once()
        for lane in lanes:self.result(lane,'planner',lanes[lane],lambda j,n=lane:self.plan(n+'.py'))
        lanes=self.once()
        for lane in lanes:self.result(lane,'reviewer',lanes[lane],lambda j,n=lane:self.review(j,n+'.py','accept'))
        lanes=self.once()
        built=build_candidate(self.repo,self.root,dict(source_commit=self.pin,source_tree=self.tree,proposed_path='wire.py'),
                              b'def encode(value):\n    return {"new": value}\n')
        new=built['commit']
        def anchor(commit,path,line):
            return dict(path=path,blob=gitstr(self.repo,'rev-parse',commit+':'+path),first_line=line,last_line=line)
        def proof(lane,contracts,path,line):
            db=self.state/'lanes'/lane/'autonomy.sqlite'
            with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c, c:
                s=json.loads(c.execute('SELECT body FROM pipeline WHERE id=1').fetchone()[0])
            return dict(lane=lane,job_id=lanes[lane]['job'],plan_id=s['plan_id'],review_id=sha(s['review']),
                        closure='closed',contracts=contracts,reads=[anchor(self.pin,path,line)])
        event=dict(schema='cpc.project-change.v1',base_commit=self.pin,base_tree=self.tree,new_commit=new,new_tree=built['tree'],
                   contracts=[dict(id='wire-output',old_version='v1',new_version='v2',anchors=[
                      dict(before=anchor(self.pin,'wire.py',2),after=anchor(new,'wire.py',2))])],
                   reviews=[proof('alpha',['wire-output'],'wire.py',2),proof('beta',[],'beta.py',1)])
        return lanes,event

    def change(self,event,rc=0,authorized=True):
        p=self.root/'change.json';p.write_text(json.dumps(event),encoding='utf8')
        return self.call('change','--evidence',p,*(['--accept-local-supervisor'] if authorized else []),rc=rc)

    def test_reviewed_behavior_changes_only_bound_lane_and_rejects_late(self):
        initial,event=self.fixture()
        result=self.change(event)
        self.assertEqual({r['lane']:r['disposition'] for r in result['outcomes']},
                         {'alpha':'reissued','beta':'preserved','gamma':'hold'})
        self.assertTrue(self.change(event)['duplicate'])
        self.result('alpha','implementer',initial['alpha'],lambda j:self.candidate(j,'alpha.py',9))
        self.result('gamma','implementer',initial['gamma'],lambda j:self.candidate(j,'gamma.py',9))
        self.result('beta','implementer',initial['beta'],lambda j:self.candidate(j,'beta.py',7))
        direct=subprocess.run([sys.executable,'-B',str(previous.SOURCE/'cpc.py'),'autonomy-tick',
                               '--state',str(self.state/'lanes'/'alpha')],cwd=self.root,capture_output=True,text=True)
        self.assertEqual(direct.returncode,2,direct.stderr)
        self.assertIn('project-owned lane',direct.stderr)
        lanes=self.once()
        self.assertEqual((lanes['alpha']['phase'],lanes['beta']['phase'],lanes['gamma']['phase']),
                         ('planner','examiner','impact_hold'))
        self.assertNotEqual(lanes['alpha']['job'],initial['alpha']['job'])
        self.assertEqual(lanes['alpha']['lane_base_commit'],event['new_commit'])
        self.assertEqual(lanes['gamma']['job'],initial['gamma']['job'])
        self.assertEqual(lanes['beta']['lane_base_commit'],self.pin)
        with closing(sqlite3.connect(self.state/'project.sqlite')) as c, c:
            journal=[json.loads(v[0]) for v in c.execute("SELECT body FROM journal WHERE event='late_contract_receipt_rejected'")]
            self.assertEqual({x['job'] for x in journal},{initial['alpha']['job'],initial['gamma']['job']})
            self.assertTrue(all(len(x['digest'])==64 for x in journal))
        for name in ('alpha','gamma'):
            with closing(sqlite3.connect(self.state/'lanes'/name/'autonomy.sqlite')) as c, c:
                row=c.execute('SELECT status,result FROM jobs WHERE job=?',(initial[name]['job'],)).fetchone()
                self.assertEqual(row,('retired',None))
        with closing(sqlite3.connect(self.state/'lanes'/'beta'/'autonomy.sqlite')) as c, c:
            self.assertEqual(c.execute('SELECT status FROM jobs WHERE job=?',(initial['beta']['job'],)).fetchone()[0],'accepted')
        replay=self.once()
        self.assertEqual(replay,lanes)
        self.assertEqual(self.git('rev-parse','HEAD'),self.pin)
        self.assertEqual(self.git('status','--porcelain'),'')

    def test_permission_anchor_and_stale_review_are_fail_closed(self):
        initial,event=self.fixture()
        self.assertIn('supervisor',self.change(event,rc=2,authorized=False))
        bad=json.loads(json.dumps(event));bad['contracts'][0]['anchors'][0]['before']['blob']='a'*40
        self.assertIn('anchor',self.change(bad,rc=2))
        bad=json.loads(json.dumps(event));bad['reviews'][0]['job_id']='a'*64
        self.assertIn('not bound',self.change(bad,rc=2))
        self.assertEqual(initial,self.once())
        with closing(sqlite3.connect(self.state/'project.sqlite')) as c, c:
            self.assertEqual(c.execute('SELECT count(*) FROM changes').fetchone()[0],0)

    def test_hold_resolution_replans_with_new_job_never_preserves_old(self):
        initial,event=self.fixture();out=self.change(event);self.once()
        proof=dict(schema='cpc.project-hold-resolution.v1',lane='gamma',held_job=initial['gamma']['job'],
                   change_id=out['change_id'],target_commit=event['new_commit'],target_tree=event['new_tree'],
                   reviewer='separate-review-role',decision='new_planning_only',reason='Independent inspection requests a new plan')
        path=self.root/'held-resolution.json'
        path.write_text(json.dumps(proof | dict(held_job='a'*64)))
        self.assertIn('does not bind',self.call('resolve-hold','--evidence',path,'--accept-local-supervisor',rc=2))
        self.assertEqual(self.once()['gamma']['phase'],'impact_hold')
        path.write_text(json.dumps(proof))
        first=self.call('resolve-hold','--evidence',path,'--accept-local-supervisor')
        self.assertEqual(first['phase'],'queued')
        self.assertTrue(self.call('resolve-hold','--evidence',path,'--accept-local-supervisor')['duplicate'])
        self.result('gamma','implementer',initial['gamma'],lambda j:self.candidate(j,'gamma.py',9))
        newest=self.once()['gamma']
        self.assertEqual(newest['phase'],'planner');self.assertNotEqual(newest['job'],initial['gamma']['job'])
        self.assertEqual(newest['lane_base_commit'],event['new_commit'])
        self.assertTrue(newest['impact']['preservation_not_claimed'])
