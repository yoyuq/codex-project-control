import unittest,sys,tempfile,json,subprocess,sqlite3
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent/'project-control/scripts'))
from engine42 import Engine,validate,ordered,pick,dump
class EngineTests(unittest.TestCase):
 def setUp(self):
    d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
    p=self.p=Path(d.name);r=self.r=p/'repo';r.mkdir()
    def git(*args):return subprocess.check_output(['git','-C',str(r),*args])
    git('init','-q');(r/'a').write_text('start');git('add','a')
    git('-c','user.name=offline','-c','user.email=local@invalid','-c','commit.gpgsign=false','commit','-qm','base')
    t=dict(module='lib',deps=[],goal='A',checks=['test'],writes=['a'])
    self.s=dict(root=str(r),title='test',priority='lib',risk='ordinary',modules=['lib'],confirmed=True,commit=git('rev-parse','HEAD').decode().strip(),tasks=dict(a=t,b=dict(t,deps=['a'])),invariants=['keep'])
    (p/'plan.json').write_text(dump(self.s),'utf8')
    (p/'accept.py').write_text("import sys,pathlib;sys.exit(int((pathlib.Path(sys.argv[1])/'a').read_text()=='bad'))")
    self.e=Engine(p);self.e.start()
 def test_lease(self):
    self.e.claim('one')
    with self.assertRaises(ValueError):self.e.claim('two')
 def test_recovery(self):
    x=self.e.claim('one');y=self.e.recover(x['ticket'])
    with self.assertRaises(ValueError):self.e.complete(x['ticket'],'old')
    self.assertNotEqual(x,y)
 def test_drift(self):
    (self.r/'a').write_text('foreign')
    with self.assertRaises(ValueError):self.e.claim('one')
 def test_outside(self):
    x=self.e.claim('one');(self.r/'evil').write_text('x')
    with self.assertRaises(ValueError):self.e.complete(x['ticket'],'bad')
 def test_retry(self):
    x=self.e.claim('one');(self.r/'a').write_text('bad')
    self.assertFalse(self.e.complete(x['ticket'],'bad')['passed'])
    (self.r/'a').write_text('next')
    self.assertTrue(self.e.complete(x['ticket'],'ok')['passed'])
    self.assertTrue(self.e.brief()['alerts'])
 def test_epoch(self):
    self.e.handoff(1,'lead')
    with self.assertRaises(ValueError):self.e.handoff(1,'lead')
 def test_guard(self):
    (self.p/'accept.py').write_text('pass')
    with self.assertRaises(ValueError):Engine(self.p).status()
 def test_order(self):
    self.assertEqual(ordered(self.s,set()),['a'])
    self.s['tasks']['a']['deps']=['b']
    with self.assertRaises(ValueError):validate(self.r,self.s)
 def test_model_fault(self):
    self.s['localModel']=True
    with patch('local35.select',side_effect=ValueError):self.assertEqual(pick(self.s,['a','b']),('a','fallback'))
 def test_proofs(self):
    for n in ('a','b'):
        x=self.e.claim('one');(self.r/'a').write_text(n)
        self.e.complete(x['ticket'],'ok')
    self.assertEqual(self.e.verify()['events'],7)
    (self.p/(x['ticket']+'.log')).write_text('modified')
    with self.assertRaises(ValueError):self.e.verify()
if __name__=='__main__':unittest.main()

