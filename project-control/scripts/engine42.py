"""Event driven maintenance for an approved disposable Git checkout. No model service or CLI."""
from pathlib import Path
import sys,os,json,sqlite3,subprocess,time,uuid,datetime,contextlib,html,re,hashlib
from core import local,check,dump,sha
from journal34 import clean
import pack36,local35

def read(p):return json.loads(p.read_text('utf-8-sig'))
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def persist(p,text):
    tmp=p.with_name('.'+uuid.uuid4().hex)
    tmp.write_bytes(text.encode())
    os.replace(tmp,p)
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def git(root,*args):
    return subprocess.check_output(['git','-c','core.fsmonitor=false','-c','core.hooksPath=NUL','-C',str(root),*args],stderr=subprocess.PIPE)
def snapshot(root):
    head=git(root,'rev-parse','HEAD').decode().strip()
    files=set((git(root,'diff','--no-ext-diff','--name-only','-z','HEAD')+git(root,'ls-files','--others','--exclude-standard','-z')).decode().split('\0'))-{''}
    out={}
    for name in sorted(files):
        p=local(root,name)
        out[name]=digest(p) if p.is_file() else None
    return dict(head=head,files=out)
def changes(a,b):
    check(a['head']==b['head'],'HEAD changed')
    missing=object()
    return sorted(k for k in a['files'].keys()|b['files'].keys() if a['files'].get(k,missing)!=b['files'].get(k,missing))
def validate(root,s):
    check(s.get('confirmed') is True and s.get('risk')=='ordinary' and not s.get('migration') and not s.get('breaking'),'requires managed approval')
    check(not any((p/'.control').exists() for p in [root,*root.parents]),'controlled project')
    tasks=s['tasks'];check(0<len(tasks)<=500,'empty or oversized plan')
    seen=set()
    for k,t in tasks.items():
        check(re.fullmatch('[a-z][a-z0-9_-]{0,39}',k) and t['module'] in s['modules'],'invalid task')
        check(t.get('writes') and t['checks'] and t['goal'] and set(t['deps'])<=tasks.keys(),'incomplete contract')
        for f in t['writes']:local(root,f)
        check(len({f.casefold() for f in t['writes']})==len(t['writes']),'alias')
        check(len(dump([s['invariants'],t]).encode())<=4800,'shrink scope, no truncation')
    while len(seen)<len(tasks):
        more={k for k,t in tasks.items() if set(t['deps'])<=seen}-seen
        check(more,'cycle');seen.update(more)
def ordered(s,done):
    return [k for k,t in s['tasks'].items() if k not in done and set(t['deps'])<=done]
def pick(s,available):
    if len(available)<2 or not s.get('localModel'):return available[0],'rules'
    candidates=[{'id':k,'note':s['tasks'][k]['module']+' '+s['tasks'][k]['goal'][:110]} for k in sorted(available)[:8]]
    try:
        ranked,m=local35.select(s['priority'],candidates)
        k=ranked[0]['id'];check(k in available,'unknown task')
        return k,'gguf'
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):return available[0],'fallback'
class Engine:
    def __init__(self,folder):
        self.dir=Path(folder).resolve(strict=True)
        self.spec=read(self.dir/'plan.json')
        self.root=Path(self.spec['root']).resolve(strict=True)
        self.test=self.dir/'accept.py'
        self.lock=sha(dump([digest(self.dir/'plan.json'),digest(self.test),digest(Path(__file__)),str(self.root)]).encode())
        self.db=local(self.dir,'state.db')
    @contextlib.contextmanager
    def tx(self):
        with contextlib.closing(sqlite3.connect(self.db,timeout=60)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, data TEXT NOT NULL, hash TEXT UNIQUE)')
            db.execute('CREATE TABLE IF NOT EXISTS state(id INTEGER PRIMARY KEY,data TEXT)')
            item=db.execute('SELECT data FROM state WHERE id=1').fetchone()
            state=json.loads(item[0]) if item else {}
            if state:
                check(state['lock']==self.lock,'frozen plan, engine or tests changed')
                seq,row,h=db.execute('SELECT seq,data,hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
                check(seq==state['seq'] and sha(row.encode())==h and json.loads(row)['state']==sha(dump(state).encode()),'state drift')
            self.con=db
            yield state
    def log(self,s,event,**data):
        row=self.con.execute('SELECT hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
        s['seq']=s.get('seq',0)+1
        content=dump(dict(event=event,at=now(),seq=s['seq'],parent=row[0] if row else self.lock,state=sha(dump(s).encode()),**data))
        self.con.execute('INSERT INTO events VALUES(?,?,?)',(s['seq'],content,sha(content.encode())))
        self.con.execute('INSERT OR REPLACE INTO state VALUES(1,?)',(dump(s),))
    def start(self):
        validate(self.root,self.spec)
        check(not self.dir.is_relative_to(self.root),'state must live outside repo')
        with self.tx() as s:
            check(not s,'already initialized')
            base=snapshot(self.root)
            check(not base['files'] and base['head']==self.spec['commit'],'dirty or wrong version')
            s.update(lock=self.lock,base=base,done={},active=None,errors={},epoch=1)
            self.log(s,'init',head=base['head'])
        return self.render()
    def claim(self,owner):
        check(re.fullmatch(r'[\w.-]{1,64}',owner),'invalid owner')
        with self.tx() as s:
            check(s and not s['active'],'busy or not initialized')
            check(snapshot(self.root)==s['base'],'untracked version change')
            keys=ordered(self.spec,set(s['done']))
            if not keys:return dict(status='done')
            check(not any(s['errors'].get(k,0)>self.spec.get('retries',1) for k in keys),'repair budget exhausted')
            k,via=pick(self.spec,keys)
            t=self.spec['tasks'][k]
            ticket=uuid.uuid4().hex[:16]
            card=dict(id=k,ticket=ticket,owner=owner,epoch=s['epoch'],version=sha(dump(s['base']).encode()),requires=t['deps'],task=t['goal'],files=t['writes'],checks=t['checks'],rules=self.spec['invariants'])
            check(len(dump(card).encode())<=5600,'packet too large')
            s['active']=dict(card=card,status='working',at=now())
            self.log(s,'dispatch',id=k,owner=owner,ticket=ticket,via=via,bytes=len(dump(card).encode()))
        self.render()
        return card
    def complete(self,ticket,note):
        note=clean(note);check(note,'invalid or sensitive note')
        with self.tx() as s:
            a=s.get('active')
            check(a and a['status']=='working' and a['card']['ticket']==ticket,'stale ticket')
            card=a['card'];k=card['id'];t=self.spec['tasks'][k]
            post=snapshot(self.root)
            diff=changes(s['base'],post)
            check(set(diff)<=set(t['writes']),'out-of-scope '+str(diff))
            check(all(local(self.root,n).is_file() for n in t['writes']),'missing output')
            check(diff or t.get('reviewOnly'),'empty delivery')
            attempt=s['errors'].get(k,0)
            a.update(status='checking',at=now())
            self.log(s,'check',id=k,ticket=ticket,changed=diff)
        env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','PATHEXT','USERPROFILE','SYSTEMROOT','TMP','TEMP','COMSPEC','WINDIR','LOCALAPPDATA','PROGRAMFILES','PROGRAMFILES(X86)')}
        env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1')
        try:
            p=subprocess.run([sys.executable,'-I','-B',str(self.test),str(self.root),k],cwd=self.dir,env=env,capture_output=True,timeout=self.spec.get('timeout',210))
            output=p.stdout+p.stderr;ok=p.returncode==0
        except (OSError,subprocess.TimeoutExpired) as e:output=str(e).encode();ok=False
        proof=self.dir/(ticket+('-'+str(attempt) if attempt else '')+'.log')
        with proof.open('xb') as f:f.write(output)
        with self.tx() as s:
            a=s['active']
            check(a and a['card']==card and a['status']=='checking' and s['epoch']==card['epoch'],'lost lease')
            check(Engine(self.dir).lock==self.lock,'frozen check changed')
            check(post==snapshot(self.root),'changes during acceptance')
            rec=dict(id=k,owner=card['owner'],ticket=ticket,note=note,files=diff,proof=digest(proof),proofName=proof.name,version=sha(dump(post).encode()))
            if ok:
                s['done'][k]=rec;s['active']=None;s['base']=post
            else:
                s['errors'][k]=s['errors'].get(k,0)+1
                a['status']='working' if s['errors'][k]<=self.spec.get('retries',1) else 'blocked'
                a['at']=now()
            self.log(s,'accepted' if ok else 'failed',**rec)
            ready=ordered(self.spec,set(s['done']))
        self.render()
        return dict(task=k,passed=ok,proof=proof.name,next=ready if ok else [],tail=output.decode('utf8','replace')[-450:] if not ok else '')
    def handoff(self,expected,owner):
        check(re.fullmatch(r'[\w.-]{1,64}',owner),'owner')
        with self.tx() as s:
            check(s and s['epoch']==expected and not s['active'] and snapshot(self.root)==s['base'],'busy or stale handoff')
            s['epoch']+=1;s['lead']=owner
            self.log(s,'handoff',owner=owner,epoch=s['epoch'])
        return self.render()
    def recover(self,ticket):
        with self.tx() as s:
            a=s['active'];check(a and a['card']['ticket']==ticket and a['status'] in ('checking','working'),'invalid recovery')
            check(set(changes(s['base'],snapshot(self.root)))<=set(a['card']['files']),'dirty')
            a['card']['ticket']=uuid.uuid4().hex[:16];a['status']='working';a['at']=now()
            self.log(s,'recover',old=ticket,new=a['card']['ticket'])
            return a['card']
    def verify(self):
        with self.tx() as s:
            last=self.lock
            for i,(raw,h) in enumerate(self.con.execute('SELECT data,hash FROM events ORDER BY seq'),1):
                d=json.loads(raw)
                check(d['seq']==i and d['parent']==last and sha(raw.encode())==h,'broken event chain')
                if 'proof' in d:check(digest(local(self.dir,d['proofName']))==d['proof'],'evidence changed')
                last=h
            check(s and i==s['seq'] and not s['active'] and len(s['done'])==len(self.spec['tasks']) and snapshot(self.root)==s['base'],'unfinished or stale')
            return dict(events=i,root=last,version=sha(dump(s['base']).encode()))
    def status(self):
        with self.tx() as s:
            check(s,'not initialized')
            a=s['active']
            return dict(epoch=s['epoch'],lead=s.get('lead'),done=list(s['done']),active=a['card']['id'] if a else None,status=a['status'] if a else 'idle',ready=[] if a else ordered(self.spec,set(s['done'])),failures=s['errors'],seq=s['seq'])
    def render(self):
        with self.tx() as s:
            events=[json.loads(r[0]) for r in self.con.execute('SELECT data FROM events ORDER BY seq')]
            active=s['active'];lines=['# '+self.spec['title'],'','版本 '+s['base']['head']+' · 任期 '+str(s['epoch'])+' · 已验收 '+str(len(s['done']))+'/'+str(len(self.spec['tasks'])),'']
            for k,t in self.spec['tasks'].items():
                current=active and active['card']['id']==k
                rec=s['done'].get(k,{})
                who=active['card']['owner'] if current else rec.get('owner','—')
                label='已验收' if rec else active['status'] if current else '待执行' if set(t['deps'])<=set(s['done']) else '等待前置任务'
                lines+=['### '+k+' / '+t['module']+' · '+label+' · '+who,t['goal'],'依赖 '+', '.join(t['deps'])+'  |  文件 '+', '.join(t['writes']),rec.get('note',''),'']
            lines+=['## 事件记录']+[f"{x['seq']}  {x['at']}  {x['event']}  {x.get('id','')}  {x.get('owner','')}" for x in events]
            text='\n'.join(lines)
            persist(self.dir/'progress.md',text)
            persist(self.dir/'progress.html','<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width"><style>body{margin:4vw auto;padding:0 5vw;max-width:1000px;background:#f6f5ef;color:#17463e}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:16px/1.8 system-ui}</style><pre>'+html.escape(text)+'</pre>')
        return self.status()
    def brief(self):
        with self.tx() as s:
            rows=[json.loads(r[0]) for r in self.con.execute('SELECT data FROM events ORDER BY seq')]
        notes=[dict(ticket=x['ticket'],module=self.spec['tasks'][x['id']]['module'],note=('未通过 ' if x['event']=='failed' else '')+x['note']) for x in rows if 'note' in x]
        v=pack36.pack(notes,{'rules':self.spec['invariants']},cache=self.dir/'summary.cache',enabled=self.spec.get('localModel',False))
        v['status']=self.status()
        persist(self.dir/'brief.json',dump(v));return v
if __name__=='__main__':
    try:
        e=Engine(sys.argv[1]);op=sys.argv[2]
        check(op in ('start','claim','complete','status','verify','render','brief','handoff','recover'),'unknown operation')
        args=sys.argv[3:]
        if op=='handoff':args[0]=int(args[0])
        result=getattr(e,op)(*args);print(dump(result))
        if result.get('passed') is False:sys.exit(3)
    except Exception as ex:print('STOP',str(ex)[:450]);sys.exit(2)

