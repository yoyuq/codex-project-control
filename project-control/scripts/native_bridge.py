"""Local controller and external native-agent transport, without a nested controller."""
from core import check,sha,dump,Path,now,stamp,scan,ZERO
import os,uuid,json,datetime,authority,host,runner,lean,desk,views
def current():
    sid=os.getenv('CODEX_THREAD_ID','')
    check(sid and str(uuid.UUID(sid))==sid,'缺当前 Codex 线程')
    return sid

def identity(s,epoch):
    check(epoch==s['epoch'] and s['controller']==current(),'当前会话或任期不符')
    return s['controller']

def attach(c,title,owner,mission,mode):
    check(mode in ('full','daily'),'请选择专用或日常计量')
    sid=current()
    model,_=host.snapshot({'controller':sid})
    if not c.db.exists():c.init(title,sid,model,owner,mission)
    s=c.read()
    identity(s,s['epoch'])
    authority.access(s,c.token,s['epoch'])
    check(s['owner']==owner and s['mission']==mission and s['title']==title and s['model']==model,'现有项目不匹配，请按交接协议处理')
    if not s.get('window'):host.start(c,s['epoch'],mode=='full')
    else:check(s['window']['full']==(mode=='full'),'计量口径不能切换')
    return dict(controller=sid,epoch=s['epoch'],model=model,mode=mode,releaseEligible=mode=='full')

def pulse(c,epoch):
    with c.tx('当前主会话检查点') as s:
        identity(s,epoch)
        u=host.checkpoint(s)
        s['_detail']=dict(total=u['total'],full=s['window']['full'])
        return dict(known=u['total'],full=s['window']['full'],seq=s['seq']+1)

def run(c,args):
    cmd=args.op
    if cmd=='here':
        mission=json.loads(Path(args.file).read_text('utf-8-sig'))
        check(isinstance(mission,dict),'必须提供正式项目总纲')
        return attach(c,args.title,args.owner,mission,args.mode)
    if cmd=='pulse':return pulse(c,args.epoch)
    return transport(c,args)

def send(c,key,h,epoch):
    s=c.read()
    identity(s,epoch)
    r=s['rounds'][-1]
    p=r['plan']
    check(s.get('window') and s['window']['sid']==current(),'总控未开始计量')
    check(p.get('delivery','inline')=='inline','原生派单只接收文本候选')
    check(p.get('transport')!='readonly','只读计划必须使用 run 或 wave')
    keys=list(p['tasks']) if key=='@batch' else [key]
    check(all(p['tasks'][k]['model'] in ('gpt-6.2-sol','gpt-6.3-astra') for k in keys),'必须明确批准原生模型')
    rows=c.claim_group(h,epoch) if key=='@batch' else [c.claim(key,h,epoch)]
    tickets=[x[0] for x in rows]
    try:
        prompt=scoped_prompt(p,rows)
        model=p['tasks'][keys[0]]['model']
        with c.tx('原生派单') as state:
            identity(state,epoch)
            active=state['rounds'][-1]
            c.guard(state,active)
            check(active['hash']==h,'轮次已变化')
            packet=dict(tickets=tickets,controller=current(),epoch=epoch,model=model,promptHash=sha(prompt.encode()),chars=len(prompt),plan=h)
            for tid in tickets:
                item=state['attempts'][tid]
                item.update(sent=now(),native=packet,issuedFiles=scan(Path(item['folder'])))
            state['_detail']=dict(dispatch=packet)
        return dict(task_name=label(packet),ticket=tickets[0],model=model,fork_turns='none',message=prompt)
    except Exception:
        with c.tx('原生派单中止') as state:
            for tid in tickets:state['attempts'][tid].update(state='阻塞',reason='未送达，重新规划')
        raise

def evidence(sid,packet):
    check(sid!=packet['controller'] and str(uuid.UUID(sid))==sid,'子会话编号错误')
    path=runner.session_file(sid)
    check(path,'无原生会话文件')
    user=[];responses=[];tools=False;done=False
    with path.open(encoding='utf8') as f:
        meta=json.loads(next(f))['payload']
        source=meta.get('source')
        spawn=source.get('subagent',{}).get('thread_spawn',{}) if isinstance(source,dict) else {}
        check(meta.get('id')==sid and spawn.get('parent_thread_id')==packet['controller'],'子会话并非本任总控派出')
        for line in f:
            j=json.loads(line);v=j.get('payload',{})
            if j['type']=='response_item':
                if v.get('type') in ('function_call','custom_tool_call','web_search_call','local_shell_call','image_generation_call'):tools=True
                if v.get('type')=='message' and v.get('role') in ('user','assistant'):
                    for x in v.get('content',[]):
                        if 'text' in x:
                            (user if v['role']=='user' else responses).append(x['text'])
            if j['type']=='event_msg' and v.get('type')=='task_complete':done=True
    check(done,'子会话尚未完成，等待原生回执')
    bound=provenance(packet['controller'],sid,packet)
    messages=[x for x in user if not x.startswith('<environment_context>')]
    if messages and (len(messages)!=1 or sha(messages[0].encode())!=packet['promptHash']):bound=False
    actual,mode,usage=runner.native(sid,None)
    check(actual and usage and all(type(usage.get(k)) is int and usage[k]>=0 for k in ZERO) and usage['cached_input_tokens']<=usage['input_tokens'],'原生用量待核，不可按零处理')
    try:answer=json.loads(responses[-1])
    except (ValueError,IndexError):answer={}
    return actual,mode,usage,answer,tools,bound

def collect(c,tid,sid):
    s=c.read()
    a=s['attempts'][tid];packet=a['native']
    check(packet['tickets'][0]==tid and a['state']=='执行中' and sid not in s['usage'],'已回报或任务不符')
    actual,mode,usage,answer,tools,bound=evidence(sid,packet)
    with c.tx('执行回报') as s:
        check(sid not in s['usage'],'会话已使用')
        jobs=packet['tickets']
        items=[s['attempts'][k] for k in jobs]
        check(all(x['state']=='执行中' and x.get('native')==packet for x in items),'派单不一致')
        r=s['rounds'][-1]
        status='RISK'
        if bound and not tools and actual==packet['model'] and isinstance(answer,dict) and answer.get('ticket')==tid:
            status=answer.get('status','BLOCKED')
            if status not in ('ACCEPT','CONFLICT','BLOCKED','RISK','NEED_CONTEXT','BETTER_OPTION'):status='BLOCKED'
        if status=='ACCEPT':
            try:
                identity(s,packet['epoch'])
                check(r['hash']==packet['plan'],'计划已变')
                c.guard(s,r)
                rows=[(k,Path(x['folder']),x['card']) for k,x in zip(jobs,items)]
                check(all(scan(folder)==x['issuedFiles'] for (_,folder,_),x in zip(rows,items)),'候选变化')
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
    raise ValueError('未知原生操作')

def provenance(parent,sid,packet):
    p=runner.session_file(parent)
    check(p,'未找到总控原生事件')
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
    check(len(start)==1 and end and start[0] in calls,'未获得完整派单链')
    name,fork,model=calls[start[0]]
    return fork=='none' and model==packet['model'] and name==label(packet)

def label(packet):
    return 'pc_'+packet['tickets'][0]+'_'+packet['promptHash'][:16]
def locate(c,tid):
    s=c.read()
    packet=s['attempts'][tid]['native']
    identity(s,packet['epoch'])
    path=runner.session_file(packet['controller'])
    check(path,'缺总控事件')
    target=label(packet)
    hits=set()
    with path.open(encoding='utf8') as f:
        for line in f:
            if target not in line or 'SubAgentActivity' not in line:continue
            item=json.loads(line)['payload'].get('item',{})
            if item.get('type')=='SubAgentActivity' and item.get('kind')=='completed' and item.get('agent_path','').split('/')[-1]==target:
                hits.add(item['agent_thread_id'])
    check(len(hits)==1,'未完成或重复派单，不得重发')
    return hits.pop()

def scoped_prompt(p,rows):
    prompt=lean.request(p,rows)
    check(len(prompt)<=28000,'任务包过长，请明确缩小范围或使用已冻结的片段')
    return prompt

def refresh(c):
    from core import summarize,atomic
    check(c.db.is_file(),'请先建立工程')
    s=c.status()
    root=c.home/'views'
    marker=root/'events.json'
    check(not root.is_symlink() and not root.is_junction() and not marker.is_symlink(),'索引路径异常')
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
    check(c.read()['seq']==s['seq'],'工程在变化，重新同步')
    costs=summarize(s['usage'])
    attempts=[dict(ticket=t,task=a['task'],rev=a['rev'],epoch=a['epoch'],state=a['state'],model=a['model'],sid=a.get('sid'),proof=a.get('receipt',{}).get('promptHash')) for t,a in s['attempts'].items()]
    atomic(marker,dump(dict(fingerprint=fingerprint,seq=s['seq'],epoch=s['epoch'],version=s['versionId'],files=hashes(),usage=costs,attempts=attempts)))
    return dict(changed=True,seq=s['seq'],attempts=len(attempts),missing=len(costs['missing']))

def verify_chain(data):
    rows=data['rows']
    check(len(rows)>=50 and len({x['version'] for x in rows})==len(rows),'版本不足或重复')
    check(all(x['n']==i and x['test'] and x['plan'] and x['version']!=x['parent'] for i,x in enumerate(rows,1)),'版本证据不全')
    check(all(a['version']==b['parent'] and b['epoch'] in (a['epoch'],a['epoch']+1) for a,b in zip(rows,rows[1:])),'父版本或任期断链')
    check(len(set(x['module'] for x in rows))>=2 and rows[-1]['epoch']-rows[0]['epoch']>=2,'模块或交接不足')
    check(data['offline'] is True and data['rejected']>=1 and data['redirectAt']<len(rows) and data['revokedAt']<len(rows),'长程反例不全')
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
                        check(obj['review'][field]['status']=='accepted' and ref in obj['tests'],'缺对应版本人工验收依据')
                if arm=='rc':
                    check(obj['sourceDigest']==digest,'非当前候选')
                    controllers={x['sid'] for x in row['sessions'] if x['category']=='管理'}
                    for x in row['sessions']:
                        if x['category']=='管理':continue
                        packet=obj['dispatch'][x['sid']]
                        check(packet['controller'] in controllers and packet['model']==x['model'],'原生派单链不符')
                        if packet.get('transport')=='readonly':
                            check(packet['model']==x['model'] and any(ch['ticket']==packet['ticket'] for ch in obj['changes']),'只读模型或票据不匹配')
                            verified=__import__('isolation').verify(x['sid'],packet)
                            check(verified.get('status')=='ACCEPT' or packet.get('failed') is True,'无合格交付或失败记录')
                            continue
                        actual,mode,usage,answer,tools,bound=evidence(x['sid'],packet)
                        check(actual==x['model'] and mode=='read-only' and not tools and bound,'执行模型、隔离或来源不符')
            except (ValueError,KeyError,AttributeError,IndexError,TypeError,OSError) as e:
                faults.append(arm+'/'+key+' '+str(e)[:100])
    result['passed']=not faults
    if faults:result['comparison'].update(targetsMet=False,rcSavingsPercent=None)
    return result

def tree_hash(folder):
    paths=sorted(p for p in Path(folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc')
    return sha(dump([(p.relative_to(folder).as_posix(),sha(p.read_bytes())) for p in paths]).encode())

def verified_pilot(data):
    check(data['published'] is True and data['status']=='复验通过' and data['release'] is False,'原生接入未验收')
    receipt=data['receipt']
    check(receipt['matched'] is True and receipt['bound'] is True and receipt['tools'] is False,'缺少原生回执')
    packet=dict(controller=data['controller'],tickets=[data['id']],promptHash=receipt['promptHash'],model=data['actual'])
    actual,mode,usage,answer,tools,bound=evidence(data['child'],packet)
    check(bound and not tools and actual==data['actual'] and mode==receipt['sandbox'] and answer['ticket']==data['id'],'子会话归属不符')
    row=data['usage']['parts'][data['child']]
    check(not data['usage']['missing'] and row['total']==usage['input_tokens']+usage['output_tokens'],'实测用量不同')
    return row['total']

