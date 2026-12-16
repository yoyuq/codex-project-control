from pathlib import Path
import authority
from contextlib import contextmanager
import hashlib,json,os,re,sqlite3,uuid,datetime,tempfile,shutil,subprocess,time
from graphlib import TopologicalSorter
from meter import record,summarize,ZERO,check

VERSION="2.0.0-rc.54"
def now():return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")
def dump(obj):return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def sha(data):return hashlib.sha256(data).hexdigest()
def uid():return uuid.uuid4().hex[:16]
def atomic(path,text):
    path.parent.mkdir(exist_ok=True,parents=True)
    if path.is_file() and path.read_text(encoding='utf8')==text:return
    tmp=path.with_name('.'+uid()+'.tmp')
    tmp.write_text(text,encoding='utf8')
    try:
        for retry in range(6):
            try:
                os.replace(tmp,path)
                break
            except PermissionError:
                if retry==5:raise
                time.sleep(0.02*(retry+1))
    finally:
        tmp.unlink(missing_ok=True)

def ident(s):
    check(isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',s),'Use a short ID with letters, digits or hyphens')
    return s

def local(base,name):
    check(isinstance(name,str) and 0<len(name)<240 and not re.search(r'[\\:*?"<>|\x00-\x1f]',name),'Invalid path')
    p=base
    for part in name.split('/'):
        check(part not in ('','.','..') and not part.endswith((' ','.')) and part.lower() not in ('.git','.control','.codex','.agents','node_modules','agents.md') and not part.lower().startswith('.env'),'Restricted path or sensitive file')
        p=p/part
        check(not p.is_symlink() and not p.is_junction() and not p.is_reserved(),'Links or reserved names not allowed')
    check(p.resolve().is_relative_to(base.resolve()),'Path outside root')
    return p

def stamp(root,files):
    result={}
    for name in sorted(set(files)):
        p=local(root,name)
        check(not p.exists() or p.is_file(),'Files only')
        result[name]=sha(p.read_bytes()) if p.exists() else None
    return result

def scan(root):
    files=[]
    for path in root.rglob('*'):
        check(not path.is_symlink() and not path.is_junction(),'Candidate contains links')
        if path.is_file():files.append(path.relative_to(root).as_posix())
    return stamp(root,files)

def route(p):
    return __import__('strategy').level(p)['mode']

def validate(root,p):
    __import__('isolation').validate(p)
    __import__('coordinator').validate(p)
    check(not p.get('unknown'), 'Unknown cause, Investigate read-only first, Do not assign writes directly')
    check(p.get('goal') and p.get('stop') and p.get('direction') and p.get('tasks'),'Missing goal, Direction, endpoint or tasks')
    check(type(p.get('budget')) is int and p['budget']>0,'Positive budget required')
    check(p.get('risk') in ('Ordinary','Migration','Breaking','High'),'Unspecified risk')
    if p['risk']!='Ordinary' or p.get('migration') or p.get('breaking'):check(p.get('review') and p.get('rollback') and p.get('human'),'High risk requires review, rollback and human acceptance')
    if p.get('unknown'):check(len(p['tasks'])==1,'Start with one diagnostic task')
    cap=p.get('parallel',1)
    check(type(cap) is int and cap in (1,2),'Concurrency limit must be 1 or 2')
    if cap>1:
        check(p.get('delivery','inline')=='inline','Only isolated text candidates may run in parallel')
        check(type(p.get('reserve')) is int and p['reserve']>0,'Estimate usage for each parallel task')
    req=p['requirements']
    check(req and all(v.strip() and ident(k) for k,v in req.items()),'Empty requirement')
    check(set(p['hard'])<=req.keys(),'Unknown restriction ID')
    check(isinstance(p.get('factScope',{}),dict),'factScope Expected an object')
    for ref,scope in p.get('factScope',{}).items():
        check(ref in p.get('facts',[]) and isinstance(scope,list) and scope and set(scope)<=p['tasks'].keys(),'Invalid evidence scope')
    covered=set(); results=set();graph={}; names={}; contracts={}
    all_tests={name.casefold() for t in p['tasks'].values() for name in t['tests']}
    for key,t in p['tasks'].items():
        check(not any(name.casefold() in all_tests for name in t['writes']),'Other tasks test files must remain read-only')
        ident(key);ident(t['module'])
        check(t['result'].strip() and t['result'] not in results,'Empty or duplicate deliverable')
        results.add(t['result'])
        check(t['model']=='default' or re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*',t['model']),'Invalid model name')
        check(t['ac'] and t['tests'] and t.get('writes') and all(x.strip() for x in t['ac']),'Missing acceptance criteria, test or write scope')
        check(set(p['hard'])<=set(t['refs'])<=req.keys(),'Missing global constraint or invalid requirement ID')
        covered.update(t['refs'])
        from adapters import validate_tests,bind
        validate_tests(p,t)
        bind(t)
        check(set(t['writes']).isdisjoint(t['reads']),'Cannot edit read-only input')
        for n in t['writes']+t['reads']:
            f=local(root,n)
            check(names.setdefault(n.casefold(),n)==n,'Path case collision')
            if n in t['reads']: check(f.is_file(),'Input not found '+n)
        if t.get('outputMode')=='patch':check(all(local(root,n).is_file() for n in t['writes']),'All targets must exist for partial changes')
        check(set(t.get('rewrite',[]))<=set(t['writes']),'Only explicit rewrites can be omitted')
        graph[key]=set(t['deps'])
        check(graph[key]<=p['tasks'].keys(),'Missing prerequisites')
        contracts[key]=set(t.get('contracts',[]))
    check(covered==req.keys(),'Incomplete requirement coverage')
    prior={}
    for key in TopologicalSorter(graph).static_order():
        prior[key]=set(graph[key])
        for dep in graph[key]:prior[key]|=prior[dep]
        a=p['tasks'][key]
        for other in prior.keys()-prior[key]-{key}:
            b=p['tasks'][other]
            overlap=(set(a['writes'])&set(b['writes']+b['reads']))|(set(b['writes'])&set(a['reads']))|(contracts[key]&contracts[other])
            check(not overlap,'Parallel file or contract conflict, Combine or declare dependency '+str(overlap))
    import lean
    lean.validate(p)
    for t in p['tasks'].values():
        for f,spec in t.get('excerpts',{}).items():lean.excerpt(local(root,f).read_bytes().decode('utf8'),spec)
    return stamp(root,names.values())

class Project:
    def __init__(self,root,token=None):
        self.token=token if token is not None else os.getenv('FLOW_TOKEN')
        self.root=Path(root).resolve(strict=True)
        self.home=self.root/'.control'
        check(not self.home.is_symlink() and not self.home.is_junction(),'Control directory cannot be a link')
        self.db=self.home/'data.sqlite'
        for x in (self.db,self.home/'views',self.home/'candidates'):
            check(not x.is_symlink() and not x.is_junction(),'Linked control directory rejected')
    def init(self,title,controller='main',model='Unknown',owner=None,mission=None):
        if mission is not None:__import__('mission').validate(mission)
        check(isinstance(owner,str) and owner not in ('00'*32,'01'+'00'*31) and re.fullmatch('[0-9a-f]{64}',owner),'Pin owner public key')
        cap=authority.fingerprint(self.token)
        self.home.mkdir(exist_ok=True)
        check(not self.db.exists(),'Existing project, Do not overwrite')
        with self.tx('Initialize',initial=dict(mission=mission,cap=cap,owner=owner,head={},versionId=uid(),version=VERSION,root=str(self.root),title=title,project=uid(),epoch=1,
                  controller=controller,model=model,rev=0,rounds=[],attempts={},usage={},facts={},prefs={},seq=0)) as s:pass
    @contextmanager
    def tx(self,op,initial=None):
        check(initial is not None or self.db.is_file(),'First init')
        c=sqlite3.connect(self.db,timeout=15 if op else getattr(self,'read_timeout',15))
        try:
            c.execute('BEGIN IMMEDIATE')
            if initial:
                c.execute('CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT)')
                c.execute('CREATE TABLE log(seq INTEGER PRIMARY KEY,at TEXT,op TEXT,detail TEXT)')
                s=initial
            else:s=json.loads(c.execute('SELECT data FROM state').fetchone()[0])
            check(s['version']==VERSION and s['root']==str(self.root),'Version or project path mismatch, Verify migration first')
            if op and not initial:
                if op not in ('Lead handoff','Handoff comprehension check','Worker report','Host usage'):
                    authority.access(s,self.token,s['epoch'])
                if s.get('journal'):
                    check(op in ('Cancel pending action','Commit version','Worker report','Host usage','Lead handoff','Handoff comprehension check'),'Recover interrupted operation first')
            yield s
            if op:
                s['seq']+=1
                s['updated']=now()
                c.execute('INSERT INTO log VALUES(?,?,?,?)',(s['seq'],s['updated'],op,dump(dict(rev=s['rev'],epoch=s['epoch'],**s.pop('_detail',{})))))
                c.execute('INSERT OR REPLACE INTO state VALUES (1,?)',(dump(s),))
            c.commit()
        finally:c.close()
    def read(self):
        with self.tx(None) as s:return s
    def event(self,op):
        with self.tx(None) as s:
            c=sqlite3.connect(self.db)
            try:return c.execute('select * from log where seq<=? order by seq',(s['seq'],)).fetchall()
            finally:c.close()
    def plan(self,p,expected_seq=None):
        p=__import__('retrieve').compact(self.root,p)
        baseline=validate(self.root,p)
        __import__('strategy').rubric({},p)
        check(all(t['model']!='auto' for t in p['tasks'].values()),'First run route_plan resolve model')
        check(p.get('delivery','inline') in ('inline','workspace'),'Choose a valid delivery mode')
        with self.tx('show the plan') as s:
            if expected_seq is not None:check(s['seq']==expected_seq,'Project changed during planning')
            import mission
            p=mission.align(self,s,p)
            __import__('peer').validate(s,p)
            p=dict(p,sessions=__import__('lifecycle').bind(self,s,p))
            import scheduler
            scheduler.attribution(dict(s,rounds=s['rounds']+[dict(rev=s['rev']+1,plan=p)]))
            from versions import ensure_head
            ensure_head(self,s)
            check(p.get('integration','candidate') in ('candidate','workspace'),'Unknown merge policy')
            from knowledge import validate as validate_life
            validate_life(s,p)
            from ledger import contract_guard
            import adapters
            p=dict(p,boundRules=contract_guard(s,p),guideText={k:adapters.bind(t) for k,t in p['tasks'].items() if t.get('guides')},gitBase=adapters.git_state(self.root) if p.get('git') else None)
            if s['rounds']:
                old=s['rounds'][-1]
                if old['state']=='Accepted':
                    check(old.get('published'),'Previous round not merged, First integrate or sign discard')
                elif old['state'] not in ('Rolled back','Abandoned'):old['state']='Superseded'
            s['rev']+=1
            p=dict(p,preferences=[x['text'] for x in s['prefs'].values() if x['rev'] in (None,s['rev'])])
            import learning
            p['profile']={k:v for k,v in p.get('profile',{}).items() if k not in s['prefs'] or s['prefs'][k]['rev'] not in (None,s['rev'])}
            p['learned']=learning.select(s,p)
            __import__('strategy').prefer(s,p)
            import lean
            lean.validate(p)
            for t in p['tasks'].values():learning.scoped(p,t)
            facts={k:v for k,v in s['facts'].items() if k in p.get('facts',[])}
            check(len(facts)==len(p.get('facts',[])),'Unknown fact referenced')
            for f in facts.values():check(f['files']==stamp(self.root,f['files']),'Expired dependency')
            h=sha(dump([s['project'],s['rev'],p,baseline,facts,s['versionId']]).encode())
            s['rounds'].append(dict(parent=s['versionId'],controller=s['controller'],plan=p,hash=h,state='Awaiting confirmation',base=baseline,facts=facts,mode=route(p),rev=s['rev'],created=now()))
            s['_detail']=dict(hash=h,mode=route(p))
            return h
    def approve(self,h,ref):
        check(isinstance(ref,str) and ref.strip() and len(ref)<=180,'User approval reference required')
        with self.tx('Round approval') as s:
            __import__('peer').guard(s)
            __import__('mission').guard(s)
            r=s['rounds'][-1]
            check(r['hash']==h and r['state']=='Awaiting confirmation','Expired, Already approved or wrong digest')
            check(stamp(self.root,r['base'])==r['base'],'Baseline changed')
            self.check_binding(s,r)
            ref=authority.verify(s,'approve',ref)
            check(not any(x.get('approval')==ref for x in s['rounds'][:-1]),'Old approval reference cannot be reused')
            r.update(state='Approved',approval=ref)
            s['_detail']=dict(hash=h,ref=ref)
    def pause(self):
        with self.tx('Pause') as s:
            r=s['rounds'][-1]
            check(r['state'] in ('Approved','Awaiting confirmation','Awaiting user evaluation'),'Cannot pause in current state')
            r['state']='Pause requested' if any(a['rev']==s['rev'] and a['state']=='Running' for a in s['attempts'].values()) else 'Paused'
    def takeover(self,epoch,controller,model,signature=''):
        with self.tx('Lead handoff') as s:
            authority.transfer(self,s,epoch,controller,model,signature)
    def adopt(self,tid,h,epoch):
        with self.tx('Take over task') as s:
            authority.access(s,self.token,epoch)
            r=s['rounds'][-1]
            self.guard(s,r)
            a=s['attempts'][tid]
            check(r['hash']==h and a['rev']==s['rev'] and a['state']=='Awaiting takeover','No matching task awaiting takeover')
            for parent in a['parents'].values():
                check(self.evidence_valid(s['attempts'][parent]),'Take over and verify upstream first')
            check(scan(Path(a['folder']))==a['returnStamp'],'Candidate changed before takeover')
            a.update(state='Awaiting verification',adoptedEpoch=epoch,adoptedBy=s['controller'])
            s['_detail']=dict(ticket=tid,fromEpoch=a['epoch'],hash=h)
    def integrate(self,h,epoch,signature=''):
        from versions import begin
        return begin(self,h,epoch,signature)
    def rollback(self,h,epoch,signature):
        from versions import begin
        return begin(self,h,epoch,signature,True)
    def discard(self,h,epoch,signature):
        with self.tx('Discard candidate') as s:
            authority.access(s,self.token,epoch)
            r=s['rounds'][-1]
            check(r['state']=='Accepted' and not r.get('published') and h==r['hash'],'Cannot discard')
            auth=authority.verify(s,'discard',signature)
            r.update(state='Abandoned',acceptedSnapshot=False)
            s['_detail']=dict(hash=h,authorization=auth)
    def fact(self,key,desc,files):
        with self.tx('Register evidence') as s:
            data=stamp(self.root,files)
            check(data and all(data.values()),'Facts require a verifiable file')
            s['facts'][ident(key)]=dict(text=desc,files=data)
    def pref(self,key,text,scope):
        with self.tx('Update preferences') as s:
            check(scope in ('project','next','revoke'),'Invalid preference scope')
            if scope=='revoke':
                s['prefs'].pop(key,None)
                s.setdefault('revoked',{})[ident(key)]=s['seq']+1
            else:s['prefs'][ident(key)]=dict(text=text,rev=s['rev']+1 if scope=='next' else None)
    def evidence_valid(self,a):
        try:return a['state']=='Verification passed' and a.get('proof') and scan(Path(a['folder']))==a['proof']['files']
        except (OSError,ValueError):return False
    def guard(self,s,r):
        __import__('mission').guard(s)
        check(r['state']=='Approved' and r.get('approval'),'No current approval')
        self.check_binding(s,r)
    def check_binding(self,s,r):
        __import__('mission').guard(s)
        from versions import ensure_head
        ensure_head(self,s)
        if s.get('mission'):
            __import__('integration').bind(self,r)
            check(r['plan']['missionId']==__import__('mission').digest(s['mission']),'Charter changed')
            check(__import__('review').inspect(self,s,r['plan'])==r['plan']['critique'],'Project relationships changed, Recheck')
        __import__('experience').validate_fresh(s,r['plan'])
        if r['plan'].get('gitBase'):
            from adapters import git_state
            check(git_state(self.root)==r['plan']['gitBase'],'Git Branch or commit changed')
        check(r['parent']==s['versionId'],'Previous version changed')
        check(sha(dump([s['project'],r['rev'],r['plan'],r['base'],r['facts'],r['parent']]).encode())==r['hash'],'Approval binding changed')
        check(stamp(self.root,r['base'])==r['base'],'Source changed, Revision required')
        for v in r['facts'].values():check(stamp(self.root,v['files'])==v['files'],'Basis invalid')
    def claim(self,key,h,epoch):
        with self.tx('Claim') as s:
            from lean import ready_group
            check(not ready_group(s,s['rounds'][-1]),'First batch requires wave claim at once')
            return self._claim(s,key,h,epoch)
    def claim_group(self,h,epoch):
        import lean
        folders=[]
        try:
            with self.tx('Group claim') as s:
                r=s['rounds'][-1]
                check(lean.ready_group(s,r),'No eligible first batch')
                group=uid()
                items=[]
                for key in sorted(r['plan']['tasks']):
                    row=self._claim(s,key,h,epoch,group,folders)
                    items.append(row)
                    s['attempts'][row[0]]['group']=group
                lean.request(r['plan'],items)
                s['_detail']=dict(group=group,tickets=[x[0] for x in items])
                return items
        except Exception:
            for f in folders:
                if f.parent==Path(tempfile.gettempdir()).resolve() and f.name.startswith('control-'):
                    shutil.rmtree(f,ignore_errors=True)
            raise
    def _claim(self,s,key,h,epoch,group=None,folders=None):
        r=s['rounds'][-1]
        self.guard(s,r)
        check(r['hash']==h and epoch==s['epoch'],'Round or lead invalid')
        p=r['plan'];t=p['tasks'][key]
        if s.get('mission'):__import__('steer').prevent(s,t)
        active=[x for x in s['attempts'].values() if x['rev']==s['rev']]
        check(not any(a['state']=='Blocked' and a.get('feedback') in ('RISK','CONFLICT') for a in active),'Unresolved critical objection')
        prev=sorted([a for a in active if a['task']==key],key=lambda x:x['seq'])
        check(not prev or prev[-1]['state']=='Failure','Claimed or unverified')
        check(len(prev)<=min(1,p.get('retries',0)),'Stop repeated repairs')
        inflight=sum(x['state']=='Running' for x in s['attempts'].values())
        continuing=group and any(a.get('group')==group for a in active)
        check(continuing or inflight<p.get('parallel',1),'Concurrency limit reached')
        from scheduler import budget
        if not continuing:
            if s.get('window'):
                from host import checkpoint
                checkpoint(s)
            budget(s,p)
            __import__('coordinator').before_claim(s,r,key)
            if p.get('formalTrial') is True:
                limit=__import__('isolation').remaining(s)
                check(limit['managementLeft']>=0 and limit['left']>0,'Insufficient management or engineering budget')
        from adapters import ready
        ready(t['tests'])
        if p.get('delivery','inline')=='inline':
            src={n:local(self.root,n).read_text(encoding='utf8') for n in t['reads']+t['writes'] if n not in t.get('rewrite',[]) and local(self.root,n).exists()}
            for name,spec in t.get('excerpts',{}).items():src[name]=__import__('lean').excerpt(local(self.root,name).read_bytes().decode('utf8'),spec)
            check(len(dump(src))<=24576,'Inline input too large, Split first')
        ticket=uid()
        folder=Path(tempfile.mkdtemp(prefix='control-'+ticket+'-')).resolve()
        if folders is not None:folders.append(folder)
        check(not folder.is_relative_to(self.root),'Isolation directory must be outside project')
        for name in t['reads']+t['writes']:
            src=local(self.root,name)
            if src.exists():
                dest=local(folder,name);dest.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(src,dest)
        base=scan(folder)
        check(all(r['base'][n]==base.get(n) for n in t['reads']+t['writes']),'Baseline changed during copy')
        parents={}
        for dep in t['deps']:
            a=next((x for x in active if x['task']==dep and self.evidence_valid(x)),None)
            check(a,'Dependency not accepted or evidence invalid')
            parents.update(a['parents']);parents[dep]=a['ticket']
        for dep,tid in sorted(parents.items(),key=lambda x:s['attempts'][x[1]]['seq']):
            a=s['attempts'][tid]
            check(self.evidence_valid(a),'Upstream evidence expired')
            for name in p['tasks'][dep]['writes']:
                if name in t['reads']+t['writes']:
                    target=local(folder,name);target.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(local(Path(a['folder']),name),target)
        import learning
        card=dict(schema='work/1',module=t['module'],deps=t['deps'],ticket=ticket,task=key,goal=p['goal'],constraints={i:p['requirements'][i] for i in t['refs']},
                  facts=[v['text'] for ref,v in r['facts'].items() if key in p.get('factScope',{}).get(ref,[key])],preferences=learning.scoped(p,t),
                  result=t['result'],writes=t['writes'],reads=t['reads'],accept=t['ac'],tests=t['tests'])
        rules={k:p['boundRules'][k] for k in t.get('contracts',[]) if k in p['boundRules']}
        if key in p['guideText']:card['guides']=p['guideText'][key]
        if t.get('approach'):card['approach']=t['approach']
        continuity=p.get('sessions',{}).get(key,{})
        if continuity.get('mode')=='handoff':card['prior']=[continuity['rev'],continuity['task'],continuity['version'][:12]]
        if rules:card['contracts']=rules
        if t.get('role')=='visual':card['design']=p['design']
        if prev:card['prior_failure']=prev[-1].get('reason','See previous acceptance failure')
        if p.get('delivery','inline')=='inline':
            packed={n:local(folder,n).read_text(encoding='utf8') for n in t['reads']+t['writes'] if n not in t.get('rewrite',[]) and local(folder,n).exists()}
            for name,spec in t.get('excerpts',{}).items():packed[name]=__import__('lean').excerpt(local(folder,name).read_bytes().decode('utf8'),spec)
            check(len(dump(packed))<=24576,'Context too large after upstream merge')
        check(len(dump(card))<=2400,'Reduce scope or split, Never truncate')
        s['attempts'][ticket]=dict(originCap=s['cap'],controller=s['controller'],ticket=ticket,rev=s['rev'],seq=s['seq']+1,card=card,task=key,epoch=epoch,
            folder=str(folder),base=scan(folder),state='Running',started=now(),parents=parents,model='Unknown')
        s['_detail']=dict(task=key,ticket=ticket)
        return ticket,folder,card
    def returned(self,tid,sid,usage,model='Unknown',feedback='ACCEPT',reason='',local_only=False):
        with self.tx('Worker report') as s:
            check(not s['attempts'][tid].get('group'),'Submit complete group receipt')
            self._returned(s,tid,sid,usage,model,feedback,reason,local_only)
    def return_group(self,tickets,sid,usage,model,feedback,reason,local_only=False):
        with self.tx('Group report') as s:
            group=s['attempts'][tickets[0]].get('group')
            check(group and len(tickets)==2 and set(tickets)=={t for t,a in s['attempts'].items() if a.get('group')==group},'Incomplete group')
            for i,tid in enumerate(tickets):
                self._returned(s,tid,sid,usage,model,feedback,reason,local_only,i>0)
                if i:
                    s['attempts'][tid]['costTicket']=tickets[0]
                    s['attempts'][tid]['unknown']=s['attempts'][tickets[0]].get('unknown',False)
            s['_detail']=dict(group=group,tickets=tickets,feedback=feedback)
    def _returned(self,s,tid,sid,usage,model,feedback,reason,local_only,shared=False):
        a=s['attempts'][tid]
        check(authority.fingerprint(self.token)==a['originCap'],'Receipt not bound to original assignment')
        check(a['state']=='Running','Reported')
        check(feedback in ('ACCEPT','RISK','BLOCKED','BETTER_OPTION','CONFLICT','NEED_CONTEXT','FAILED'),'Invalid status')
        r=s['rounds'][-1]
        if not local_only and not shared:
            if sid and sid not in s['usage']:
                record(s['usage'],sid,0,ZERO,owner=str(a['rev']))
                record(s['usage'],sid,1,usage,owner=str(a['rev']))
                a['unknown']=sid in summarize(s['usage'])['missing']
            else:a['unknown']=True
        if feedback=='BETTER_OPTION' or feedback=='RISK' or feedback=='BLOCKED' or feedback=='CONFLICT' or feedback=='NEED_CONTEXT':
            r0=s['rounds'][a['rev']-1]
            r0.setdefault('issues',[]).append(dict(ticket=tid,feedback=feedback,action={'BETTER_OPTION':'Compare alternatives','RISK':'Isolate','BLOCKED':'Verify blocker','CONFLICT':'Freeze conflict','NEED_CONTEXT':'Add evidence'}[feedback]))
        state='Awaiting verification' if feedback=='ACCEPT' else 'Failure' if feedback=='FAILED' else 'Blocked'
        if a['rev']!=s['rev'] or r['state']!='Approved':state='Isolated'
        if state=='Awaiting verification':
            try:a['returnStamp']=scan(Path(a['folder']))
            except (ValueError,OSError):state='Failure'
            if state=='Awaiting verification' and a['epoch']!=s['epoch']:state='Awaiting takeover'
        reason=__import__('journal34').reason(reason,a['task'],bool(a.get('group')))
        a.update(state=state,feedback=feedback,workerNote=reason,reason=reason,sid=sid,model=model,ended=now(),offline=local_only)
        s['_detail']=dict(ticket=tid,status=state,feedback=feedback)
    def verify(self,tid,expected_epoch=None):
        with self.tx('Independent verification') as s:
            authority.access(s,self.token,expected_epoch)
            r=s['rounds'][-1];self.guard(s,r)
            a=s['attempts'][tid]
            check(a['rev']==s['rev'] and a['state']=='Awaiting verification','No matching pending deliverable')
            root=Path(a['folder']);t=r['plan']['tasks'][a['task']]
            try:
                files=scan(root)
                check(files==a['returnStamp'],'Candidate changed after report')
                changed={k for k in set(files)|set(a['base']) if files.get(k)!=a['base'].get(k)}
                check(changed<=set(t['writes']) and set(t['writes'])<=files.keys(),'Out-of-scope change or missing output')
                check(changed,'Unchanged candidate')
                proof=run_tests(root,t['tests'])
                check(files==scan(root),'Content changed during testing')
                a.update(state='Verification passed',proof=proof)
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                a.update(state='Failure',reason=str(exc)[:280])
            s['_detail']=dict(ticket=tid,status=a['state'])
            return a['state']
    def finish(self,h,human='',expected_epoch=None):
        with self.tx('Integration acceptance') as s:
            authority.access(s,self.token,expected_epoch)
            r=s['rounds'][-1]
            check(r['hash']==h,'Plan digest mismatch')
            if human:check(r['state']=='Awaiting user evaluation','Finish integration tests and wait for user evaluation')
            if r['state']=='Awaiting user evaluation':
                __import__('integration').require(self,r)
                __import__('review').verify(self,r)
                human=authority.verify(s,'experience',human)
                check(scan(Path(r['candidate']))==r['proof']['files'],'Evaluation candidate changed')
                r['state']='Approved'
            self.guard(s,r)
            p=r['plan'];rows=[x for x in s['attempts'].values() if x['rev']==s['rev'] and self.evidence_valid(x)]
            check(set(x['task'] for x in rows)==p['tasks'].keys(),'Missing valid task evidence')
            target=self.home/'candidates'/uid()
            target.mkdir(parents=True)
            for name,v in r['base'].items():
                if v:
                    dest=local(target,name);dest.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copyfile(local(self.root,name),dest)
            check(stamp(target,r['base'])==r['base'],'Integration baseline drift')
            tests=set()
            for a in sorted(rows,key=lambda a:a['seq']):
                t=p['tasks'][a['task']]; tests.update(t['tests'])
                for name in t['writes']:
                    dest=local(target,name);dest.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copyfile(local(Path(a['folder']),name),dest)
                    check(sha(dest.read_bytes())==a['proof']['files'][name],'Candidate changed')
            result=run_tests(target,sorted(tests))
            if r.get('proof'):check(result['files']==r['proof']['files'],'Evaluation version changed')
            r.update(acceptedSnapshot=not p.get('human') or bool(human),candidate=str(target),proof=result,state='Awaiting user evaluation' if p.get('human') and not human else 'Accepted',human=human)
            s['_detail']=dict(status=r['state'],fingerprint=digest_files(result['files']))
            return r['state'],str(target)
    def status(self):
        s=self.read()
        for f in s['facts'].values():
            try:f['state']='Verified' if stamp(self.root,f['files'])==f['files'] else 'Basis expired'
            except (ValueError,OSError):f['state']='Unverified'
        if not s['rounds']:return s
        r=s['rounds'][-1]
        try:
            stale=r.get('published',r['base'])!=stamp(self.root,r['base']) or any(stamp(self.root,x['files'])!=x['files'] for x in r['facts'].values())
            stale |= stamp(self.root,s['head'])!=s['head']
            if r.get('published'):stale=stamp(self.root,s['head'])!=s['head']
            if r['state'] in ('Rolled back','Abandoned'):stale=stamp(self.root,s['head'])!=s['head']
            if 'proof' in r and not r.get('published') and r['state']!='Abandoned':stale |= scan(Path(r['candidate']))!=r['proof']['files']
        except (OSError,ValueError):stale=True
        for a in s['attempts'].values():
            if not r.get('proof') and a['rev']==s['rev'] and a['state']=='Verification passed' and not self.evidence_valid(a):
                a['state']='Evidence invalid';stale=True
        if stale:r['state']='Basis changed · Unverified'
        if s.get('journal'):r['state']='Merge or rollback interrupted · Recovery pending'
        return s

def digest_files(files):return sha(dump(files).encode())
def run_tests(root,tests):
    import adapters
    return adapters.run(root,tests,run_node)

def run_node(root,tests):
    files=scan(root)
    cmd=['node','--permission','--allow-fs-read=.','--test-isolation=none','--test','--test-reporter=tap',*['./'+f for f in tests]]
    env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','TEMP','TMP','COMSPEC','PATHEXT')}
    run=subprocess.run(cmd,cwd=root,capture_output=True,timeout=60,env=env)
    data=run.stdout+run.stderr
    ok=re.search(rb'(?m)^# pass ([1-9]\d*)\s*$',run.stdout)
    check(run.returncode==0 and ok and not re.search(rb'(?m)^# (skipped|todo|fail) [1-9]',run.stdout),'Tests failed '+sha(data)[:16])
    check(scan(root)==files,'Tests changed candidate files')
    return dict(files=files,command=cmd,exit=run.returncode,outputHash=sha(data),tests=int(ok[1]),at=now())


