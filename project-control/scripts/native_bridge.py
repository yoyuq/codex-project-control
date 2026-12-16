"""Local controller and external native-agent transport, without a nested controller."""
from core import check,sha,dump,Path,now,stamp,scan,ZERO
import os,uuid,json,datetime,authority,host,runner,lean,desk,views
def current():
    sid=os.getenv('CODEX_THREAD_ID','')
    check(sid and str(uuid.UUID(sid))==sid,'Missing current Codex thread')
    return sid

def identity(s,epoch):
    check(epoch==s['epoch'] and s['controller']==current(),'Wrong session or term')
    return s['controller']

def attach(c,title,owner,mission,mode):
    check(mode in ('full','daily'),'Select dedicated or daily accounting')
    sid=current()
    model,_=host.snapshot({'controller':sid})
    if not c.db.exists():c.init(title,sid,model,owner,mission)
    s=c.read()
    identity(s,s['epoch'])
    authority.access(s,c.token,s['epoch'])
    check(s['owner']==owner and s['mission']==mission and s['title']==title and s['model']==model,'Project mismatch, Use handoff protocol')
    if not s.get('window'):host.start(c,s['epoch'],mode=='full')
    else:check(s['window']['full']==(mode=='full'),'Cannot change accounting basis')
    return dict(controller=sid,epoch=s['epoch'],model=model,mode=mode,releaseEligible=mode=='full')

def pulse(c,epoch):
    with c.tx('Main session checkpoint') as s:
        identity(s,epoch)
        u=host.checkpoint(s)
        s['_detail']=dict(total=u['total'],full=s['window']['full'])
        return dict(known=u['total'],full=s['window']['full'],seq=s['seq']+1)

def run(c,args):
    cmd=args.op
    if cmd=='here':
        mission=json.loads(Path(args.file).read_text('utf-8-sig'))
        check(isinstance(mission,dict),'Project charter required')
        return attach(c,args.title,args.owner,mission,args.mode)
    if cmd=='pulse':return pulse(c,args.epoch)
    return transport(c,args)

def send(c,key,h,epoch):
    s=c.read()
    identity(s,epoch)
    r=s['rounds'][-1]
    p=r['plan']
    check(s.get('window') and s['window']['sid']==current(),'Lead usage not started')
    check(p.get('delivery','inline')=='inline','Native dispatch accepts text candidates only')
    check(p.get('transport')!='readonly','Read-only plan must use run or wave')
    keys=list(p['tasks']) if key=='@batch' else [key]
    check(all(p['tasks'][k]['model'] in ('gpt-6.2-sol','gpt-6.3-astra') for k in keys),'Explicit approval of native model required')
    rows=c.claim_group(h,epoch) if key=='@batch' else [c.claim(key,h,epoch)]
    tickets=[x[0] for x in rows]
    try:
        prompt=scoped_prompt(p,rows)
        model=p['tasks'][keys[0]]['model']
        with c.tx('Native dispatch') as state:
            identity(state,epoch)
            active=state['rounds'][-1]
            c.guard(state,active)
            check(active['hash']==h,'Round changed')
            packet=dict(tickets=tickets,controller=current(),epoch=epoch,model=model,promptHash=sha(prompt.encode()),chars=len(prompt),plan=h)
            for tid in tickets:
                item=state['attempts'][tid]
                item.update(sent=now(),native=packet,issuedFiles=scan(Path(item['folder'])))
            state['_detail']=dict(dispatch=packet)
        return dict(task_name=label(packet),ticket=tickets[0],model=model,fork_turns='none',message=prompt)
    except Exception:
        with c.tx('Native dispatch aborted') as state:
            for tid in tickets:state['attempts'][tid].update(state='Blocked',reason='Not delivered, Replan')
        raise

def evidence(sid,packet):
    check(sid!=packet['controller'] and str(uuid.UUID(sid))==sid,'Invalid child session ID')
    path=runner.session_file(sid)
    check(path,'Missing native session file')
    user=[];responses=[];tools=False;done=False
    with path.open(encoding='utf8') as f:
        meta=json.loads(next(f))['payload']
        source=meta.get('source')
        spawn=source.get('subagent',{}).get('thread_spawn',{}) if isinstance(source,dict) else {}
        check(meta.get('id')==sid and spawn.get('parent_thread_id')==packet['controller'],'Child not started by current lead')
        for line in f:
            j=json.loads(line);v=j.get('payload',{})
            if j['type']=='response_item':
                if v.get('type') in ('function_call','custom_tool_call','web_search_call','local_shell_call','image_generation_call'):tools=True
                if v.get('type')=='message' and v.get('role') in ('user','assistant'):
                    for x in v.get('content',[]):
                        if 'text' in x:
                            (user if v['role']=='user' else responses).append(x['text'])
            if j['type']=='event_msg' and v.get('type')=='task_complete':done=True
    check(done,'Child session incomplete, Await native receipt')
    bound=provenance(packet['controller'],sid,packet)
    messages=[x for x in user if not x.startswith('<environment_context>')]
    if messages and (len(messages)!=1 or sha(messages[0].encode())!=packet['promptHash']):bound=False
    actual,mode,usage=runner.native(sid,None)
    check(actual and usage and all(type(usage.get(k)) is int and usage[k]>=0 for k in ZERO) and usage['cached_input_tokens']<=usage['input_tokens'],'Native usage unverified, Cannot count as zero')
    try:answer=json.loads(responses[-1])
    except (ValueError,IndexError):answer={}
    return actual,mode,usage,answer,tools,bound

def collect(c,tid,sid):
    s=c.read()
    a=s['attempts'][tid];packet=a['native']
    check(packet['tickets'][0]==tid and a['state']=='Running' and sid not in s['usage'],'Already reported or wrong task')
    actual,mode,usage,answer,tools,bound=evidence(sid,packet)
    with c.tx('Worker report') as s:
        check(sid not in s['usage'],'Session already used')
        jobs=packet['tickets']
        items=[s['attempts'][k] for k in jobs]
        check(all(x['state']=='Running' and x.get('native')==packet for x in items),'Assignment mismatch')
        r=s['rounds'][-1]
        status='RISK'
        if bound and not tools and actual==packet['model'] and isinstance(answer,dict) and answer.get('ticket')==tid:
            status=answer.get('status','BLOCKED')
            if status not in ('ACCEPT','CONFLICT','BLOCKED','RISK','NEED_CONTEXT','BETTER_OPTION'):status='BLOCKED'
        if status=='ACCEPT':
            try:
                identity(s,packet['epoch'])
                check(r['hash']==packet['plan'],'Plan changed')
                c.guard(s,r)
                rows=[(k,Path(x['folder']),x['card']) for k,x in zip(jobs,items)]
                check(all(scan(folder)==x['issuedFiles'] for (_,folder,_),x in zip(rows,items)),'Candidate changed')
                lean.materialize(r['plan'],rows,answer['files'])
            except (ValueError,KeyError,OSError,TypeError,IndexError):status='BLOCKED'
        for i,(k,x) in enumerate(zip(jobs,items)):
            c._returned(s,k,sid,usage,actual,status,__import__('journal34').notes(answer) if bound else '',False,i>0)
            x['receipt']=dict(source='native-agent',sandbox=mode,tools=tools,bound=bound,matched=True,promptHash=packet['promptHash'])
            if i:x.update(costTicket=tid,unknown=items[0].get('unknown',False))
        s['_detail']=dict(tickets=jobs,sid=sid,feedback=status)
        return dict(status=status,tickets=jobs,model=actual,sandbox=mode,total=usage['input_tokens']+usage['output_tokens'])

def transport(c,a):
    if a.op=='issue':return send(c,a.task,a.digest,a.epoch)
    if a.op=='receive':return collect(c,a.ticket,locate(c,a.ticket) if a.sid=='auto' else a.sid)
    raise ValueError('Unknown native operation')

def provenance(parent,sid,packet):
    p=runner.session_file(parent)
    check(p,'Lead native event not found')
    calls={};start=[];end=False
    with p.open(encoding='utf8') as f:
        for line in f:
            if 'spawn_agent' not in line and 'SubAgentActivity' not in line:continue
            j=json.loads(line);v=j.get('payload',{})
            if j['type']=='response_item' and v.get('type')=='function_call' and v.get('name')=='spawn_agent':
                args=json.loads(v['arguments'])
                calls[v['call_id']]=(args.get('task_name'),args.get('fork_turns'),args.get('model'))
            item=v.get('item',{})
            if j['type']=='event_msg' and item.get('type')=='SubAgentActivity' and item.get('agent_thread_id')==sid:
                if item.get('kind')=='started':start.append(item['id'])
                if item.get('kind')=='completed':end=True
    check(len(start)==1 and end and start[0] in calls,'Incomplete assignment chain')
    name,fork,model=calls[start[0]]
    return fork=='none' and model==packet['model'] and name==label(packet)

def label(packet):
    return 'pc_'+packet['tickets'][0]+'_'+packet['promptHash'][:16]
def locate(c,tid):
    s=c.read()
    packet=s['attempts'][tid]['native']
    identity(s,packet['epoch'])
    path=runner.session_file(packet['controller'])
    check(path,'Missing lead event')
    target=label(packet)
    hits=set()
    with path.open(encoding='utf8') as f:
        for line in f:
            if target not in line or 'SubAgentActivity' not in line:continue
            item=json.loads(line)['payload'].get('item',{})
            if item.get('type')=='SubAgentActivity' and item.get('kind')=='completed' and item.get('agent_path','').split('/')[-1]==target:
                hits.add(item['agent_thread_id'])
    check(len(hits)==1,'Incomplete or duplicate assignment, Do not resend')
    return hits.pop()

def scoped_prompt(p,rows):
    prompt=lean.request(p,rows)
    check(len(prompt)<=28000,'Packet too long, Narrow scope or use frozen snippets')
    return prompt

def refresh(c):
    from core import summarize,atomic
    check(c.db.is_file(),'Create project first')
    s=c.status()
    root=c.home/'views'
    marker=root/'events.json'
    check(not root.is_symlink() and not root.is_junction() and not marker.is_symlink(),'Invalid index path')
    files=set(s['head'])
    for f in s['facts'].values():files.update(f['files'])
    if s['rounds']:
        r=s['rounds'][-1]
        files.update(r['base'])
        for part in r['plan'].get('suiteBaseline',{}).values():files.update(part)
        files.update(r['plan'].get('critique',{}).get('impact',{}).get('hashes',{}))
    fingerprint=sha(dump([s['project'],s['version'],s['seq'],s['epoch'],stamp(c.root,files) if files else {}]).encode())
    try:previous=json.loads(marker.read_text('utf8'))
    except (OSError,ValueError):previous={}
    def hashes():
        return {f.relative_to(root).as_posix():sha(f.read_bytes()) for f in root.rglob('*') if f.is_file() and f!=marker and f.resolve().is_relative_to(root.resolve())}
    if isinstance(previous,dict) and previous.get('fingerprint')==fingerprint and previous.get('files') and previous['files']==hashes():
        return dict(changed=False,seq=s['seq'])
    views.build(c)
    check(c.read()['seq']==s['seq'],'Project is changing, Resync')
    costs=summarize(s['usage'])
    attempts=[dict(ticket=t,task=a['task'],rev=a['rev'],epoch=a['epoch'],state=a['state'],model=a['model'],sid=a.get('sid'),proof=a.get('receipt',{}).get('promptHash')) for t,a in s['attempts'].items()]
    atomic(marker,dump(dict(fingerprint=fingerprint,seq=s['seq'],epoch=s['epoch'],version=s['versionId'],files=hashes(),usage=costs,attempts=attempts)))
    return dict(changed=True,seq=s['seq'],attempts=len(attempts),missing=len(costs['missing']))

def verify_chain(data):
    rows=data['rows']
    check(len(rows)>=50 and len({x['version'] for x in rows})==len(rows),'Missing or duplicate version')
    check(all(x['n']==i and x['test'] and x['plan'] and x['version']!=x['parent'] for i,x in enumerate(rows,1)),'Incomplete version evidence')
    check(all(a['version']==b['parent'] and b['epoch'] in (a['epoch'],a['epoch']+1) for a,b in zip(rows,rows[1:])),'Broken parent or term chain')
    check(len(set(x['module'] for x in rows))>=2 and rows[-1]['epoch']-rows[0]['epoch']>=2,'Missing modules or handoffs')
    check(data['offline'] is True and data['rejected']>=1 and data['redirectAt']<len(rows) and data['revokedAt']<len(rows),'Missing long-term counterexamples')
    return dict(rounds=len(rows),maxSummary=max(x['summary'] for x in rows),modules=len(set(x['module'] for x in rows)))

def formal(table,path,digest):
    from core import local
    result=host.check_release(table,path)
    faults=result['missing']
    for arm,projects in table.items():
        for key,row in projects.items():
            try:
                obj=json.loads(local(Path(path).resolve().parent,row['evidence']).read_text('utf-8-sig'))
                if key in ('web','game'):
                    from integration import validate_result
                    validate_result('viewport',dict(passed=True,samples=obj['layout']))
                    for field in ('visual','controls'):
                        ref=row['review'][field]['ref']
                        check(obj['review'][field]['status']=='accepted' and ref in obj['tests'],'Missing human acceptance for this version')
                if arm=='rc':
                    check(obj['sourceDigest']==digest,'Not current candidate')
                    controllers={x['sid'] for x in row['sessions'] if x['category']=='Management'}
                    for x in row['sessions']:
                        if x['category']=='Management':continue
                        packet=obj['dispatch'][x['sid']]
                        check(packet['controller'] in controllers and packet['model']==x['model'],'Native dispatch chain mismatch')
                        if packet.get('transport')=='readonly':
                            check(packet['model']==x['model'] and any(ch['ticket']==packet['ticket'] for ch in obj['changes']),'Read-only model or ticket mismatch')
                            verified=__import__('isolation').verify(x['sid'],packet)
                            check(verified.get('status')=='ACCEPT' or packet.get('failed') is True,'Missing valid delivery or failure log')
                            continue
                        actual,mode,usage,answer,tools,bound=evidence(x['sid'],packet)
                        check(actual==x['model'] and mode=='read-only' and not tools and bound,'Worker model, Isolation or origin mismatch')
            except (ValueError,KeyError,AttributeError,IndexError,TypeError,OSError) as e:
                faults.append(arm+'/'+key+' '+str(e)[:100])
    result['passed']=not faults
    if faults:result['comparison'].update(targetsMet=False,rcSavingsPercent=None)
    return result

def tree_hash(folder):
    paths=sorted(p for p in Path(folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc')
    return sha(dump([(p.relative_to(folder).as_posix(),sha(p.read_bytes())) for p in paths]).encode())

def verified_pilot(data):
    check(data['published'] is True and data['status']=='Verification passed' and data['release'] is False,'Native integration unverified')
    receipt=data['receipt']
    check(receipt['matched'] is True and receipt['bound'] is True and receipt['tools'] is False,'Missing native receipt')
    packet=dict(controller=data['controller'],tickets=[data['id']],promptHash=receipt['promptHash'],model=data['actual'])
    actual,mode,usage,answer,tools,bound=evidence(data['child'],packet)
    check(bound and not tools and actual==data['actual'] and mode==receipt['sandbox'] and answer['ticket']==data['id'],'Child ownership mismatch')
    row=data['usage']['parts'][data['child']]
    check(not data['usage']['missing'] and row['total']==usage['input_tokens']+usage['output_tokens'],'Actual usage differs')
    return row['total']

