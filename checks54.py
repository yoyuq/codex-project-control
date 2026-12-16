import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'project-control/scripts'))
from flow54 import *
class Offline(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        self.d=Path(td.name);self.q=Channel(self.d)
    def test_exchange(self):
        import threading
        t='1'*16;self.q.send('x',dict(ticket=t,lane='x'))
        def respond():
            while not self.q.ack(t).exists():time.sleep(.01)
            self.q.send('x',dict(status='closed'))
        worker=threading.Thread(target=respond);worker.start()
        self.assertEqual(self.q.exchange('x',t,'done',12)['status'],'closed');worker.join()
        with self.assertRaises(Exception):self.q.exchange('x',t,'done',1)
    def test_duplicate(self):
        p=self.q.ack('a'*16);put_once(p,{'v':1})
        with self.assertRaises(FileExistsError):put_once(p,{'v':2})
        self.assertEqual(read(p)['v'],1)
    def test_escape(self):
        with self.assertRaises(Exception):self.q.hand('../x')
        with self.assertRaises(TimeoutError):self.q.exchange('x',timeout=0)




    def test_missing(self):
        c=object.__new__(Coordinator);c.d=self.d
        with self.assertRaisesRegex(Exception,'missing receipt'):c.collect({'x':'1'*16},0)
    def test_wrong_lane(self):
        c=object.__new__(Coordinator);c.d=self.d;t='1'*16
        put_once(c.ack(t),dict(ticket=t,lane='b',note='ok'))
        with self.assertRaisesRegex(Exception,'invalid receipt'):c.collect({'a':t},3)
    def test_barrier(self):
        from unittest.mock import Mock
        c=object.__new__(Coordinator);c.d=self.d;c.service=Mock()
        c.service.submit.side_effect=[dict(status='waiting'),dict(status='pass')]
        cards={'x':'1'*16,'y':'2'*16}
        for k,t in cards.items():put_once(c.ack(t),dict(ticket=t,lane=k,note='ok'))
        self.assertEqual(c.collect(cards,5)['status'],'pass')
        self.assertEqual(c.service.submit.call_count,2)



    def test_focus(self):
        from types import SimpleNamespace
        c=object.__new__(Coordinator);c.service=SimpleNamespace(root=self.d);c.plan={'modules':{'m':dict(paths=['f'])}}
        t=dict(focus=[dict(file='f',anchor='key')])
        (self.d/'f').write_text('key=1')
        out,h=c.excerpts(t,{})
        self.assertTrue(out);self.assertFalse(c.excerpts(t,h)[0])
        (self.d/'f').write_text('key=2')
        self.assertTrue(c.excerpts(t,h)[0])
        (self.d/'f').write_text('key=2\nkey=1')
        with self.assertRaises(Exception):c.excerpts(t,h)
    def test_rule_delta(self):
        c=object.__new__(Compact);c.plan={'rounds':[{'work':{'a':{}}}]}
        msg=dict(ticket='x',round=1,rules={'one':'keep'})
        self.assertTrue(c.message('a',msg,'')['rules'])
        self.assertFalse(c.message('a',msg,'')['rules'])
        self.assertTrue(c.message('a',msg,'repair')['rules'])



    def test_epoch_isolation(self):
        c=object.__new__(Durable);c.d=self.d;c.epoch=1
        c.send('a',dict(status='handoff'));c.epoch=2
        self.assertFalse(c.hand('a').exists())
    def test_owners(self):
        p=dict(modules={'m':dict(paths=['m'])},rounds=[dict(work={'x':dict(modules=['m'])})]*80)
        rows=[dict(kind='pass',round=i,decisions=[],affected=['m'],edges={},hash='h',base={'i':i},work={'x':dict(owner=str(i))},proof=str(i)) for i in range(1,81)]
        v=ledger(rows,p)
        self.assertEqual(len(v['modules']['m']['maintainers']),80)
        self.assertEqual(v['modules']['m']['maintainers'][-1],[80,'80','80'])



    def test_route(self):
        a=dict(work={'a':dict(writes=['A'])});b=dict(work={'a':dict(writes=['A']),'b':dict(writes=['B'])})
        p=dict(confirmed=True,risk='ordinary',rounds=[a,b,b,b,b])
        self.assertEqual(route(p)['mode'],'single');self.assertEqual(route(p)['through'],1)
        self.assertEqual(route(p,1)['through'],4)
        self.assertEqual(route(dict(p,migration=True))['mode'],'review')
        b['complexity']='high'
        self.assertEqual(route(p,1)['lifetime'],'short')
        b['work']['b']['writes']=['a'];self.assertEqual(route(p,1)['mode'],'split')
    def test_bad_receipt(self):
        with self.assertRaises(Exception):bridge(self.d,'1','x','ticket')



    def test_full(self):
        from concurrent.futures import ThreadPoolExecutor
        r=self.d/'repo';r.mkdir();git(r,'init','-q')
        git(r,'-c','user.name=Test','-c','user.email=t@x.test','commit','--allow-empty','-m','init')
        w=dict(work={k:dict(goal=k,writes=[k],checks=['ok'],modules=[k]) for k in 'xy'},covers=['x','y'],decisions=[])
        p=dict(root=str(r),commit=snapshot(r)['head'],modules={k:dict(paths=[k]) for k in 'xy'},risk='ordinary',confirmed=True,lead='lead',invariants=[],rounds=[w,w,dict(w,handoff=True),w])
        persist(self.d/'plan.json',dump(p));persist(self.d/'accept.py',"import sys,pathlib;assert all((pathlib.Path(sys.argv[1])/x).read_text()==sys.argv[2] for x in 'xy')")
        c=Driver(self.d);c.service.start()
        for ep in (1,2):
            def work(k):
                m=bridge(self.d,ep,k)
                while 'ticket' in m:
                    (r/k).write_text(str(m['round']))
                    m=bridge(self.d,ep,k,m['ticket'],'finished')
                return m['status']
            with ThreadPoolExecutor(3) as pool:
                f=pool.submit(c.execute,90)
                result=list(pool.map(work,'xy'))
                self.assertEqual(result,[f.result()['status']]*2)
            if ep==1:c.service.handoff(1,'new')
        self.assertEqual(c.service.verify()['rounds'],4)
        self.assertEqual(len(c.checkpoint()['history']),4)
    def test_event_policy(self):
        self.assertTrue(awake('handoff'));self.assertFalse(awake('submit'))


if __name__=='__main__':unittest.main()
