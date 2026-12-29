import base64,json,os,signal,subprocess,sys,tempfile,unittest
from pathlib import Path

SOURCE=Path(__file__).resolve().parents[1]


class UnifiedProject(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory();self.addCleanup(scratch.cleanup)
        self.root=Path(scratch.name);self.repo=self.root/'repo';self.repo.mkdir();self.state=self.root/'program'
        for path in ('alpha.py','beta.py'):
            (self.repo/path).write_bytes(b'def value(): return 1\n')
        self.git('init','-q');self.git('add','-A');self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','baseline')
        self.pin=self.git('rev-parse','HEAD')
        self.call('init','--repo',self.repo)
        self.call('add','--id','alpha','--brief','Independent alpha behavior')
        self.call('add','--id','beta','--brief','Independent beta behavior')

    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.repo),*map(str,args)],text=True).strip()

    def argv(self,op,*args):
        return [sys.executable,'-B',str(SOURCE/'cpc.py'),'autonomy-project',op,'--state',str(self.state),*map(str,args)]

    def call(self,op,*args,rc=0):
        done=subprocess.run(self.argv(op,*args),cwd=self.root,capture_output=True,text=True,timeout=30)
        self.assertEqual(done.returncode,rc,done.stderr)
        return json.loads(done.stdout.splitlines()[-1]) if done.stdout else done.stderr

    def once(self):
        return {v['id']:v for v in self.call('run','--once')['requirements']}

    def result(self,lane,role,state,output):
        folder=self.state/'lanes'/lane/'exchange'/role
        job=json.loads((folder/'in'/(state['job']+'.json')).read_bytes())
        body={k:job[k] for k in ('job_id','role','revision','epoch')} | dict(schema='cpc.autonomy-result.v1',result=output(job))
        (folder/'out'/(state['job']+'.json')).write_text(json.dumps(body),encoding='utf8')

    def plan(self,path):
        return dict(modules=[dict(id='module',paths=[path],responsibility='Fixture function')],links=[],
                    tasks=[dict(id='change-constant',module='module',description='Change this reviewed constant',paths=[path],depends_on=[])],unknowns=[])

    def plan_pair(self,path_b='beta.py'):
        lanes=self.once()
        self.result('alpha','planner',lanes['alpha'],lambda j:self.plan('alpha.py'))
        self.result('beta','planner',lanes['beta'],lambda j:self.plan(path_b))
        return self.once()

    @staticmethod
    def review(job,path,decision):
        return dict(decision=decision,plan_id=job['payload']['plan_id'],facts=[dict(path=path,line=1,message='Pinned fixture evidence')],unknowns=[],reason='Independent role protocol test')

    @staticmethod
    def candidate(job,path,value):
        return dict(candidate_commit=job['payload']['candidate_commit'],candidate_tree=job['payload']['candidate_tree'],
                    files=[dict(path=path,content_b64=base64.b64encode(f'def value(): return {value}\n'.encode()).decode())], summary='Controlled candidate payload')

    @staticmethod
    def independent(job):
        return dict(decision='pass',candidate_commit=job['payload']['candidate_commit'],candidate_tree=job['payload']['candidate_tree'],
                    evidence_id='simulated-role-gate-only',checks=[dict(id='protocol-test-not-business-test',passed=True)],summary='Fixture only: receipt scope bound')

    def test_two_pending_and_idempotent_intake(self):
        duplicate=self.call('add','--id','alpha','--brief','Independent alpha behavior')
        self.assertTrue(duplicate['duplicate'])
        self.assertIn('different immutable text',self.call('add','--id','alpha','--brief','changed',rc=2))
        state=self.once()
        self.assertEqual({v['phase'] for v in state.values()},{'planner'})
        self.assertNotEqual(state['alpha']['job'],state['beta']['job'])
        self.assertEqual(self.call('status')['active'],2)
        self.assertEqual(self.once(),state)

    @unittest.skipUnless(os.name=='posix','real POSIX process interrupt regression')
    def test_real_restart_keeps_existing_jobs(self):
        proc=subprocess.Popen(self.argv('run','--timeout','25','--poll','.2'),cwd=self.root,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            initial=json.loads(proc.stdout.readline())
            proc.send_signal(signal.SIGINT);proc.communicate(timeout=10)
            self.assertEqual(proc.returncode,130)
        finally:
            if proc.poll() is None:
                proc.kill();proc.communicate(timeout=10)
        resumed=self.call('run','--once')
        self.assertEqual(initial,resumed)
        self.assertEqual(len(list((self.state/'lanes'/'alpha'/'exchange'/'planner'/'in').glob('*.json'))),1)
        self.assertEqual(len(list((self.state/'lanes'/'beta'/'exchange'/'planner'/'in').glob('*.json'))),1)

    def test_blocked_lane_does_not_block_peer_protocol(self):
        lanes=self.plan_pair()
        self.result('alpha','reviewer',lanes['alpha'],lambda j:self.review(j,'alpha.py','block'))
        self.result('beta','reviewer',lanes['beta'],lambda j:self.review(j,'beta.py','accept'))
        lanes=self.once()
        self.assertEqual((lanes['alpha']['phase'],lanes['beta']['phase']),('blocked','implementer'))
        self.result('beta','implementer',lanes['beta'],lambda j:self.candidate(j,'beta.py',3))
        lanes=self.once()
        self.assertEqual((lanes['alpha']['phase'],lanes['beta']['phase']),('blocked','examiner'))
        self.result('beta','examiner',lanes['beta'],self.independent)
        lanes=self.once()
        self.assertEqual((lanes['alpha']['phase'],lanes['beta']['phase']),('blocked','accepted'))
        self.assertEqual(self.git('rev-parse',lanes['beta']['candidate_commit']+'^'),self.pin)
        self.assertEqual(self.git('status','--porcelain'),'')

    def test_conflicting_candidates_stay_explicitly_separate(self):
        # Different requirements deliberately propose different edits to the same path.
        lanes=self.plan_pair('alpha.py')
        for n in ('alpha','beta'):
            self.result(n,'reviewer',lanes[n],lambda j:self.review(j,'alpha.py','accept'))
        lanes=self.once()
        for n,number in (('alpha',5),('beta',9)):
            self.result(n,'implementer',lanes[n],lambda j,v=number:self.candidate(j,'alpha.py',v))
        lanes=self.once()
        for n in ('alpha','beta'):self.result(n,'examiner',lanes[n],self.independent)
        lanes=self.once()
        self.assertListEqual([lanes[n]['phase'] for n in ('alpha','beta')],['accepted','accepted'])
        self.assertFalse(self.call('status')['candidate_merge_supported'])
        self.assertEqual(self.call('status')['known_scope_overlaps'],[dict(lanes=['alpha','beta'],reviewed_overlap=['alpha.py'],divergent_candidate_paths=['alpha.py'],automatic_merge=False)])
        self.assertNotEqual(lanes['alpha']['candidate_tree'],lanes['beta']['candidate_tree'])
        for n in ('alpha','beta'):
            self.assertEqual(self.git('rev-parse',lanes[n]['candidate_commit']+'^'),self.pin)
            view=json.loads((Path(lanes[n]['snapshot'])/'manifest.json').read_bytes())
            self.assertEqual(view['tree'],lanes[n]['candidate_tree'])
        self.assertEqual(self.git('rev-parse','HEAD'),self.pin)
        self.assertEqual(self.git('status','--porcelain'),'')


    def test_partial_child_state_is_quarantined_without_blocking_peer(self):
        (self.state/'lanes'/'alpha').mkdir()
        lanes=self.once()
        self.assertEqual((lanes['alpha']['phase'],lanes['beta']['phase']),('quarantined','planner'))
        self.assertTrue((self.state/'lanes'/'alpha').is_dir())
        self.assertFalse((self.state/'lanes'/'alpha'/'autonomy.sqlite').exists())

    def test_planner_block_schema_is_advertised_and_exposed(self):
        lanes=self.once()
        def blocked(job):
            rules=job['payload']['planner_outcomes']
            self.assertEqual(rules['blocked']['required_fields'],['decision','reason_code','explanation'])
            self.assertFalse(rules['either_outcome_grants_authority'])
            return dict(decision='blocked',reason_code='unsupported_scope',explanation='No legal scoped path')
        self.result('alpha','planner',lanes['alpha'],blocked)
        end=self.once()
        self.assertEqual(end['alpha']['planner_block']['reason_code'],'unsupported_scope')
        self.assertEqual(end['alpha']['job'],lanes['alpha']['job'])
        self.assertEqual(end['beta']['job'],lanes['beta']['job'])
        status=self.call('status')
        self.assertIsNone(status['integrated_candidate'])
        self.assertFalse(status['project_release_ready'])
        by_id={v['id']:v for v in status['requirements']}
        self.assertEqual(by_id['alpha']['next_action'],'review_scope')
        self.assertEqual(by_id['alpha']['message'],'No legal scoped path')
        self.assertEqual(by_id['beta']['next_action'],'dispatch_unbound')
