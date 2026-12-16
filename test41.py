import sys,tempfile,json,unittest,subprocess
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path('project-control/scripts').resolve()))
from core import Project
import hybrid41 as h,runner,dispatch
class Test(unittest.TestCase):
 def setUp(self):
    d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.c=Project(d.name)
    self.t=dict(module='a',writes=['a.py'],tests=['verify'],refs=['F'])
    self.p=dict(goal='demo',confirmed=True,risk='Ordinary',hard=['F'],requirements=dict(F='retain',extra='SECRET'),tasks=dict(x=self.t),history='SECRET')
 def test_short(self):
    with patch.object(h,'recent_size',return_value=300):self.assertEqual(h.route(self.c,self.p)['route'],'current')
 def test_unknown(self):
    with patch.object(h,'recent_size',return_value=None):self.assertEqual(h.route(self.c,self.p)['route'],'fresh')
 def test_long(self):
    with patch.object(h,'recent_size',return_value=24001):self.assertEqual(h.packet(self.c,self.p)['fork_turns'],'none')
 def test_exclusion(self):
    self.p['newProject']=True
    msg=h.packet(self.c,self.p)['body'];self.assertNotIn('SECRET',msg);self.assertIn('retain',msg)
 def test_hard(self):
    self.t['refs']=[]
    with self.assertRaises(ValueError):h.packet(self.c,self.p)
 def test_limit(self):
    self.p['goal']='Test'*1700
    with self.assertRaises(ValueError):h.packet(self.c,self.p)
 def test_boundary(self):
    for k in ['../x','.workflow/x','.control/x','.env','a/../b']:
        self.t['writes']=[k]
        with self.assertRaises(ValueError):h.packet(self.c,self.p)
 def test_control(self):
    self.c.home.mkdir()
    with self.assertRaises(ValueError):h.packet(self.c,self.p)
 def test_confirm(self):
    self.p['confirmed']=False
    with self.assertRaises(ValueError):h.packet(self.c,self.p)
 def test_risk(self):
    for k in ['formalTrial','migration','breaking','handoff']:
        self.assertEqual(h.route(self.c,dict(self.p,**{k:True}))['route'],'managed')
 def test_visual(self):
    self.t['role']='visual'
    with patch.object(h,'recent_size',return_value=1):self.assertEqual(h.route(self.c,self.p)['route'],'fresh')
 def test_delta(self):
    s=dict(model='a',input=10,cached=8,output=3,total=13)
    self.assertEqual(h.delta(None,s)['uncachedPlusOutput'],5)
    with self.assertRaises(ValueError):h.delta(s,s)
    with self.assertRaises(ValueError):h.delta(None,dict(s,total=16))
 def test_cli(self):
    with patch('subprocess.run',side_effect=AssertionError):
        with self.assertRaises(ValueError):dispatch.consult(None,'q')
 def test_entry(self):
    s=Path('project-control/SKILL.md').read_text('utf8');self.assertLessEqual(len(s),520)
    self.assertIn('fork_turns',s)
if __name__=='__main__':unittest.main()

