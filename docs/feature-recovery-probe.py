"""Offline real OS recovery test against official local backend."""
import contextlib,json,os,signal,sqlite3,subprocess,sys,tempfile,time
from pathlib import Path

def run(product, destination, scenario):
    root=destination/scenario;root.mkdir(parents=True)
    source=root/'fixture';source.mkdir()
    env={**os.environ,'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_ALLOW_PROTOCOL':'file','GIT_TERMINAL_PROMPT':'0','PYTHONDONTWRITEBYTECODE':'1'}
    def call(*a):
        return subprocess.check_output(a,cwd=source,env=env,text=True).strip()
    call('git','init','-q');(source/'demo.py').write_text('CASE = 1\n')
    call('git','add','demo.py');call('git','-c','user.name=CPC Test','-c','user.email=local@example.invalid','commit','-qm','fixture')
    commit=call('git','rev-parse','HEAD')
    plan=root/'plan.json';admitted=root/'admitted.json';accept=root/'accept.py'
    jobs=[{'id':i,'deps':[],'op':'acceptance','patch':None,'paths':[],'contract':f'fixture:{i}'} for i in ('a-kill','b-keep')]
    if scenario=='patch-denied':
        jobs[0].update(op='patch',patch='a'*64,paths=['demo.py'])
    plan.write_text(json.dumps({'jobs':jobs}));admitted.write_text(json.dumps({'source_commit':commit,'status':'admitted_proposal_not_executed','cards':[]}))
    accept.write_text('import demo\nassert demo.CASE == 1\n')
    barriers=root/'barriers';patches=root/'patches';barriers.mkdir();patches.mkdir();state=root/'state'
    timeout='5' if scenario=='bounded' else '3'
    argv=[sys.executable,'-B','-m','roadmap.feature_execute','--backend','local-subprocess','--',str(source),str(plan),str(state),'--patches',str(patches),'--python',sys.executable,'--acceptance',str(accept),'--admitted',str(admitted),'--barriers',str(barriers),'--timeout',timeout]
    if scenario!='default':
        argv+=['--retry-replay-safe','a-kill']
    active=[]
    def query(query):
        try:
            with sqlite3.connect(state/'scheduler.db') as c:return list(c.execute(query))
        except sqlite3.Error:return []
    def attempts():
        return query('select job,ticket,status,result from attempts order by rowid')
    def events():
        return query('select kind,job,ticket,data from audit order by seq')
    def wait(predicate,seconds=8):
        t=time.monotonic()+seconds
        while time.monotonic()<t:
            if v:=predicate():return v
            time.sleep(.025)
        raise RuntimeError(f'{scenario} timed out; {attempts()}')
    def pid_for(ticket):
        marker=state/ticket/'started'
        if not marker.is_file():return
        try:
            pid=int(marker.read_text());proc=Path(f'/proc/{pid}');args=(proc/'cmdline').read_bytes().split(b'\0')
            if proc.stat().st_uid==os.getuid() and b'roadmap.feature_worker' in args and str(marker.parent).encode() in args:return pid
        except (ValueError,FileNotFoundError):pass
    def start(name):
        with (root/(name+'.out')).open('w') as f:
            p=subprocess.Popen(argv,cwd=product,env=env,stdout=f,stderr=subprocess.STDOUT)
        active.append(p);return p
    sig=[]
    try:
        (barriers/'b-keep').touch()
        p=start('initial')
        if scenario=='patch-denied':
            assert p.wait(4)==2 and 'patch retries are prohibited' in (root/'initial.out').read_text()
            assert not (state/'scheduler.db').exists()
            return {'scenario':scenario,'invariant':'write job rejected before scheduler database created'}
        a,b=wait(lambda:r if len(r:=attempts())==2 else None)
        old=a[1];unrelated=b[1]
        worker=wait(lambda:pid_for(old))
        if scenario=='live-uncertain':
            assert p.wait(8)==2
            assert json.loads(attempts()[0][3])['reason']=='worker_loss_unconfirmed'
            (barriers/'a-kill').touch()
            wait(lambda:(state/old/'receipt.json').is_file())
            assert json.loads((state/old/'receipt.json').read_text())['status']=='passed'
            assert start('late-restart').wait(8)==2 and attempts()[0][2]=='failed'
            assert any(e[:3]==('ignored_late_timeout_ticket','a-kill',old) for e in events())
        else:
            os.kill(worker,signal.SIGKILL);sig.append(worker);p.kill()
            assert p.wait(3)==-signal.SIGKILL
            wait(lambda:(state/unrelated/'receipt.json').is_file())
            if scenario=='bounded':
                restart=start('restart')
                second=wait(lambda:r[-1][1] if len(r:=attempts())==3 else None)
                new_pid=wait(lambda:pid_for(second));os.kill(new_pid,signal.SIGKILL);sig.append(new_pid)
                assert restart.wait(12)==2
                assert json.loads(attempts()[-1][3])['reason']=='retry_budget_exhausted'
                assert start('last-restart').wait(4)==2 and len(attempts())==3
            else:
                (barriers/'a-kill').touch()
                rc=start('restart').wait(8)
                if scenario=='default':
                    assert rc==2 and len(attempts())==2 and attempts()[0][2]=='failed'
                else:
                    assert rc==0 and len(attempts())==3 and attempts()[0][2]=='retry_abandoned'
                    second=attempts()[-1][1]
                    assert old!=second and attempts()[-1][2]=='passed'
                    # Controlled delayed ingress: exact retired ticket and fingerprint,
                    # deliberately injected; the killed worker did not send this file.
                    req=json.loads((state/old/'request.json').read_text())
                    (state/old/'receipt.json').write_text(json.dumps({k:req[k] for k in ('job','ticket','fingerprint')}|{'status':'failed'}))
                    assert start('stale-restart').wait(4)==0
                    assert attempts()[-1][1:3]==(second,'passed')
                    assert any(e[:3]==('ignored_stale_retry_ticket','a-kill',old) for e in events())
        assert len([e for e in events() if e[0:2]==('launch','b-keep')])==1 and attempts()[1][1:3]==(unrelated,'passed')
        return {'scenario':scenario,'argv':argv,'fixture':commit,'killed_os_pids':sig,'attempts':attempts(),'events':events(),'exits':[p.returncode for p in active]}
    finally:
        for p in active:
            if p.poll() is None:p.kill();p.wait()
        for _,ticket,_,_ in attempts():
            if pid:=pid_for(ticket):
                with contextlib.suppress(ProcessLookupError):os.kill(pid,signal.SIGKILL)

if __name__=='__main__':
    product=Path(sys.argv[1]).resolve();destination=Path(sys.argv[2]).resolve()
    results=[run(product,destination,s) for s in ('default','retry','live-uncertain','bounded','patch-denied')]
    for backend,rc in (('dot-native',69),('dot-host-relay',76)):
        p=subprocess.run([sys.executable,'-B','-m','roadmap.feature_execute','--backend',backend],cwd=product,capture_output=True,text=True)
        assert p.returncode==rc and json.loads(p.stdout)['started'] is False
        results.append({'scenario':backend,'rc':rc,'response':json.loads(p.stdout)})
    (destination/'verified.json').write_text(json.dumps(results,indent=2))
    print('7 scenario groups passed: '+', '.join(r['scenario'] for r in results))
