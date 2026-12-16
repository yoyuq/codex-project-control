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
    check(isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',s),'编号须为短英文、数字或横线')
    return s

def local(base,name):
    check(isinstance(name,str) and 0<len(name)<240 and not re.search(r'[\\:*?"<>|\x00-\x1f]',name),'路径非法')
    p=base
    for part in name.split('/'):
        check(part not in ('','.','..') and not part.endswith((' ','.')) and part.lower() not in ('.git','.control','.codex','.agents','node_modules','agents.md') and not part.lower().startswith('.env'),'路径或敏感文件受限')
        p=p/part
        check(not p.is_symlink() and not p.is_junction() and not p.is_reserved(),'链接或保留名不可用')
    check(p.resolve().is_relative_to(base.resolve()),'路径越界')
    return p

def stamp(root,files):
    result={}
    for name in sorted(set(files)):
        p=local(root,name)
        check(not p.exists() or p.is_file(),'只接受文件')
        result[name]=sha(p.read_bytes()) if p.exists() else None
    return result

def scan(root):
    files=[]
    for path in root.rglob('*'):
        check(not path.is_symlink() and not path.is_junction(),'候选含链接')
        if path.is_file():files.append(path.relative_to(root).as_posix())
    return stamp(root,files)

def route(p):
    return __import__('strategy').level(p)['mode']

def validate(root,p):
    __import__('isolation').validate(p)
    __import__('coordinator').validate(p)
    check(not p.get('unknown'), '原因未知，先只读定位，不得直接派发写入')
    check(p.get('goal') and p.get('stop') and p.get('direction') and p.get('tasks'),'缺目标、方向、终点或任务')
    check(type(p.get('budget')) is int and p['budget']>0,'需正数预算')
    check(p.get('risk') in ('普通','迁移','破坏兼容','高'),'风险未标明')
    if p['risk']!='普通' or p.get('migration') or p.get('breaking'):check(p.get('review') and p.get('rollback') and p.get('human'),'高风险需要复核、回退与人工验收')
    if p.get('unknown'):check(len(p['tasks'])==1,'先由一个任务定位')
    cap=p.get('parallel',1)
    check(type(cap) is int and cap in (1,2),'并行上限只能为1或2')
    if cap>1:
        check(p.get('delivery','inline')=='inline','并行只适用于隔离文本候选')
        check(type(p.get('reserve')) is int and p['reserve']>0,'并行需声明每项预计用量')
    req=p['requirements']
    check(req and all(v.strip() and ident(k) for k,v in req.items()),'需求为空')
    check(set(p['hard'])<=req.keys(),'禁令编号不明')
    check(isinstance(p.get('factScope',{}),dict),'factScope 应为对象')
    for ref,scope in p.get('factScope',{}).items():
        check(ref in p.get('facts',[]) and isinstance(scope,list) and scope and set(scope)<=p['tasks'].keys(),'工程依据作用域无效')
    covered=set(); results=set();graph={}; names={}; contracts={}
    all_tests={name.casefold() for t in p['tasks'].values() for name in t['tests']}
    for key,t in p['tasks'].items():
        check(not any(name.casefold() in all_tests for name in t['writes']),'其他任务的测试文件也必须只读')
        ident(key);ident(t['module'])
        check(t['result'].strip() and t['result'] not in results,'交付为空或重复')
        results.add(t['result'])
        check(t['model']=='default' or re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]*',t['model']),'模型名称错误')
        check(t['ac'] and t['tests'] and t.get('writes') and all(x.strip() for x in t['ac']),'缺验收、测试或写入边界')
        check(set(p['hard'])<=set(t['refs'])<=req.keys(),'缺少全局禁令或需求编号无效')
        covered.update(t['refs'])
        from adapters import validate_tests,bind
        validate_tests(p,t)
        bind(t)
        check(set(t['writes']).isdisjoint(t['reads']),'不能修改只读输入')
        for n in t['writes']+t['reads']:
            f=local(root,n)
            check(names.setdefault(n.casefold(),n)==n,'路径大小写别名冲突')
            if n in t['reads']: check(f.is_file(),'输入不存在 '+n)
        if t.get('outputMode')=='patch':check(all(local(root,n).is_file() for n in t['writes']),'局部修改要求所有目标已存在')
        check(set(t.get('rewrite',[]))<=set(t['writes']),'仅允许省略已明确重写的产物')
        graph[key]=set(t['deps'])
        check(graph[key]<=p['tasks'].keys(),'前置任务缺失')
        contracts[key]=set(t.get('contracts',[]))
    check(covered==req.keys(),'需求覆盖不完整')
    prior={}
    for key in TopologicalSorter(graph).static_order():
        prior[key]=set(graph[key])
        for dep in graph[key]:prior[key]|=prior[dep]
        a=p['tasks'][key]
        for other in prior.keys()-prior[key]-{key}:
            b=p['tasks'][other]
            overlap=(set(a['writes'])&set(b['writes']+b['reads']))|(set(b['writes'])&set(a['reads']))|(contracts[key]&contracts[other])
            check(not overlap,'并行路径或契约冲突，请合并或声明依赖 '+str(overlap))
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
        check(not self.home.is_symlink() and not self.home.is_junction(),'控制目录不可为链接')
        self.db=self.home/'data.sqlite'
        for x in (self.db,self.home/'views',self.home/'candidates'):
            check(not x.is_symlink() and not x.is_junction(),'拒绝链接控制目录')
    def init(self,title,controller='main',model='未知',owner=None,mission=None):
        if mission is not None:__import__('mission').validate(mission)
        check(isinstance(owner,str) and owner not in ('00'*32,'01'+'00'*31) and re.fullmatch('[0-9a-f]{64}',owner),'必须固定所有者公钥')
        cap=authority.fingerprint(self.token)
        self.home.mkdir(exist_ok=True)
        check(not self.db.exists(),'已有项目，禁止覆盖')
        with self.tx('建档',initial=dict(mission=mission,cap=cap,owner=owner,head={},versionId=uid(),version=VERSION,root=str(self.root),title=title,project=uid(),epoch=1,
                  controller=controller,model=model,rev=0,rounds=[],attempts={},usage={},facts={},prefs={},seq=0)) as s:pass
    @contextmanager
    def tx(self,op,initial=None):
        check(initial is not None or self.db.is_file(),'先 init')
        c=sqlite3.connect(self.db,timeout=15 if op else getattr(self,'read_timeout',15))
        try:
            c.execute('BEGIN IMMEDIATE')
            if initial:
                c.execute('CREATE TABLE state(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT)')
                c.execute('CREATE TABLE log(seq INTEGER PRIMARY KEY,at TEXT,op TEXT,detail TEXT)')
                s=initial
            else:s=json.loads(c.execute('SELECT data FROM state').fetchone()[0])
            check(s['version']==VERSION and s['root']==str(self.root),'版本或项目路径不符，请先验证迁移')
            if op and not initial:
                if op not in ('总控交接','交接认知核对','执行回报','宿主计量'):
                    authority.access(s,self.token,s['epoch'])
                if s.get('journal'):
                    check(op in ('撤销未完成操作','提交版本','执行回报','宿主计量','总控交接','交接认知核对'),'请先恢复中断操作')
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
        check(all(t['model']!='auto' for t in p['tasks'].values()),'请先 route_plan 解析模型')
        check(p.get('delivery','inline') in ('inline','workspace'),'选择有效交付模式')
        with self.tx('展示计划') as s:
            if expected_seq is not None:check(s['seq']==expected_seq,'规划期间项目已变化')
            import mission
            p=mission.align(self,s,p)
            __import__('peer').validate(s,p)
            p=dict(p,sessions=__import__('lifecycle').bind(self,s,p))
            import scheduler
            scheduler.attribution(dict(s,rounds=s['rounds']+[dict(rev=s['rev']+1,plan=p)]))
            from versions import ensure_head
            ensure_head(self,s)
            check(p.get('integration','candidate') in ('candidate','workspace'),'合入策略不明')
            from knowledge import validate as validate_life
            validate_life(s,p)
            from ledger import contract_guard
            import adapters
            p=dict(p,boundRules=contract_guard(s,p),guideText={k:adapters.bind(t) for k,t in p['tasks'].items() if t.get('guides')},gitBase=adapters.git_state(self.root) if p.get('git') else None)
            if s['rounds']:
                old=s['rounds'][-1]
                if old['state']=='已验收':
                    check(old.get('published'),'上一轮尚未合入，先 integrate 或签署 discard')
                elif old['state'] not in ('已回退','已放弃'):old['state']='已替代'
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
            check(len(facts)==len(p.get('facts',[])),'引用未知事实')
            for f in facts.values():check(f['files']==stamp(self.root,f['files']),'依赖过期')
            h=sha(dump([s['project'],s['rev'],p,baseline,facts,s['versionId']]).encode())
            s['rounds'].append(dict(parent=s['versionId'],controller=s['controller'],plan=p,hash=h,state='待确认',base=baseline,facts=facts,mode=route(p),rev=s['rev'],created=now()))
            s['_detail']=dict(hash=h,mode=route(p))
            return h
    def approve(self,h,ref):
        check(isinstance(ref,str) and ref.strip() and len(ref)<=180,'必须提供用户批准引用')
        with self.tx('整轮批准') as s:
            __import__('peer').guard(s)
            __import__('mission').guard(s)
            r=s['rounds'][-1]
            check(r['hash']==h and r['state']=='待确认','已失效、已批准或摘要错误')
            check(stamp(self.root,r['base'])==r['base'],'基线已经变化')
            self.check_binding(s,r)
            ref=authority.verify(s,'approve',ref)
            check(not any(x.get('approval')==ref for x in s['rounds'][:-1]),'不得复用旧批准引用')
            r.update(state='已批准',approval=ref)
            s['_detail']=dict(hash=h,ref=ref)
    def pause(self):
        with self.tx('暂停') as s:
            r=s['rounds'][-1]
            check(r['state'] in ('已批准','待确认','待体验'),'当前状态不可暂停')
            r['state']='已请求暂停' if any(a['rev']==s['rev'] and a['state']=='执行中' for a in s['attempts'].values()) else '已暂停'
    def takeover(self,epoch,controller,model,signature=''):
        with self.tx('总控交接') as s:
            authority.transfer(self,s,epoch,controller,model,signature)
    def adopt(self,tid,h,epoch):
        with self.tx('接管任务') as s:
            authority.access(s,self.token,epoch)
            r=s['rounds'][-1]
            self.guard(s,r)
            a=s['attempts'][tid]
            check(r['hash']==h and a['rev']==s['rev'] and a['state']=='待接管','没有对应的待接管任务')
            for parent in a['parents'].values():
                check(self.evidence_valid(s['attempts'][parent]),'请先接管并复验上游')
            check(scan(Path(a['folder']))==a['returnStamp'],'接管前候选变化')
            a.update(state='待复验',adoptedEpoch=epoch,adoptedBy=s['controller'])
            s['_detail']=dict(ticket=tid,fromEpoch=a['epoch'],hash=h)
    def integrate(self,h,epoch,signature=''):
        from versions import begin
        return begin(self,h,epoch,signature)
    def rollback(self,h,epoch,signature):
        from versions import begin
        return begin(self,h,epoch,signature,True)
    def discard(self,h,epoch,signature):
        with self.tx('放弃候选') as s:
            authority.access(s,self.token,epoch)
            r=s['rounds'][-1]
            check(r['state']=='已验收' and not r.get('published') and h==r['hash'],'不可放弃')
            auth=authority.verify(s,'discard',signature)
            r.update(state='已放弃',acceptedSnapshot=False)
            s['_detail']=dict(hash=h,authorization=auth)
    def fact(self,key,desc,files):
        with self.tx('登记依据') as s:
            data=stamp(self.root,files)
            check(data and all(data.values()),'事实必须有可查证文件')
            s['facts'][ident(key)]=dict(text=desc,files=data)
    def pref(self,key,text,scope):
        with self.tx('偏好调整') as s:
            check(scope in ('project','next','revoke'),'偏好范围错误')
            if scope=='revoke':
                s['prefs'].pop(key,None)
                s.setdefault('revoked',{})[ident(key)]=s['seq']+1
            else:s['prefs'][ident(key)]=dict(text=text,rev=s['rev']+1 if scope=='next' else None)
    def evidence_valid(self,a):
        try:return a['state']=='复验通过' and a.get('proof') and scan(Path(a['folder']))==a['proof']['files']
        except (OSError,ValueError):return False
    def guard(self,s,r):
        __import__('mission').guard(s)
        check(r['state']=='已批准' and r.get('approval'),'无当前批准')
        self.check_binding(s,r)
    def check_binding(self,s,r):
        __import__('mission').guard(s)
        from versions import ensure_head
        ensure_head(self,s)
        if s.get('mission'):
            __import__('integration').bind(self,r)
            check(r['plan']['missionId']==__import__('mission').digest(s['mission']),'总纲已变')
            check(__import__('review').inspect(self,s,r['plan'])==r['plan']['critique'],'工程关联发生变化，重新核查')
        __import__('experience').validate_fresh(s,r['plan'])
        if r['plan'].get('gitBase'):
            from adapters import git_state
            check(git_state(self.root)==r['plan']['gitBase'],'Git 分支或提交变化')
        check(r['parent']==s['versionId'],'前序版本已变化')
        check(sha(dump([s['project'],r['rev'],r['plan'],r['base'],r['facts'],r['parent']]).encode())==r['hash'],'批准绑定内容发生改变')
        check(stamp(self.root,r['base'])==r['base'],'源文件变化，需修订')
        for v in r['facts'].values():check(stamp(self.root,v['files'])==v['files'],'依据已失效')
    def claim(self,key,h,epoch):
        with self.tx('领取') as s:
            from lean import ready_group
            check(not ready_group(s,s['rounds'][-1]),'首批需使用 wave 一次领取')
            return self._claim(s,key,h,epoch)
    def claim_group(self,h,epoch):
        import lean
        folders=[]
        try:
            with self.tx('组合领取') as s:
                r=s['rounds'][-1]
                check(lean.ready_group(s,r),'没有可组合的首批任务')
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
        check(r['hash']==h and epoch==s['epoch'],'轮次或总控失效')
        p=r['plan'];t=p['tasks'][key]
        if s.get('mission'):__import__('steer').prevent(s,t)
        active=[x for x in s['attempts'].values() if x['rev']==s['rev']]
        check(not any(a['state']=='阻塞' and a.get('feedback') in ('RISK','CONFLICT') for a in active),'关键异议未解决')
        prev=sorted([a for a in active if a['task']==key],key=lambda x:x['seq'])
        check(not prev or prev[-1]['state']=='失败','已领取或待核实')
        check(len(prev)<=min(1,p.get('retries',0)),'停止重复修复')
        inflight=sum(x['state']=='执行中' for x in s['attempts'].values())
        continuing=group and any(a.get('group')==group for a in active)
        check(continuing or inflight<p.get('parallel',1),'已达到并发上限')
        from scheduler import budget
        if not continuing:
            if s.get('window'):
                from host import checkpoint
                checkpoint(s)
            budget(s,p)
            __import__('coordinator').before_claim(s,r,key)
            if p.get('formalTrial') is True:
                limit=__import__('isolation').remaining(s)
                check(limit['managementLeft']>=0 and limit['left']>0,'全量管理或工程额度不足')
        from adapters import ready
        ready(t['tests'])
        if p.get('delivery','inline')=='inline':
            src={n:local(self.root,n).read_text(encoding='utf8') for n in t['reads']+t['writes'] if n not in t.get('rewrite',[]) and local(self.root,n).exists()}
            for name,spec in t.get('excerpts',{}).items():src[name]=__import__('lean').excerpt(local(self.root,name).read_bytes().decode('utf8'),spec)
            check(len(dump(src))<=24576,'内联输入过大，先拆分')
        ticket=uid()
        folder=Path(tempfile.mkdtemp(prefix='control-'+ticket+'-')).resolve()
        if folders is not None:folders.append(folder)
        check(not folder.is_relative_to(self.root),'隔离目录必须在项目外')
        for name in t['reads']+t['writes']:
            src=local(self.root,name)
            if src.exists():
                dest=local(folder,name);dest.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(src,dest)
        base=scan(folder)
        check(all(r['base'][n]==base.get(n) for n in t['reads']+t['writes']),'复制时基线已变化')
        parents={}
        for dep in t['deps']:
            a=next((x for x in active if x['task']==dep and self.evidence_valid(x)),None)
            check(a,'依赖未验收或证据失效')
            parents.update(a['parents']);parents[dep]=a['ticket']
        for dep,tid in sorted(parents.items(),key=lambda x:s['attempts'][x[1]]['seq']):
            a=s['attempts'][tid]
            check(self.evidence_valid(a),'上游证据过期')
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
        if prev:card['prior_failure']=prev[-1].get('reason','见前次验收失败')
        if p.get('delivery','inline')=='inline':
            packed={n:local(folder,n).read_text(encoding='utf8') for n in t['reads']+t['writes'] if n not in t.get('rewrite',[]) and local(folder,n).exists()}
            for name,spec in t.get('excerpts',{}).items():packed[name]=__import__('lean').excerpt(local(folder,name).read_bytes().decode('utf8'),spec)
            check(len(dump(packed))<=24576,'合入上游后上下文过大')
        check(len(dump(card))<=2400,'精简任务或拆分，禁止截断')
        s['attempts'][ticket]=dict(originCap=s['cap'],controller=s['controller'],ticket=ticket,rev=s['rev'],seq=s['seq']+1,card=card,task=key,epoch=epoch,
            folder=str(folder),base=scan(folder),state='执行中',started=now(),parents=parents,model='未知')
        s['_detail']=dict(task=key,ticket=ticket)
        return ticket,folder,card
    def returned(self,tid,sid,usage,model='未知',feedback='ACCEPT',reason='',local_only=False):
        with self.tx('执行回报') as s:
            check(not s['attempts'][tid].get('group'),'请完整提交组合回执')
            self._returned(s,tid,sid,usage,model,feedback,reason,local_only)
    def return_group(self,tickets,sid,usage,model,feedback,reason,local_only=False):
        with self.tx('组合回报') as s:
            group=s['attempts'][tickets[0]].get('group')
            check(group and len(tickets)==2 and set(tickets)=={t for t,a in s['attempts'].items() if a.get('group')==group},'组合不完整')
            for i,tid in enumerate(tickets):
                self._returned(s,tid,sid,usage,model,feedback,reason,local_only,i>0)
                if i:
                    s['attempts'][tid]['costTicket']=tickets[0]
                    s['attempts'][tid]['unknown']=s['attempts'][tickets[0]].get('unknown',False)
            s['_detail']=dict(group=group,tickets=tickets,feedback=feedback)
    def _returned(self,s,tid,sid,usage,model,feedback,reason,local_only,shared=False):
        a=s['attempts'][tid]
        check(authority.fingerprint(self.token)==a['originCap'],'回执未关联原派单凭据')
        check(a['state']=='执行中','已回报')
        check(feedback in ('ACCEPT','RISK','BLOCKED','BETTER_OPTION','CONFLICT','NEED_CONTEXT','FAILED'),'无效状态')
        r=s['rounds'][-1]
        if not local_only and not shared:
            if sid and sid not in s['usage']:
                record(s['usage'],sid,0,ZERO,owner=str(a['rev']))
                record(s['usage'],sid,1,usage,owner=str(a['rev']))
                a['unknown']=sid in summarize(s['usage'])['missing']
            else:a['unknown']=True
        if feedback=='BETTER_OPTION' or feedback=='RISK' or feedback=='BLOCKED' or feedback=='CONFLICT' or feedback=='NEED_CONTEXT':
            r0=s['rounds'][a['rev']-1]
            r0.setdefault('issues',[]).append(dict(ticket=tid,feedback=feedback,action={'BETTER_OPTION':'比较备选','RISK':'隔离','BLOCKED':'核实阻塞','CONFLICT':'冻结冲突','NEED_CONTEXT':'补充依据'}[feedback]))
        state='待复验' if feedback=='ACCEPT' else '失败' if feedback=='FAILED' else '阻塞'
        if a['rev']!=s['rev'] or r['state']!='已批准':state='已隔离'
        if state=='待复验':
            try:a['returnStamp']=scan(Path(a['folder']))
            except (ValueError,OSError):state='失败'
            if state=='待复验' and a['epoch']!=s['epoch']:state='待接管'
        reason=__import__('journal34').reason(reason,a['task'],bool(a.get('group')))
        a.update(state=state,feedback=feedback,workerNote=reason,reason=reason,sid=sid,model=model,ended=now(),offline=local_only)
        s['_detail']=dict(ticket=tid,status=state,feedback=feedback)
    def verify(self,tid,expected_epoch=None):
        with self.tx('独立复验') as s:
            authority.access(s,self.token,expected_epoch)
            r=s['rounds'][-1];self.guard(s,r)
            a=s['attempts'][tid]
            check(a['rev']==s['rev'] and a['state']=='待复验','无匹配的待复验产物')
            root=Path(a['folder']);t=r['plan']['tasks'][a['task']]
            try:
                files=scan(root)
                check(files==a['returnStamp'],'回报后候选发生变化')
                changed={k for k in set(files)|set(a['base']) if files.get(k)!=a['base'].get(k)}
                check(changed<=set(t['writes']) and set(t['writes'])<=files.keys(),'越界修改或缺少交付')
                check(changed,'候选无改动')
                proof=run_tests(root,t['tests'])
                check(files==scan(root),'测试期间内容变化')
                a.update(state='复验通过',proof=proof)
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                a.update(state='失败',reason=str(exc)[:280])
            s['_detail']=dict(ticket=tid,status=a['state'])
            return a['state']
    def finish(self,h,human='',expected_epoch=None):
        with self.tx('集成验收') as s:
            authority.access(s,self.token,expected_epoch)
            r=s['rounds'][-1]
            check(r['hash']==h,'计划摘要不匹配')
            if human:check(r['state']=='待体验','先完成集成测试并等待体验确认')
            if r['state']=='待体验':
                __import__('integration').require(self,r)
                __import__('review').verify(self,r)
                human=authority.verify(s,'experience',human)
                check(scan(Path(r['candidate']))==r['proof']['files'],'体验候选发生变化')
                r['state']='已批准'
            self.guard(s,r)
            p=r['plan'];rows=[x for x in s['attempts'].values() if x['rev']==s['rev'] and self.evidence_valid(x)]
            check(set(x['task'] for x in rows)==p['tasks'].keys(),'有任务没有有效证据')
            target=self.home/'candidates'/uid()
            target.mkdir(parents=True)
            for name,v in r['base'].items():
                if v:
                    dest=local(target,name);dest.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copyfile(local(self.root,name),dest)
            check(stamp(target,r['base'])==r['base'],'集成基线漂移')
            tests=set()
            for a in sorted(rows,key=lambda a:a['seq']):
                t=p['tasks'][a['task']]; tests.update(t['tests'])
                for name in t['writes']:
                    dest=local(target,name);dest.parent.mkdir(exist_ok=True,parents=True)
                    shutil.copyfile(local(Path(a['folder']),name),dest)
                    check(sha(dest.read_bytes())==a['proof']['files'][name],'候选变化')
            result=run_tests(target,sorted(tests))
            if r.get('proof'):check(result['files']==r['proof']['files'],'体验版本已变化')
            r.update(acceptedSnapshot=not p.get('human') or bool(human),candidate=str(target),proof=result,state='待体验' if p.get('human') and not human else '已验收',human=human)
            s['_detail']=dict(status=r['state'],fingerprint=digest_files(result['files']))
            return r['state'],str(target)
    def status(self):
        s=self.read()
        for f in s['facts'].values():
            try:f['state']='已核实' if stamp(self.root,f['files'])==f['files'] else '依据过期'
            except (ValueError,OSError):f['state']='待核实'
        if not s['rounds']:return s
        r=s['rounds'][-1]
        try:
            stale=r.get('published',r['base'])!=stamp(self.root,r['base']) or any(stamp(self.root,x['files'])!=x['files'] for x in r['facts'].values())
            stale |= stamp(self.root,s['head'])!=s['head']
            if r.get('published'):stale=stamp(self.root,s['head'])!=s['head']
            if r['state'] in ('已回退','已放弃'):stale=stamp(self.root,s['head'])!=s['head']
            if 'proof' in r and not r.get('published') and r['state']!='已放弃':stale |= scan(Path(r['candidate']))!=r['proof']['files']
        except (OSError,ValueError):stale=True
        for a in s['attempts'].values():
            if not r.get('proof') and a['rev']==s['rev'] and a['state']=='复验通过' and not self.evidence_valid(a):
                a['state']='证据失效';stale=True
        if stale:r['state']='依据变化 · 待核实'
        if s.get('journal'):r['state']='合入或回退中断 · 待恢复'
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
    check(run.returncode==0 and ok and not re.search(rb'(?m)^# (skipped|todo|fail) [1-9]',run.stdout),'测试未通过 '+sha(data)[:16])
    check(scan(root)==files,'测试改变了候选文件')
    return dict(files=files,command=cmd,exit=run.returncode,outputHash=sha(data),tests=int(ok[1]),at=now())


