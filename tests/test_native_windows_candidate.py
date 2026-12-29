"""Native-only controller, Git proof and actual protected business verification."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from roadmap.windows_paths import no_aliases, portable_name

CPC=Path(__file__).resolve().parents[1]/'cpc.py'

class Names(unittest.TestCase):
    def test_portable_windows_names(self):
        for p in ('src/CON.py','NUL','Lpt1.py','COM¹.txt','dir./foo.py','receipt.json:payload'):
            self.assertFalse(portable_name(p))
        self.assertTrue(portable_name('src/module.py'))
        self.assertFalse(no_aliases(['a/x.py','A/y.py']))
        self.assertTrue(no_aliases(['a/x.py','a/y.py']))


@unittest.skipUnless(sys.platform=='win32','requires actual Windows native runtime')
class NativeCandidate(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory(prefix='cpc-win-fixture-')))
        self.repo=self.root/'仓库 with spaces';self.repo.mkdir()
        self.state=self.root/'状态 with spaces';self.receipt=self.root/'receipt.json'
        self.oracle=self.root/'oracle.py'
        self.oracle.write_text("import json,os,sys\nsys.path.insert(0,os.environ['CPC_WORK'])\nimport one\nprint(json.dumps({'checks':[{'id':'value','passed':one.value()==5}]}))\n",encoding='utf8')
        self.git('init','-q','--template=')
        self.git('config','--local','core.autocrlf','false')
        for p in ('one.py','two.py','a/first.py','b/second.py'):
            f=self.repo/p;f.parent.mkdir(exist_ok=True);f.write_bytes(b'def value():\n    return 1\n')
        (self.repo/'entry.js').write_bytes(b'module.exports = function value() {\n return 1;\n};\n')
        self.git('add','-A');self.git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-qm','baseline')
        self.pin=self.git('rev-parse','HEAD');self.index=(self.repo/'.git/index').read_bytes()
    def git(self,*args):
        return subprocess.check_output(['git','-C',str(self.repo),*args],env=dict(os.environ,GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull)).decode().strip()
    def cpc(self,*args,rc=0):
        p=subprocess.run([sys.executable,'-B',str(CPC),*map(str,args)],capture_output=True,timeout=90,env=dict(os.environ,PYTHONIOENCODING='cp936'))
        self.assertEqual(p.returncode,rc,(p.stdout,p.stderr))
        return json.loads(p.stdout) if p.stdout else p.stderr.decode('utf8','replace')
    def task(self,*args,rc=0):return self.cpc('task',*args,'--state',self.state,rc=rc)
    def start(self,paths):
        args=['start','--kind','change','--repo',self.repo,'--brief','调整局部数值','--oracle',self.oracle,'--oracle-kind','python','--check','value','--accept-local-supervisor']
        for path in paths:args+=['--write',path]
        s=self.task(*args);self.assertNotIn('verification_guard_unavailable',s['route']);return s
    def reply(self,body,card=None,rc=0):
        c=card or self.task('card')
        if c['schema']=='cpc.task-card.v1':
            data=dict(schema='cpc.task-result.v1',**{k:c[k] for k in ('task_id','epoch','card_id','worker')},**body)
        else:data=dict(schema='cpc.autonomy-result.v1',**{k:c[k] for k in ('role','job_id','epoch','revision')},result=body)
        self.receipt.write_bytes(json.dumps(data).encode())
        return self.task('submit','--receipt',self.receipt,'--observed-worker','current-host','--accept-local-supervisor',rc=rc)
    def candidate(self,*paths):
        return dict(decision='candidate',files=[dict(path=p,content_b64=base64.b64encode(b'def value():\n    return 5\n').decode()) for p in paths])
    def unchanged(self):
        self.assertEqual(self.pin,self.git('rev-parse','HEAD'));self.assertEqual('',self.git('status','--porcelain'));self.assertEqual(self.index,(self.repo/'.git/index').read_bytes())
    def test_small_native_approval_and_guarded_business(self):
        s=self.start(['one.py']);self.assertEqual(s['mode'],'small');self.assertTrue(self.start(['one.py'])['duplicate'])
        c=self.task('card');self.reply({'decision':'approval_wait','reason':'observed actual wait'},c)
        self.reply(self.candidate('one.py'),c,rc=2)
        self.task('observe','--card-id',c['card_id'],'--observed-worker','current-host','--observed-state','running','--expected-seq',0,'--note','stale','--accept-local-supervisor',rc=2)
        self.task('observe','--card-id',c['card_id'],'--observed-worker','current-host','--observed-state','running','--expected-seq',1,'--note','observed resume','--accept-local-supervisor')
        self.reply(self.candidate('two.py'),c,rc=2)
        v=self.reply(self.candidate('one.py'),c);self.assertEqual(v['phase'],'awaiting_verification')
        v=self.task('verify','--accept-local-supervisor');self.assertEqual(v['phase'],'verified_candidate');self.assertTrue(v['verification']['passed']);self.assertEqual(v['verification']['guard'],'windows_appcontainer_job_readonly_probe')
        self.assertIn('5',self.git('show',v['candidate']['commit']+':one.py'));self.unchanged()
    def test_standard_native_review_and_guarded_business(self):
        self.oracle.write_text("import os,sys,json\nsys.path.insert(0,os.environ['CPC_WORK'])\nimport one,two\nprint(json.dumps({'checks':[{'id':'value','passed':one.value()+two.value()==10}]}))\n",encoding='utf8')
        s=self.start(['one.py','two.py']);self.assertEqual(s['mode'],'standard')
        v=self.reply(self.candidate('one.py','two.py'));self.assertEqual(v['phase'],'awaiting_review');c=v['candidate']
        args=['review','--commit',c['commit'],'--tree',c['tree'],'--decision','accept','--reason','Independent fixture review','--accept-local-supervisor']
        self.task(*args,'--reviewer','current-host',rc=2)
        self.task(*args,'--reviewer','reviewer')
        v=self.task('verify','--accept-local-supervisor');self.assertEqual(v['phase'],'verified_candidate');self.assertTrue(v['verification']['passed']);self.unchanged()
    def test_complex_native_full_cards_and_guarded_business(self):
        self.oracle.write_text("import os,sys,json\nsys.path.insert(0,os.environ['CPC_WORK'])\nfrom a import first\nfrom b import second\nprint(json.dumps({'checks':[{'id':'value','passed':first.value()+second.value()==10}]}))\n",encoding='utf8')
        s=self.start(['a/first.py','b/second.py']);self.assertEqual(s['mode'],'complex')
        pl=dict(modules=[dict(id='one',paths=['a/first.py'],responsibility='Provider'),dict(id='two',paths=['b/second.py'],responsibility='Consumer')],
          links=[dict(provider='one',consumer='two',contract='Provide reviewed numeric result')],unknowns=[],
          tasks=[dict(id='first',module='one',description='Update first result',paths=['a/first.py'],depends_on=[]),
                 dict(id='second',module='two',description='Update second result',paths=['b/second.py'],depends_on=['first'])])
        self.reply(pl);self.task('run');c=self.task('card');self.reply(dict(decision='accept',plan_id=c['payload']['plan_id'],facts=[dict(path='a/first.py',line=1,message='Pinned source'),dict(path='b/second.py',line=1,message='Pinned source')],unknowns=[],reason='Independent fixture review'));self.task('run')
        for path in ('a/first.py','b/second.py'):
            c=self.task('card');self.reply(dict(candidate_commit=c['payload']['candidate_commit'],candidate_tree=c['payload']['candidate_tree'],
              files=[dict(path=path,content_b64=base64.b64encode(b'def value():\n    return 5\n').decode())],summary='Scoped candidate'));self.task('run')
        c=self.task('card');self.assertEqual(c['role'],'examiner');self.reply(dict(decision='pass',candidate_commit=c['payload']['candidate_commit'],candidate_tree=c['payload']['candidate_tree'],evidence_id='fixture',summary='Scripted reviewer cannot replace oracle',checks=[dict(id='value',passed=True)]))
        self.assertEqual(self.task('run')['phase'],'examiner')
        v=self.task('verify','--accept-local-supervisor');self.assertTrue(v['verification']['passed']);self.assertEqual(v['verification']['guard'],'windows_appcontainer_job_readonly_probe')
        self.assertEqual(self.task('run')['phase'],'accepted');self.unchanged()
    def test_native_node_guarded_business(self):
        self.oracle=self.root/'check.cjs';self.oracle.write_text("const path=require('path');const value=require(path.join(process.env.CPC_WORK,'entry.js'));console.log(JSON.stringify({checks:[{id:'value',passed:value()===5}]}));\n",encoding='utf8')
        v=self.task('start','--kind','change','--repo',self.repo,'--brief','Improve bounded JS result','--write','entry.js','--oracle',self.oracle,'--oracle-kind','javascript','--check','value','--accept-local-supervisor')
        self.assertEqual(v['mode'],'small')
        result={'decision':'candidate','files':[{'path':'entry.js','content_b64':base64.b64encode(b'module.exports = function value() {\n return 5;\n};\n').decode()}]}
        self.reply(result);v=self.task('verify','--accept-local-supervisor');self.assertEqual(v['phase'],'verified_candidate');self.assertTrue(v['verification']['passed']);self.unchanged()
    def test_native_false_business_never_accepts(self):
        self.oracle.write_text("import os,sys,json\nsys.path.insert(0,os.environ['CPC_WORK'])\nimport one\nprint(json.dumps({'checks':[{'id':'value','passed':one.value()==99}]}))\n",encoding='utf8')
        self.start(['one.py']);self.reply(self.candidate('one.py'));v=self.task('verify','--accept-local-supervisor',rc=1)
        self.assertEqual(v['phase'],'needs_upgrade');self.assertFalse(v['verification']['passed']);self.unchanged()
    def test_native_wide_scan_and_read(self):
        r=self.cpc('wide-scan','--repo',self.repo,'--commit',self.pin,'--timeout',30)
        self.assertEqual(r['status'],'bounded_static_graph')
        v=self.cpc('task','start','--kind','read','--brief','只读说明');self.assertEqual(v['mode'],'direct_read')
