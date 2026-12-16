import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'project-control/scripts'))
from long48 import *
class Offline(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.d=Path(td.name);self.j=Journal(self.d)
    def test_cursor(self):
        with self.j.transaction() as (a,add):
            for i in range(100):add('submit')
            add('blocked')
        self.assertEqual(self.j.notifications()['events'],[(101,'blocked')])
        self.assertFalse(self.j.notifications(101)['events'])
    def test_corrupt(self):
        with self.j.transaction() as (_,add):add('closed')
        with sqlite3.connect(self.d/'events.db') as db:db.execute("update history set p='{}'")
        db.close()
        with self.assertRaises(Exception):self.j.notifications()
    def test_rollback(self):
        with self.assertRaises(ValueError):
            with self.j.transaction() as (_,add):add('scope');raise ValueError
        self.assertEqual(self.j.notifications()['cursor'],0)


    def test_graph(self):
        (self.d/'a').mkdir();(self.d/'a/y.py').write_text('from . import x')
        g=graph(self.d,{'x':dict(paths=['a/x.py']),'y':dict(paths=['a/y.py']),'z':dict(paths=[],uses=['y'])})
        self.assertEqual(impact(g,['x']),['x','y','z'])
        with self.assertRaises(Exception):coverage(g,['x'],['x','z'])
    def test_cycle(self):
        self.assertEqual(impact({'x':['y'],'y':['x']},['y']),['x','y'])
    def test_unknown(self):
        with self.assertRaises(Exception):graph(self.d,{'a':dict(paths=[],uses=['q'])})



    def test_history(self):
        def event(i,j,state):
            return dict(kind='pass',round=i,decisions=[dict(key='a',rule=str(i),why='change',modules=['m'],replaces=j)],issues=[dict(key='bug',state=state,note='test')],work={})
        rows=[event(1,None,'open'),event(2,1,'fixed'),event(3,2,'open')]
        self.assertEqual(memory(rows)['active']['a']['rule'],'3')
        self.assertEqual(memory(rows)['issues']['bug']['state'],'open')
        with self.assertRaises(Exception):memory(rows[1:])
    def test_packet(self):
        p=dict(invariants=[],rounds=[dict(work={'a':dict(goal='g',writes=[],checks=[],modules=['m'])})])
        self.assertNotIn('history',packet([],p,0,'a'))
        p['invariants']=['x'*5000]
        with self.assertRaises(Exception):packet([],p,0,'a')



    def test_collision(self):
        t=dict(writes=['X'],modules=['m'],goal='change',checks=['c'])
        p=dict(modules={'m':dict(paths=['X','x'])})
        with self.assertRaises(Exception):validate_wave(self.d,p,dict(work={'one':t,'two':dict(t,writes=['x'])}))
    def test_phase(self):
        self.assertEqual(phase([dict(kind='lease',lane='a'),dict(kind='retry')]),(0,{},{}))
    def test_drift(self):
        f=self.d/'x';f.write_text('a')
        h=filehash(self.d,['x']);f.write_text('b')
        self.assertNotEqual(h,filehash(self.d,['x']))



    def fixture(self):
        root=self.d/'repo';root.mkdir();git(root,'init','-q')
        git(root,'-c','user.name=Test','-c','user.email=t@x.test','commit','--allow-empty','-m','init')
        task=lambda k:dict(goal=k,writes=[k],checks=['test'],modules=['m'])
        w=dict(work={k:task(k) for k in 'xy'},covers=['m'],decisions=[])
        p=dict(root=str(root),commit=snapshot(root)['head'],modules=dict(m=dict(paths=['x','y'])),confirmed=True,risk='ordinary',rounds=[w,w],invariants=[],lead='one')
        persist(self.d/'plan.json',dump(p));persist(self.d/'accept.py','print(123)')
        s=Service(self.d);s.start();return s
    def test_handover(self):
        s=self.fixture()
        old=s.claim('x','x',1)['ticket']
        with self.assertRaises(Exception):s.handoff(1,'new')
        s.recover(1,'confirmed-stopped')
        with self.assertRaises(Exception):s.submit('x',old,'stale')
        for epoch in (2,3):
            for k in 'xy':
                ticket=s.claim(k,k,epoch)['ticket']
                (s.root/k).write_text(str(epoch))
                s.submit(k,ticket,'done')
            if epoch==2:
                Service(self.d).handoff(2,'new')
                with self.assertRaises(Exception):s.claim('x','old',2)
        self.assertEqual(s.verify()['epoch'],3)
        next(self.d.glob('*.log')).write_text('edited')
        with self.assertRaises(Exception):s.verify()



    def test_parallel(self):
        from concurrent.futures import ThreadPoolExecutor
        s=self.fixture()
        def worker(k):
            t=Service(self.d).claim(k,k,1)['ticket']
            (s.root/k).write_text(k)
            return Service(self.d).advance(k,t,'worker complete','45')['status']
        with ThreadPoolExecutor(2) as pool:self.assertEqual(list(pool.map(worker,'xy')),['pass','pass'])
        self.assertEqual(s.brief()['count'],2)
        self.assertEqual(s.render()['done'],1)
        self.assertTrue((self.d/'progress.html').is_file())
    def test_submission_change(self):
        s=self.fixture()
        a,b=[s.claim(k,k,1)['ticket'] for k in 'xy']
        for k in 'xy':(s.root/k).write_text(k)
        s.submit('x',a,'ok')
        (s.root/'x').write_text('late')
        with self.assertRaisesRegex(Exception,'changed after submit'):s.submit('y',b,'ok')


if __name__=='__main__':unittest.main()
