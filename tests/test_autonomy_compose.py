import copy
from pathlib import Path
import subprocess
import tempfile
import unittest

from roadmap.autonomy_compose import build_final_artifacts, compose, verify_final


class MergeCandidates(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args]).decode().strip()

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.repo = Path(temp)
        self.git('init', '-q')
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@localhost')
        (self.repo / 'service').mkdir()
        (self.repo / 'service/provider.py').write_text('VERSION = 1\n')
        (self.repo / 'service/consumer.py').write_text('MODE = "legacy"\n')
        (self.repo / 'README.md').write_text('Fixture\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'Pinned source')
        self.commit = self.git('rev-parse', 'HEAD')
        self.tree = self.git('rev-parse', 'HEAD^{tree}')
        self.a = self.lane('provider', 'service/provider.py', 'VERSION = 2\n')
        self.b = self.lane('consumer', 'service/consumer.py', 'MODE = "next"\n')

    def lane(self, name, path, content):
        self.git('checkout', '-q', '--detach', self.commit)
        (self.repo / path).write_text(content)
        self.git('add', '--', path)
        self.git('commit', '-qm', 'Lane ' + name)
        commit = self.git('rev-parse', 'HEAD')
        tree = self.git('rev-parse', 'HEAD^{tree}')
        self.git('checkout', '-q', '--', path)
        self.git('checkout', '-q', '--detach', self.commit)
        return {'id': name, 'phase': 'accepted', 'commit': commit, 'tree': tree,
                'base_commit': self.commit, 'base_tree': self.tree, 'paths': [path],
                'impact_unknowns': [],
                'acceptance': {'decision': 'pass', 'candidate_commit': commit, 'candidate_tree': tree,
                               'evidence_id': 'lane-' + name, 'summary': 'fixture checks',
                               'checks': [{'id': 'unit', 'passed': True}]}}

    def combine(self, *lanes):
        return compose(self.repo, base_commit=self.commit, base_tree=self.tree,
                       expected_lane_ids=['provider', 'consumer'], lanes=lanes)

    def checkout_state(self):
        return ((self.repo / '.git/HEAD').read_bytes(), (self.repo / '.git/index').read_bytes(),
                self.git('show-ref'), self.git('status', '--porcelain'),
                [(n, (self.repo / n).read_bytes()) for n in
                 ('service/provider.py', 'service/consumer.py', 'README.md')])

    def test_composes_real_disjoint_objects_without_touching_checkout(self):
        (self.repo / 'README.md').write_text('Dirty worktree preserved.\n')
        before = self.checkout_state()
        combined = self.combine(self.a, self.b)
        self.assertEqual(self.combine(self.b, self.a), combined)
        self.assertEqual(self.checkout_state(), before)
        commit = combined['candidate_commit']
        self.assertEqual(self.git('rev-parse', commit + '^'), self.commit)
        self.assertEqual(self.git('show', commit + ':service/provider.py'), 'VERSION = 2')
        self.assertEqual(self.git('show', commit + ':service/consumer.py'), 'MODE = "next"')
        self.assertEqual(self.git('show', commit + ':README.md'), 'Fixture')
        self.assertEqual(combined['changed_paths'], ['service/consumer.py', 'service/provider.py'])

    def test_rejects_missing_pending_unknown_stale_or_mismatched_lane(self):
        for broken in (
            None, self.b | {'phase': 'reviewer'}, self.b | {'impact_unknowns': ['imports']},
            self.b | {'base_commit': self.a['commit']}, self.b | {'tree': self.a['tree']},
            self.b | {'paths': ['README.md']},
            self.b | {'acceptance': self.b['acceptance'] | {'candidate_tree': self.a['tree']}},
        ):
            with self.subTest(broken=broken), self.assertRaises(ValueError):
                self.combine(self.a, *([] if broken is None else [broken]))

    def test_join_must_contain_both_provider_changes(self):
        base,tree=self.commit,self.tree
        valid=self.combine(self.a,self.b)

        def downstream(pin,source):
            self.commit,self.tree=pin,source
            try:
                return self.lane('docs','README.md','Both providers ready.\\n')
            finally:
                self.commit,self.tree=base,tree

        def join(third,reverse=False):
            lanes=[self.a,self.b,third]
            return compose(self.repo,base_commit=base,base_tree=tree,
                           expected_lane_ids=['provider','consumer','docs'],
                           upstream={'docs':['consumer','provider']},lanes=lanes[::-1] if reverse else lanes)

        with self.assertRaisesRegex(ValueError,'exact combined upstream'):
            join(downstream(self.b['commit'],self.b['tree']))
        complete=downstream(valid['candidate_commit'],valid['candidate_tree'])
        self.assertEqual(join(complete),join(complete,reverse=True))

    def test_rejects_overlap_even_if_identical_content(self):
        repeated = self.a | {'id': 'consumer'}
        with self.assertRaisesRegex(ValueError, "paths overlap"):
            self.combine(self.a, repeated)

    def artifacts(self, combined):
        return build_final_artifacts(self.repo, combined, modules=[
            {'id':'provider','owner':'alice','paths':['service/provider.py']},
            {'id':'consumer','owner':'bob','paths':['service/consumer.py']},
        ], links=[{'provider':'provider','consumer':'consumer','contract':'VERSION v2'}])

    def verdict(self, combined, artifacts):
        return {'schema': 'cpc.project-integration-verdict.v1', 'decision': 'pass',
                'examiner': 'independent-examiner', 'evidence_id': 'new-independent-evidence',
                'checks': [{'id': 'verified-composition', 'passed': True}],
                'artifact_id': artifacts['artifact_id'],
                **{k: combined[k] for k in ('candidate_commit','candidate_tree','composition_id')}}

    def test_same_tree_and_independent_acceptance(self):
        combined = self.combine(self.a, self.b)
        artifacts = self.artifacts(combined)
        verdict = self.verdict(combined, artifacts)
        ok = verify_final(self.repo, combined, artifacts, verdict,
                          observed_examiner='independent-examiner', excluded_actors=['alice','bob'])
        self.assertEqual(ok['phase'], 'integration_accepted')
        self.assertEqual(ok['candidate_tree'], combined['candidate_tree'])
        self.assertEqual({x['tree'] for x in artifacts['archives'].values()}, {ok['candidate_tree']})
        self.assertIs(artifacts['graph']['whole_repository_semantics_verified'], False)

        old_verdict = verdict | {'candidate_tree': self.a['tree']}
        stale_artifacts = copy.deepcopy(artifacts)
        stale_artifacts['archives']['provider']['tree'] = self.a['tree']
        stale_blobs = copy.deepcopy(artifacts)
        stale_blobs['archives']['consumer']['path_blobs']['service/consumer.py'] = self.git(
            'rev-parse', self.commit + ':service/consumer.py'
        )
        for a, v, x in (
            (artifacts, old_verdict, ['alice','bob']),
            (stale_artifacts, verdict, ['alice','bob']),
            (stale_blobs, verdict, ['alice','bob']),
            (artifacts, verdict | {'evidence_id': 'lane-consumer'}, ['alice','bob']),
            (artifacts, verdict | {'checks': [{'id':'integration','passed':False}]}, ['alice','bob']),
            (artifacts, verdict, ['alice','independent-examiner']),
        ):
            with self.assertRaises(ValueError):
                verify_final(self.repo, combined, a, v, observed_examiner='independent-examiner',
                             excluded_actors=x)

    def test_final_archives_must_own_all_changed_files_and_pin_regular_blobs(self):
        combined = self.combine(self.a, self.b)
        for paths in (['service/provider.py'], ['missing.py'], ['service']):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                build_final_artifacts(self.repo, combined, modules=[
                    {'id':'provider','owner':'alice','paths':paths},
                ], links=[])
