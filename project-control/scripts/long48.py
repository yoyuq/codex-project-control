"""Local event-driven maintenance, ordinary approved clones only."""
from engine42 import *
import ast
def awake(event):
    return event in {'blocked','drift','handoff','closed','scope','timeout'}
class Journal:
    def __init__(self,d):
        self.d=Path(d).resolve(strict=True)
    @contextlib.contextmanager
    def transaction(self):
        with contextlib.closing(sqlite3.connect(local(self.d,'events.db'),timeout=240)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('create table if not exists history(i integer primary key,p text,h text unique)')
            rows=[];prev='0'*64
            for i,p,h in db.execute('select * from history order by i'):
                r=json.loads(p)
                check(i==len(rows)+1 and sha(p.encode())==h and r['prev']==prev,'broken journal')
                rows.append(r);prev=h
            def emit(kind,**data):
                nonlocal prev
                r=dict(prev=prev,at=now(),kind=kind,wake=awake(kind),**data)
                p=dump(r);prev=sha(p.encode())
                db.execute('insert into history values(?,?,?)',(len(rows)+1,p,prev))
                rows.append(r)
                return r
            yield rows,emit
    def notifications(self,cursor=0):
        with self.transaction() as (rows,_):
            check(0<=cursor<=len(rows),'stale cursor')
            return dict(cursor=len(rows),events=[(i+1,r['kind']) for i,r in enumerate(rows) if i>=cursor and r['wake']])


def graph(root,modules):
    links={k:set(v.get('uses',[])) for k,v in modules.items()}
    names={}
    for k,v in modules.items():
        check(links[k]<=modules.keys(),'unknown dependency')
        for f in v['paths']:
            local(root,f)
            if f.endswith('.py'):
                name=f[:-3].replace('/','.').removesuffix('.__init__')
                check(name not in names,'duplicate path');names[name]=k
    for k,v in modules.items():
        for f in v['paths']:
            p=local(root,f)
            if not p.is_file() or not f.endswith('.py'):continue
            for n in ast.walk(ast.parse(p.read_bytes())):
                if isinstance(n,ast.ImportFrom):
                    pre=n.module or ''
                    if n.level:
                        pre='.'.join(f.split('/')[:-n.level]+([pre] if pre else []))
                    imports=[pre]+[pre+'.'+a.name for a in n.names]
                elif isinstance(n,ast.Import):imports=[a.name for a in n.names]
                else:continue
                links[k].update(names[x] for x in imports if x in names and names[x]!=k)
    return {k:sorted(v) for k,v in links.items()}
def impact(edges,changed):
    out=set(changed);check(out<=edges.keys(),'unknown module')
    while True:
        more={k for k,v in edges.items() if set(v)&out}-out
        if not more:return sorted(out)
        out.update(more)
def coverage(edges,changed,tests):
    touches=impact(edges,changed)
    check(set(touches)<=set(tests),'missing regression coverage '+str(set(touches)-set(tests)))
    return touches

def memory(rows):
    active={};issues={};owners={}
    for r in rows:
        if r['kind']!='pass':continue
        for d in r['decisions']:
            key=d['key']
            check(bool(d['why'].strip()) and bool(d['rule'].strip()),'empty decision')
            check(d.get('replaces')==(active.get(key) or {}).get('round'),'stale decision')
            active[key]=dict(d,round=r['round'])
        for i in r.get('issues',[]):
            old=issues.get(i['key'],{}).get('state')
            check((old,i['state']) in [(None,'open'),('open','fixed'),('fixed','open')],'bad issue transition')
            issues[i['key']]=dict(i,round=r['round'])
        for k,v in r['work'].items():owners[k]=[v['owner'],r['round']]
    return dict(active=active,issues=issues,owners=owners)
def packet(rows,plan,i,lane):
    cycle=plan['rounds'][i]
    task=cycle['work'][lane];m=memory(rows)
    scope=set(task.get('needs',[])+task['modules'])
    rules={k:d['rule'] for k,d in m['active'].items() if scope.intersection(d['modules'])}
    risks={k:d['note'] for k,d in m['issues'].items() if d['state']=='open'}
    card=dict(round=i+1,goal=task['goal'],writes=task['writes'],checks=task['checks'],invariants=plan['invariants'],rules=rules,risks=risks)
    check(len(dump(card).encode())<=4200,'split packet; cannot drop requirements')
    return card

def validate_wave(root,plan,w):
    occupied=set()
    check(w['work'],'no work')
    for lane,t in w['work'].items():
        check(re.fullmatch('[a-z][a-z0-9_-]{0,32}',lane) and t['writes'] and t['checks'] and t['goal'],'invalid work')
        allowed={x for m in t['modules'] for x in plan['modules'][m]['paths']}
        for f in t['writes']:
            path=local(root,f)
            check(f in allowed and f.casefold() not in occupied,'overlap or unknown path')
            occupied.add(f.casefold())
    return occupied
def filehash(root,files):
    return {f:digest(local(root,f)) for f in files}
def phase(rows):
    i=sum(r['kind']=='pass' for r in rows)
    tail=rows[1+max([n for n,r in enumerate(rows) if r['kind'] in ('pass','retry','reset')]+[-1]):]
    return i,{r['lane']:r for r in tail if r['kind']=='lease'},{r['lane']:r for r in tail if r['kind']=='submit'}
def reconcile(root,base,w,subs):
    check(subs.keys()==w['work'].keys(),'awaiting workers')
    post=snapshot(root)
    diff=set(changes(base,post))
    check(diff<=set().union(*(set(t['writes']) for t in w['work'].values())),'out of scope')
    for k,t in w['work'].items():
        check(subs[k]['hashes']==filehash(root,t['writes']),'changed after submit')
        check(diff.intersection(t['writes']),'empty lane')
    return post
class Service(Journal):
    def __init__(self,d):
        super().__init__(d)
        self.plan=read(local(self.d,'plan.json'))
        self.root=Path(self.plan['root']).resolve(strict=True)
        self.test=local(self.d,'accept.py')
        self.lock=sha(dump([self.plan,digest(self.test),filehash(Path(__file__).parent,['long48.py','engine42.py','core.py','journal34.py']),str(self.root)]).encode())
    def start(self):
        p=self.plan
        check(p.get('confirmed') is True and p.get('risk')=='ordinary' and not p.get('migration') and not p.get('breaking'),'managed approval required')
        check(not any((q/'.control').exists() for q in [self.root,*self.root.parents]) and not self.d.is_relative_to(self.root),'unsafe state')
        edges=graph(self.root,p['modules']);sim=[]
        check(0<len(p['rounds'])<=500,'invalid rounds')
        for i,w in enumerate(p['rounds']):
            validate_wave(self.root,p,w)
            coverage(edges,[m for t in w['work'].values() for m in t['modules']],w['covers'])
            for lane in w['work']:packet(sim,p,i,lane)
            sim.append(dict(kind='pass',round=i+1,work={},decisions=w['decisions'],issues=w.get('issues',[])))
        memory(sim)
        with self.transaction() as (rows,emit):
            b=snapshot(self.root)
            check(not rows and b==dict(head=p['commit'],files={}) and not git(self.root,'diff','--cached','--name-only'),'dirty or initialized')
            emit('start',lock=self.lock,base=b,lead=p['lead'],epoch=1,edges=edges)
        return 'ready'
    def context(self,rows):
        check(rows and rows[0]['lock']==self.lock,'seal drift')
        i,leases,subs=phase(rows)
        lead=next(r for r in reversed(rows) if 'epoch' in r and 'lead' in r)
        base=next(r['base'] for r in reversed(rows) if 'base' in r)
        return i,leases,subs,lead,base
    def claim(self,lane,owner,epoch):
        with self.transaction() as (rows,emit):
            i,leases,subs,lead,b=self.context(rows)
            check(int(epoch)==lead['epoch'] and rows[-1]['kind'] not in ('blocked','closed'),'stale or blocked')
            check(lane not in leases and re.fullmatch(r'[\w.-]{1,80}',owner),'busy or invalid')
            if not leases and rows[-1]['kind'] not in ('retry','reset'):check(snapshot(self.root)==b,'version drift')
            card=packet(rows,self.plan,i,lane)
            ticket=uuid.uuid4().hex[:16]
            emit('lease',lane=lane,owner=owner,ticket=ticket,size=len(dump(card).encode()),round=i+1)
            return dict(card,ticket=ticket)
    def submit(self,lane,ticket,note):
        with self.transaction() as (rows,emit):
            i,leases,subs,lead,b=self.context(rows)
            check(lane in leases and lane not in subs and leases[lane]['ticket']==ticket,'stale ticket')
            w=self.plan['rounds'][i];note=clean(note);check(note,'invalid note')
            subs[lane]=emit('submit',lane=lane,owner=leases[lane]['owner'],round=i+1,note=note,hashes=filehash(self.root,w['work'][lane]['writes']))
            if len(subs)<len(w['work']):return dict(status='waiting',round=i+1)
            post=reconcile(self.root,b,w,subs)
            edges=graph(self.root,self.plan['modules'])
            affected=coverage(edges,[m for t in w['work'].values() for m in t['modules']],w['covers'])
            proof=self.d/(ticket+'.log')
            try:
                res=subprocess.run([sys.executable,'-I','-B',str(self.test),str(self.root),str(i+1)],cwd=self.d,timeout=190,capture_output=True,env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','TMP','TEMP','USERPROFILE','WINDIR','COMSPEC','PATHEXT')})
                ok=res.returncode==0;data=res.stdout+res.stderr
            except (OSError,subprocess.TimeoutExpired) as exc:ok=False;data=str(exc).encode()
            persist(proof,data.decode('utf8','replace'))
            check(post==snapshot(self.root) and Service(self.d).lock==self.lock,'drift in test')
            rec=dict(round=i+1,proof=proof.name,hash=digest(proof),work={k:dict(owner=v['owner'],note=v['note']) for k,v in subs.items()},edges=edges,affected=affected)
            if not ok:
                retry=sum(r['kind']=='retry' and r['round']==i+1 for r in rows)<self.plan.get('retries',1)
                state='retry' if retry else 'blocked'
                emit(state,**rec)
                return dict(status=state,tail=data.decode('utf8','replace')[-700:])
            emit('pass',base=post,decisions=w['decisions'],issues=w.get('issues',[]),**rec)
            if i+1==len(self.plan['rounds']):emit('closed')
            return dict(status='pass',round=i+1)

    def audit(self,rows):
        i,leases,subs,lead,b=self.context(rows)
        for r in rows:
            if 'proof' in r:check(digest(local(self.d,r['proof']))==r['hash'],'changed evidence')
        check(not leases and snapshot(self.root)==b and not git(self.root,'diff','--cached','--name-only'),'pending or dirty')
        return i,lead,b
    def handoff(self,epoch,new):
        with self.transaction() as (rows,emit):
            i,lead,b=self.audit(rows)
            check(int(epoch)==lead['epoch'] and re.fullmatch(r'[\w.-]{1,80}',new) and new!=lead['lead'] and rows[-1]['kind']=='pass','not a clean boundary')
            emit('handoff',lead=new,epoch=int(epoch)+1,round=i,version=sha(dump(b).encode()))
            return dict(round=i,epoch=int(epoch)+1,lead=new,rules={k:v['rule'] for k,v in memory(rows)['active'].items()})
    def recover(self,epoch,stopped):
        with self.transaction() as (rows,emit):
            i,leases,_,lead,b=self.context(rows)
            check(stopped=='confirmed-stopped' and int(epoch)==lead['epoch'] and leases and rows[-1]['kind'] in ('lease','submit'),'invalid recovery')
            allow={f for k in leases for f in self.plan['rounds'][i]['work'][k]['writes']}
            check(set(changes(b,snapshot(self.root)))<=allow,'unexpected files')
            emit('reset',lead=lead['lead'],epoch=int(epoch)+1,round=i+1)
            return dict(epoch=int(epoch)+1)
    def verify(self):
        with self.transaction() as (rows,_):
            i,lead,b=self.audit(rows)
            check(i==len(self.plan['rounds']) and rows[-1]['kind']=='closed','incomplete')
            return dict(rounds=i,events=len(rows),version=sha(dump(b).encode()),root=sha(dump(rows[-1]).encode()),lead=lead['lead'],epoch=lead['epoch'])

    def advance(self,lane,ticket,note,limit='420'):
        result=self.submit(lane,ticket,note)
        self.render()
        if result['status']=='waiting':
            end=time.monotonic()+min(int(limit),900)
            while time.monotonic()<end:
                with self.transaction() as (rows,_):
                    state=next((r for r in rows if r.get('round')==result['round'] and r['kind'] in ('pass','retry','blocked','reset')),None)
                    if state:
                        result['status']=state['kind'];break
                time.sleep(1)
            else:return dict(status='timeout',round=result['round'])
        return result
    def brief(self):
        with self.transaction() as (rows,_):
            self.context(rows)
            notes=[dict(ticket=str(r['round'])+'-'+lane,module=lane,note=t['note']) for r in rows if r['kind']=='pass' for lane,t in r['work'].items()]
            v=pack36.pack(notes,{'rules':self.plan['invariants']},cache=self.d/'summary.cache',enabled=self.plan.get('localModel',False))
            v.update(memory=memory(rows),seq=len(rows))
            persist(self.d/'brief.json',dump(v))
            return dict(engine=v['engine'],count=len(notes))
    def render(self):
        with self.transaction() as (rows,_):
            i,l,s,lead,b=self.context(rows);m=memory(rows)
            edges=next(r['edges'] for r in reversed(rows) if 'edges' in r)
            lines=[self.plan.get('title','RC48'),f"完成 {i}/{len(self.plan['rounds'])}　·　任期 {lead['epoch']}　·　总控 {lead['lead']}　·　{rows[-1]['kind']}",'基线 '+b['head'],'最近更新 '+rows[-1]['at']]
            groups={'当前规则':[k+' · '+v['rule']+' / '+v['why'] for k,v in m['active'].items()],'模块与上游':[k+' ← '+(', '.join(v) or '无')+' · '+', '.join(self.plan['modules'][k]['paths']) for k,v in edges.items()],'在途任务':[k+' · '+v['owner']+(' 已提交' if k in s else ' 待回执') for k,v in l.items()],'缺陷':[k+' · '+v['state']+' · '+v['note'] for k,v in m['issues'].items()]}
            for r in reversed(rows):
                if 'proof' in r:
                    groups['第 '+str(r['round'])+' 轮 · '+r['kind']+' · '+r['proof']]=[k+' / '+v['owner']+' · '+v['note'] for k,v in r['work'].items()]+['影响 '+', '.join(r['affected']),'SHA256 '+r['hash']]+[d['key']+' · '+d['rule']+' · '+d['why'] for d in r.get('decisions',[])]
            groups['事件回放']=[str(j+1)+'　'+r['at'][:19]+' UTC　'+r['kind']+'　'+r.get('owner',r.get('lead','')) for j,r in reversed(list(enumerate(rows)))]
            persist(self.d/'progress.md','# '+'\n\n'.join(lines)+'\n'+''.join('## '+k+'\n'+''.join('- '+x+'\n' for x in v) for k,v in groups.items() if v))
            h=html.escape
            page="""<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>RC48 · 项目维护</title><style>body{background:#f3f5f3;color:#133c36;font:15px/1.65 system-ui;margin:24px auto;max-width:1050px;padding:0 14px;overflow-wrap:anywhere}header{background:#113f38;color:white;border-radius:19px;padding:26px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(375px,100%),1fr));gap:14px}article{background:white;border:1px solid #d8e5de;padding:20px;border-radius:14px}h2{font-size:17px;color:#087864;margin:0}input{padding:13px;border:1px solid #b8cfc5;border-radius:9px;width:100%;margin:16px 0}progress{width:100%;accent-color:#ffce83}p{margin:7px 0}</style><header>RC48　/　持续维护<h1>"""+h(lines[0])+'</h1>'+'<br>'.join(map(h,lines[1:]))+f'<progress value={i} max={len(self.plan["rounds"])}></progress></header>'
            page+="""<input type=search placeholder="筛选模块、负责人、任务或事件" oninput="for(let a of document.querySelectorAll('article'))a.hidden=!a.textContent.toLowerCase().includes(this.value.toLowerCase())"><main>"""
            persist(self.d/'progress.html',page+''.join('<article><h2>'+h(k)+'</h2>'+''.join('<p>'+h(x)+'</p>' for x in v)+'</article>' for k,v in groups.items() if v)+'</main></html>')
            return dict(done=i,events=len(rows),state=rows[-1]['kind'])
if __name__=='__main__':
    d,op,*args=sys.argv[1:]
    check(op in 'start claim advance brief verify render handoff recover notifications'.split(),'operation')
    s=Service(d)
    if op=='notifications' and args:args[0]=int(args[0])
    result=getattr(s,op)(*args)
    if op in ('start','claim','handoff','recover'):s.render()
    print(dump(result))
    if isinstance(result,dict) and result.get('status') in ('timeout','blocked','retry','reset'):sys.exit(3)

