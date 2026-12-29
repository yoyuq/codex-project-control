"""CLI fixture tests, not external business acceptance."""
import copy
import json
from pathlib import Path
from contextlib import closing
import sqlite3

import test_autonomy_selective as selective
from roadmap.requirement_intake import sha


class ComposeCLI(selective.Selective):
    test_reviewed_behavior_changes_only_bound_lane_and_rejects_late = None
    test_permission_anchor_and_stale_review_are_fail_closed = None

    def phase_lanes(self, lanes):
        return {name:(name if not state.get('generation') else f"{name}.g{state['generation']}",
                      state) for name,state in lanes.items()}

    def accept_pending(self, lanes, names):
        for name,(folder,s) in self.phase_lanes(lanes).items():
            if name in names:
                self.result(folder,'implementer',s,lambda j,n=name:self.candidate(j,n+'.py',7))
        lanes=self.once()
        for name,(folder,s) in self.phase_lanes(lanes).items():
            if name in names:
                self.result(folder,'examiner',s,self.independent)
        lanes=self.once()
        self.assertTrue(all(lanes[n]['phase']=='accepted' for n in names))
        return lanes

    def finish(self, issued, *, examiner='integrated-qa', rc=0, authorized=True):
        card=issued['card']
        verdict={k:card[k] for k in ('candidate_commit','candidate_tree','composition_id','artifact_id')}
        verdict.update(schema='cpc.project-integration-verdict.v1',decision='pass',examiner=examiner,
                       evidence_id='fixture-integration-only',checks=[dict(id='fixture-composition-check',passed=True)])
        response=dict(schema='cpc.project-integration-response.v1',job_id=card['job_id'],verdict=verdict)
        p=self.root/'verdict.json';p.write_text(json.dumps(response))
        return self.call('finalize','--verdict',p,'--observed-examiner',examiner,
                         *(['--accept-local-supervisor'] if authorized else []),rc=rc)

    def test_mixed_base_real_cli_with_project_change_and_distinct_final_gate(self):
        initial,event=self.fixture()
        accepted=self.accept_pending(initial,{'alpha','beta','gamma'})
        old_card=self.call('compose')
        self.assertEqual(old_card['phase'],'awaiting_integration_exam')
        for proof in event['reviews']:
            proof['job_id']=accepted[proof['lane']]['job']
        gamma=copy.deepcopy(event['reviews'][1])
        gamma.update(lane='gamma',job_id=accepted['gamma']['job'])
        gamma['reads'][0].update(path='gamma.py',blob=self.git('rev-parse',self.pin+':gamma.py'))
        # Gamma plans differ by path: obtain the independently sealed review digest.
        with closing(sqlite3.connect(self.state/'lanes/gamma/autonomy.sqlite')) as conn, conn:
            candidate=json.loads(conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()[0])
        gamma.update(plan_id=candidate['plan_id'],review_id=sha(candidate['review']))
        event['reviews'].append(gamma)
        change=self.change(event)
        self.assertEqual({v['lane']:v['disposition'] for v in change['outcomes']},
                         dict(alpha='reissued',beta='preserved',gamma='preserved'))
        self.assertIsNone(self.call('status')['integrated_candidate'])
        self.call('compose',rc=2)
        lanes=self.once()
        new_state=lanes['alpha']
        self.result('alpha.g1','planner',new_state,lambda j:self.plan('alpha.py'))
        lanes=self.once()
        self.result('alpha.g1','reviewer',lanes['alpha'],lambda j:self.review(j,'alpha.py','accept'))
        lanes=self.accept_pending(self.once(),{'alpha'})
        issued=self.call('compose')
        self.assertEqual(issued,self.call('compose'))
        self.assertEqual(self.call('status')['integrated_candidate']['phase'],'awaiting_integration_exam')
        self.assertNotEqual(issued['card']['job_id'],old_card['card']['job_id'])
        self.assertNotEqual(issued['card']['candidate_tree'],lanes['beta']['candidate_tree'])
        self.assertIn('stale card',self.finish(old_card,rc=2))
        self.assertIn('supervisor',self.finish(issued,rc=2,authorized=False))
        self.assertIn('not independent',self.finish(issued,rc=2,examiner='examiner'))
        done=self.finish(issued)
        self.assertEqual(self.finish(issued),done)
        self.assertEqual(done['phase'],'integration_accepted')
        self.assertEqual(self.call('status')['integrated_candidate']['phase'],'integration_accepted')
        self.assertFalse(self.call('status')['project_release_ready'])
        by_id={r['id']:r for r in done['composition']['lanes']}
        self.assertEqual(by_id['beta']['job_id'],accepted['beta']['job'])
        self.assertEqual(by_id['beta']['preservation']['previous_job'],accepted['beta']['job'])
        self.assertEqual(by_id['alpha']['job_id'],lanes['alpha']['job'])
        commit=done['card']['candidate_commit']
        self.assertEqual(self.git('rev-parse',commit+'^'),event['new_commit'])
        for path in ('alpha.py','beta.py','gamma.py'):
            self.assertIn('return 7',self.git('show',commit+':'+path))
        self.assertIn('"new"',self.git('show',commit+':wire.py'))
        self.assertEqual(self.git('rev-parse','HEAD'),self.pin)
        self.assertEqual(self.git('status','--porcelain'),'')
        self.assertTrue(all(x['tree']==done['card']['candidate_tree']
                            for x in done['artifacts']['archives'].values()))
