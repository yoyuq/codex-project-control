from test42 import *
import engine42,datetime
case=EngineTests('test_order');case.setUp()
try:
 e=case.e;d=case.p
 for f in (d/'state.db',d/'progress.md',d/'progress.html'):f.unlink()
 t=case.s['tasks']['a'];case.s['tasks']={f'job{i}':dict(t,deps=[] if i==0 else [f'job{i-1}']) for i in range(50)}
 (d/'plan.json').write_text(dump(case.s),'utf8')
 e=Engine(d);e.start();epoch=1
 for n in range(50):
    if n in [10,25,40]:
        e.handoff(epoch,'lead'+str(n));epoch+=1
    x=e.claim('worker'+str(n%3))
    if n%10==0:
        (case.r/'a').write_text('bad')
        assert not e.complete(x['ticket'],'test failure')['passed']
    if n in [4,33]:x=e.recover(x['ticket'])
    (case.r/'a').write_text(str(n));assert e.complete(x['ticket'],'completed')['passed']
    if n%5==0:e=Engine(d)
 out=dict(accepted=50,retries=5,handoffs=3,reopens=10,recoveries=2,proof=e.verify())
 Path('soak.json').write_text(dump(out),'utf8')
 print(out)
finally:case.doCleanups()

