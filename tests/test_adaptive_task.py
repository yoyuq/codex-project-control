"""Public CLI adaptive routes and actual independent pre-sealed oracle checks."""
import base64,json,os
from pathlib import Path
import subprocess,sys,tempfile,unittest
from unittest.mock import patch

CPC=Path(__file__).resolve().parents[1]/'cpc.py'


class Adaptive(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()));self.repo=self.root/'repo';self.repo.mkdir();self.state=self.root/'state'
        for name,text in {'alpha.py':'def value():\n    return 1\n','beta.py':'def value():\n    return 2\n',
                          'a/first.py':'def value():\n    return 1\n','b/second.py':'def value():\n    return 2\n',
                          'data.json':'{"value":1}\n','entry.js':'module.exports = function value() {\n  return 1;\n};\n',
                          'other.py':'def unused():\n    return 0\n'}.items():
            p=self.repo/name;p.parent.mkdir(exist_ok=True);p.write_text(text)
        self.git('init','-q','--template=');self.git('config','--local','core.autocrlf','false');self.git('add','-A');self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','base')
        self.pin=self.git('rev-parse','HEAD');self.index=(self.repo/'.git/index').read_bytes()
        self.oracle=self.root/'check.py';self.oracle.write_text("import sys,json\nimport alpha\nprint(json.dumps({'checks':[{'id':'value','passed':alpha.value()==5}]}))\n")
        self.rcpt=self.root/'receipt.json'
    def git(self,*v):return subprocess.check_output(['git','-C',str(self.repo),*v],text=True,env=dict(os.environ,GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull)).strip()
    def task(self,*args,rc=0,state=True):
        argv=[sys.executable,'-B',str(CPC),'task',*map(str,args)]+(['--state',str(self.state)] if state else [])
        p=subprocess.run(argv,capture_output=True,timeout=65);self.assertEqual(p.returncode,rc,(argv,p.stdout,p.stderr))
        return json.loads(p.stdout) if p.stdout else p.stderr.decode('utf8','replace')
    def start(self,paths=('alpha.py',),*,reads=(),oracle=True,brief='Improve bounded numeric behavior',rc=0,extra=()):
        args=['start','--kind','change','--repo',self.repo,'--brief',brief,'--accept-local-supervisor']
        for s in paths:args+=['--write',s]
        for s in reads:args+=['--read',s]
        if oracle:args+=['--oracle',self.oracle,'--oracle-kind','python','--check','value']
        return self.task(*args,*extra,rc=rc)
    def card(self):return self.task('card')
    def reply(self,body,card=None,rc=0):
        c=card or self.card()
        if c['schema']=='cpc.task-card.v1':
            data=dict(schema='cpc.task-result.v1',**{k:c[k] for k in ('task_id','epoch','card_id','worker')},**body)
        else:data=dict(schema='cpc.autonomy-result.v1',**{k:c[k] for k in ('role','job_id','epoch','revision')},result=body)
        self.rcpt.write_text(json.dumps(data))
        return self.task('submit','--receipt',self.rcpt,'--observed-worker','current-host','--accept-local-supervisor',rc=rc)
    @staticmethod
    def candidate(**files):return dict(decision='candidate',files=[dict(path=p,content_b64=base64.b64encode(v.encode()).decode()) for p,v in files.items()])
    def confirm(self,v,reviewer='independent-review'):
        c=v['candidate'];return self.task('review','--reviewer',reviewer,'--commit',c['commit'],'--tree',c['tree'],'--reason','Reviewed scoped candidate','--decision','accept','--accept-local-supervisor')
    def test_small_actual_oracle_and_no_project_db(self):
        s=self.start();self.assertEqual(s['mode'],'small');self.assertEqual(s['metrics']['source_blob_reads'],1)
        self.assertEqual(s['route']['capabilities'],['candidate.python.ast','oracle.python'])
        self.assertTrue(self.start()['duplicate']);self.assertEqual(self.task('status')['card_id'],s['card_id'])
        c=self.card();self.assertEqual([v['path'] for v in c['context']],['alpha.py'])
        v=self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}));self.assertEqual(v['phase'],'awaiting_verification')
        v=self.task('verify','--accept-local-supervisor');self.assertEqual(v['phase'],'verified_candidate');self.assertTrue(v['verification']['passed'])
        self.assertEqual(v['verification']['checks'],[{'id':'value','passed':True}]);self.assertEqual(v['metrics']['cards_issued'],1)
        self.assertFalse(any(self.state.rglob('*.sqlite')));self.assertFalse(any(self.state.rglob('architecture.svg')))
        self.assertEqual(self.git('status','--porcelain'),'');self.assertEqual(self.git('rev-parse','HEAD'),self.pin)
        self.assertEqual((self.repo/'.git/index').read_bytes(),self.index)
        self.assertIn('5',self.git('show',v['candidate']['commit']+':alpha.py'))
    def test_standard_two_adjacent_files_requires_distinct_review_and_real_oracle(self):
        self.oracle.write_text("import sys,json\nimport alpha,beta\nprint(json.dumps({'checks':[{'id':'value','passed':alpha.value()+beta.value()==10}]}))\n")
        s=self.start(('alpha.py','beta.py'));self.assertEqual(s['mode'],'standard')
        v=self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n','beta.py':'def value():\n    return 5\n'}))
        self.assertEqual(v['phase'],'awaiting_review');c=v['candidate']
        self.task('verify','--accept-local-supervisor',rc=2)
        self.task('review','--reviewer','current-host','--commit',c['commit'],'--tree',c['tree'],'--decision','accept','--reason','Not independent','--accept-local-supervisor',rc=2)
        self.confirm(v);end=self.task('verify','--accept-local-supervisor');self.assertEqual(end['phase'],'verified_candidate')
        self.assertEqual(end['candidate']['changed_paths'],['alpha.py','beta.py']);self.assertFalse(any(self.state.rglob('*.sqlite')))
    def test_failed_oracle_escalates_and_keeps_original_scope_and_cache(self):
        s=self.start();c=self.card();self.reply(self.candidate(**{'alpha.py':'def value():\n    return 4\n'}))
        failed=self.task('verify','--accept-local-supervisor',rc=1);self.assertEqual(failed['phase'],'needs_upgrade')
        nxt=self.task('upgrade','--reason','Observed business check failure; independent review','--accept-local-supervisor')
        self.assertEqual((nxt['task_id'],nxt['commit'],nxt['epoch'],nxt['mode']),(s['task_id'],s['commit'],2,'standard'))
        self.assertEqual(nxt['metrics']['source_blob_reads'],1);self.assertNotEqual(nxt['card_id'],s['card_id'])
        self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}),card=c,rc=2)
        v=self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}));self.confirm(v);self.assertEqual(self.task('verify','--accept-local-supervisor')['phase'],'verified_candidate')
    def test_stale_approval_observation_and_no_reassignment(self):
        s=self.start();c=self.card();ids=['--card-id',s['card_id'],'--observed-worker','current-host','--note','Actually observed original fixture host','--accept-local-supervisor']
        self.task('observe',*ids,'--expected-seq',0,'--observed-state','approval_wait')
        self.task('upgrade','--reason','try switching host','--accept-local-supervisor',rc=2)
        self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}),card=c,rc=2)
        self.task('observe',*ids,'--expected-seq',1,'--observed-state','running')
        self.task('observe',*ids,'--expected-seq',2,'--observed-state','approval_wait')
        self.task('observe',*ids,'--expected-seq',1,'--observed-state','running',rc=2)
        self.assertEqual(self.task('status')['phase'],'approval_wait');self.task('observe',*ids,'--expected-seq',3,'--observed-state','running')
        self.assertEqual(self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}))['phase'],'awaiting_verification')
    def test_risk_and_interface_change_never_light_accept(self):
        s=self.start();r=self.reply(self.candidate(**{'alpha.py':'__all__=["value"]\ndef value():\n    return 5\n'}));self.assertEqual(r['phase'],'needs_upgrade');self.assertEqual(r['upgrade']['minimum_level'],2)
        full=self.task('upgrade','--reason','Public export boundary changed; require independent full plan','--accept-local-supervisor');self.assertEqual(full['mode'],'complex')
        self.assertEqual(full['task_id'],s['task_id']);self.assertEqual(full['epoch'],2)
        c=self.card();self.assertEqual(c['payload']['adaptive_task']['approved_paths'],['alpha.py']);self.assertEqual(c['payload']['adaptive_task']['oracle']['checks'],['value'])
    def test_scope_expansion_must_be_explicit_and_old_card_rejected(self):
        s=self.start();c=self.card();r=self.reply(dict(decision='needs_scope',paths=['beta.py'],reason='Need second local production file'));self.assertEqual(r['phase'],'needs_upgrade');self.assertEqual(r['approved_write_paths'],['alpha.py'])
        nxt=self.task('upgrade','--write','beta.py','--reason','Supervisor independently reviewed new local scope','--accept-local-supervisor');self.assertEqual(nxt['mode'],'standard')
        self.assertEqual(nxt['metrics']['source_blob_reads'],2);self.assertEqual(nxt['approved_write_paths'],['alpha.py','beta.py'])
        self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}),card=c,rc=2)
    def test_approval_and_missing_capability_never_fallback(self):
        self.start(extra=('--require','uninstalled-model-or-capability'),rc=2)
        s=self.start(brief='Security and public API changes to value');self.assertEqual(s['mode'],'complex')
        self.assertIn('sensitive_risk_floor',s['route']['reasons']);self.assertFalse(s['route']['grants_platform_approval'])
    def test_json_nonfinite_scope_and_worktree_drift(self):
        s=self.start(('data.json',));self.reply(self.candidate(**{'data.json':'{"value":NaN}\n'}),rc=2)
        self.reply(self.candidate(**{'data.json':'{"value":1e999}\n'}),rc=2)
        self.reply(self.candidate(**{'other.py':'def unused():\n    return 2\n'}),rc=2)
        self.assertEqual(self.task('status')['phase'],'awaiting_implementation')
        self.rcpt.unlink();c=self.card();(self.repo/'other.py').write_text('different working tree')
        self.reply(self.candidate(**{'data.json':'{"value":3}\n'}),card=c,rc=2)
    def test_receipt_symlink_rejected_when_host_can_create_it(self):
        self.start()
        try:
            self.rcpt.symlink_to(self.oracle)
        except OSError as exc:
            if sys.platform=='win32' and exc.winerror==1314:
                self.skipTest('Windows host lacks symbolic link creation privilege (1314)')
            raise
        self.task('submit','--receipt',self.rcpt,'--observed-worker','current-host','--accept-local-supervisor',rc=2)

    def test_pure_read_no_git_no_state(self):
        r=self.task('start','--kind','read','--brief','Explain loop semantics',state=False)
        self.assertEqual(r['mode'],'direct_read');self.assertFalse(self.state.exists());self.assertFalse(r['project_state_created'])
    def test_full_exact_presealed_oracle_cannot_be_skipped(self):
        self.oracle.write_text("import sys,json\nfrom a import first\nfrom b import second\nprint(json.dumps({'checks':[{'id':'value','passed':first.value()+second.value()==10}]}))\n")
        s=self.start(('a/first.py','b/second.py'));self.assertEqual(s['mode'],'complex')
        pl=dict(modules=[dict(id='one',paths=['a/first.py'],responsibility='Provider'),dict(id='two',paths=['b/second.py'],responsibility='Consumer')],
          links=[dict(provider='one',consumer='two',contract='Provide reviewed numeric result')],unknowns=[],
          tasks=[dict(id='first',module='one',description='Update first result',paths=['a/first.py'],depends_on=[]),
                 dict(id='second',module='two',description='Update second result',paths=['b/second.py'],depends_on=['first'])])
        self.reply(pl);self.task('run');c=self.card();self.reply(dict(decision='accept',plan_id=c['payload']['plan_id'],facts=[dict(path='a/first.py',line=1,message='Pinned source'),dict(path='b/second.py',line=1,message='Pinned source')],unknowns=[],reason='Independent scripted review'));self.task('run')
        for path in ('a/first.py','b/second.py'):
            c=self.card();self.reply(dict(candidate_commit=c['payload']['candidate_commit'],candidate_tree=c['payload']['candidate_tree'],
              files=[dict(path=path,content_b64=base64.b64encode(b'def value():\n    return 5\n').decode())],summary='Scoped candidate'));self.task('run')
        c=self.card();self.assertEqual(c['role'],'examiner');result=dict(decision='pass',candidate_commit=c['payload']['candidate_commit'],candidate_tree=c['payload']['candidate_tree'],evidence_id='fixture-business',summary='Scripted independent examiner with actual oracle',checks=[dict(id='value',passed=True)])
        self.reply(result);before=self.task('run');self.assertEqual(before['phase'],'examiner')
        v=self.task('verify','--accept-local-supervisor');self.assertTrue(v['verification']['passed']);end=self.task('run');self.assertEqual(end['phase'],'accepted')
        self.assertTrue(any(self.state.rglob('architecture.svg')));self.assertTrue((self.state/'full/autonomy.sqlite').is_file())
    def test_javascript_adapter_actual_node_oracle(self):
        import shutil
        if not shutil.which('node'):self.skipTest('node locally unavailable')
        self.oracle.write_text("const value=require(require('path').join(process.env.CPC_WORK,'entry.js'));process.stdout.write(JSON.stringify({checks:[{id:'value',passed:value()===5}]}));\n")
        s=self.task('start','--kind','change','--repo',self.repo,'--brief','Improve bounded numeric behavior','--write','entry.js',
                   '--oracle',self.oracle,'--oracle-kind','javascript','--check','value','--accept-local-supervisor')
        self.assertEqual(s['route']['capabilities'],['candidate.javascript.syntax','oracle.javascript'])
        v=self.reply(self.candidate(**{'entry.js':'module.exports = function value() {\n  return 5;\n};\n'}));self.assertEqual(v['phase'],'awaiting_verification')
        v=self.task('verify','--accept-local-supervisor');self.assertTrue(v['verification']['passed']);self.assertEqual(v['phase'],'verified_candidate')

    def test_recover_uncertain_verifier_exact_attempt(self):
        s=self.start();self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}))
        envelope=self.state/'task.json';v=json.loads(envelope.read_text());candidate=v['candidate']
        v['phase']='verifying';v['verification_attempt']=dict(id='fixture-crash',commit=candidate['commit'],tree=candidate['tree'],status='running')
        envelope.write_text(json.dumps(v))
        self.task('verify','--accept-local-supervisor',rc=2)
        self.task('recover','--attempt-id','wrong','--note','Observed fixture process terminated','--accept-local-supervisor',rc=2)
        self.task('recover','--attempt-id','fixture-crash','--note','Observed fixture process terminated','--accept-local-supervisor')
        end=self.task('verify','--accept-local-supervisor');self.assertEqual(end['phase'],'verified_candidate');self.assertEqual(end['candidate'],candidate)
    def test_undeclared_dependency_and_sensitive_source_raise_complex_floor(self):
        (self.repo/'alpha.py').write_text('from beta import value\ndef wrapper():\n    return value()\n')
        self.git('add','-A');self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','dependency')
        s=self.start();self.assertEqual(s['mode'],'complex');self.assertIn('unresolved_scoped_import',s['route']['reasons'])

    def test_result_wire_and_exact_candidate_file(self):
        self.start();card=self.root/'card.json';card.write_text(json.dumps(self.card()));file=self.root/'candidate.py';file.write_text('def value():\n    return 5\n')
        r=self.task('result','--card',card,'--file','alpha.py='+str(file),state=False)
        self.assertEqual(r['decision'],'candidate');self.rcpt.write_text(json.dumps(r))
        s=self.task('submit','--receipt',self.rcpt,'--observed-worker','current-host','--accept-local-supervisor');self.assertEqual(s['phase'],'awaiting_verification')
    def test_python_projection_import_without_host_path_or_site_hooks(self):
        from roadmap.task_capabilities import oracle_runner
        self.state.mkdir()
        host=self.root/'host-injection';host.mkdir()
        (host/'alpha.py').write_text('raise RuntimeError("injected host module")')
        (host/'outside_marker.py').write_text('raise RuntimeError("injected host module")')
        oracle=b'''import os,sys,json,importlib.util
from pathlib import Path
import alpha
work=Path(os.environ["CPC_WORK"]).resolve()
assert Path.cwd().resolve()==work
assert Path(alpha.__file__).resolve()==work/"alpha.py"
assert sys.flags.isolated and sys.flags.no_site and sys.flags.ignore_environment
assert "PYTHONPATH" not in os.environ
assert importlib.util.find_spec("outside_marker") is None
assert "pth_executed" not in os.environ
assert work in [Path(p).resolve() for p in sys.path if p]
assert Path(__file__).resolve().parent not in [Path(p).resolve() for p in sys.path if p]
assert sum(Path(p).resolve()==work for p in sys.path if p)==1
try:
    (work/"alpha.py").write_text("bad")
except OSError:
    pass
else:
    raise AssertionError("projection unexpectedly writable")
print(json.dumps({"checks":[{"id":"value","passed":alpha.value()==5}]}))
'''
        with patch.dict(os.environ,{'PYTHONPATH':str(host),'PYTHONHOME':str(host)}):
            v=oracle_runner('oracle.python',self.repo,self.state,{'alpha.py':b'def value(): return 5\n',
                'injected.pth':b'import os; os.environ["pth_executed"]="1"\n'},oracle,['value'])
        self.assertTrue(v['passed'],v)

    def test_guard_unavailable_blocks_no_weaker_upgrade(self):
        from types import SimpleNamespace
        from roadmap import task as module
        self.start();self.reply(self.candidate(**{'alpha.py':'def value():\n    return 5\n'}))
        with module.locked(self.state),patch('roadmap.task_capabilities.oracle_runner',return_value=dict(capability='oracle.python',passed=False,reason='guard_unavailable',checks=[])):
            v=module.verify(self.state,module.load(self.state),SimpleNamespace(accept_local_supervisor=True));self.assertEqual(v['phase'],'blocked_capability')
        self.task('upgrade','--reason','try to bypass missing guard','--accept-local-supervisor',rc=2)
        self.assertEqual(self.task('verify','--accept-local-supervisor')['phase'],'verified_candidate')
    def test_full_staging_does_not_bypass_inner_checkout_gate(self):
        s=self.start(oracle=False);self.assertEqual(s['mode'],'complex');card=self.card()
        plan=dict(modules=[dict(id='one',paths=['alpha.py'],responsibility='Fixture')],links=[],unknowns=[],
                  tasks=[dict(id='work',module='one',description='Change numeric value',paths=['alpha.py'],depends_on=[])])
        (self.repo/'other.py').write_text('dirty worktree content')
        self.reply(plan,card=card) # staging is bytes only, not authority
        proc=subprocess.run([sys.executable,'-B',str(CPC),'autonomy-tick','--state',str(self.state/'full')],capture_output=True)
        self.assertEqual(proc.returncode,2,proc.stderr);self.assertIn(b'clean disposable',proc.stderr)
        self.assertEqual(self.task('status')['phase'],'planner')
        self.git('checkout','--','other.py');self.assertEqual(self.task('run')['phase'],'reviewer')
