from core import *
import html
from http.server import BaseHTTPRequestHandler,HTTPServer

def build(project,out=None):
    s=project.status()
    root=Path(out) if out else project.home/'views'
    if root.exists():check(not any(p.is_symlink() or p.is_junction() for p in root.rglob('*')),'视图目录含链接')
    logs=[e for e in project.event(None) if e[0]<=s['seq']]
    title=s['title'];rev=s['rev']
    r=s['rounds'][-1] if rev else {}
    p=r.get('plan',{})
    u=summarize(s['usage'])
    rows=sorted(s['attempts'].values(),key=lambda x:x['seq'])
    state=r.get('state','未派单')
    if state=='已验收' and s.get('external_gate'):state=s['external_gate']
    goal=p.get('goal','先对齐需求')
    tables={'模块':[['模块','任务','当前主责 / 最近会话','计划模型','验收状态','依赖']],
            '会话':[['角色','轮次','会话','实际模型','状态','Token']],
            '架构':[['模块','输入','写入','契约','上游']],
            '计量':[['用途','会话','输入','缓存','输出','总量']],
            '历史':[['事件','时间','操作','轮次','摘要']]}
    tables['风险']=[['来源','对象','状态','跟进']]
    for k,f in s['facts'].items():tables['风险'].append(['工程依据',k,f.get('state','待核实'),f['text']])
    for past in s['rounds']:
        for x in past.get('issues',[]):tables['风险'].append(['R'+str(past['rev']),x['ticket'],x['feedback'],x['action']])
    sessions=tables['会话']
    for ctrl in s.get('controllers',[]):
        sessions.append(['总控分析','—',ctrl['sid'],ctrl['model'],'当前' if ctrl['sid']==s['controller'] else '历史',u['parts'][ctrl['sid']]['total']])
    if not s.get('controllers'):sessions.append(['总控',rev,s['controller'],s['model'],'任期 '+str(s['epoch']),'未接入'])
    details=[];progress=0
    def write(name,text):atomic(root/name,head+text+'\n')
    head='# '+title+' · #'+str(s['seq'])+' · '+s['updated']+'\n\n'
    def render(table):
        return '\n'.join('| '+' | '.join(str(x).replace('|','/').replace('\n',' ') for x in line)+' |' for line in table[:1]+[['---']*len(table[0])]+table[1:])
    if s.get('repair'):
        repair=s['repair']
        sessions.append([repair['task'],rev,repair['sid'],repair['model'],'局部返工',u['parts'][repair['sid']]['total']])
    for x in rows:
        sid=x.get('sid') or x['ticket']
        amount='计入 '+x['costTicket'] if 'costTicket' in x else u['parts'].get(sid,{}).get('total','未知')
        sessions.append([x['task'],x['rev'],sid,x['model'],x['state'],amount])
        info={k:v for k,v in x.items() if k not in ('folder','base','originCap')}
        body=json.dumps(info,ensure_ascii=False,indent=2)
        details.append(['执行记录 · '+x['task']+' / '+x['ticket'],body])
        write('sessions/'+x['ticket']+'/work.md','## '+str(sid)+' · '+x['state']+'\n\n~~~json\n'+body+'\n~~~')
    last={}
    for rd in s['rounds']:
        for key,task in rd['plan']['tasks'].items():last[task['module']]=(key,task,rd['rev'])
    for mod,(key,task,num) in last.items():
        if num==rev:continue
        a=next((x for x in reversed(rows) if x['task']==key and x['rev']==num),{})
        tables['模块'].append([mod,key,'历史 '+str(a.get('sid','—')),task['model'],'历史 R'+str(num),','.join(task['deps']) or '—'])
        tables['架构'].append([mod,','.join(task['reads']),','.join(task['writes']),','.join(task.get('contracts',[])) or '—',','.join(task['deps']) or '—'])
    for k,t in p.get('tasks',{}).items():
        a=next((x for x in reversed(rows) if x['task']==k and x['rev']==rev),{})
        status=a.get('state','未领取')
        if status=='复验通过':progress+=1
        who=a.get('sid') or a.get('ticket','—')
        who=('历史 ' if a and status!='执行中' else '')+who
        tables['模块'].append([t['module'],k,who,t['model'],status,','.join(t['deps']) or '—'])
        tables['架构'].append([t['module'],','.join(t['reads']),','.join(t['writes']),','.join(t.get('contracts',[])) or '—',','.join(t['deps']) or '—'])
    from ledger import catalog
    accepted=catalog(s)[0]
    for m in last:
        if m not in accepted:write('modules/'+m+'/README.md','## '+m+'\n\n'+render([a for i,a in enumerate(tables['模块']) if not i or a[0]==m])+'\n\n'+render([a for i,a in enumerate(tables['架构']) if not i or a[0]==m]))
        ids=[x for x in rows if s['rounds'][x['rev']-1]['plan']['tasks'][x['task']]['module']==m]
        write('modules/'+m+'/history.md','\n\n'.join(f"R{x['rev']} · {x['ticket']} · {x['model']} · {x['state']}" for x in ids))
    for sid,a in u['parts'].items():tables['计量'].append([a['category'],sid,a['input'],a['cached'],a['output'],a['total']])
    for seq,at,op,info in reversed(logs):tables['历史'].append([seq,at,op,json.loads(info)['rev'],info])
    for old in s['rounds']:
        path='rounds/R'+str(old['rev'])
        write(path+'/plan.md',old['hash']+'\n\n~~~json\n'+json.dumps(old['plan'],ensure_ascii=False,indent=2)+'\n~~~')
        write(path+'/acceptance.md',old['state']+'\n\n'+dump(old.get('proof',{}))+'\n\n人工引用 '+old.get('human',''))
    missing=len(u['missing'])+sum(bool(x.get('unknown')) and not x.get('sid') for x in rows)
    summary=dict(project=title,controller=s['controller'],epoch=s['epoch'],round=rev,seq=s['seq'],goal=goal,state=state,
        hash=r.get('hash'),verified=progress,tasks=len(p.get('tasks',{})),knownTokens=u['known'],gaps=missing,
        open=[x['ticket'] for x in rows if x['state'] in ('执行中','待复验')],next=p.get('stop'))
    for earlier in s['rounds']:
        attempts=[a for a in rows if a['rev']==earlier['rev']]
        costs=[u['parts'][sid]['total'] for sid in {x.get('sid') for x in attempts} if sid in u['parts']]
        details.append([f"轮次 R{earlier['rev']} · {earlier['state']}",dump(dict(mode=earlier['mode'],attempts=len(attempts),failed=sum(x['state'] in ('失败','阻塞') for x in attempts),known=sum(costs),budget=earlier['plan']['budget'],completed=earlier['state']=='已验收',missing=sum(x.get('sid') not in u['parts'] for x in attempts)))])
    from compact import summary as short_view
    compact=short_view(project)
    if compact['seq']==s['seq']:
        details.insert(0,['管理开销 · 已登记口径',dump(dict(management=compact['management'],known=compact['known'],share=compact.get('managementPercent','未完整登记'),missing=compact['missing']))])
    details.insert(0,['目标与批准范围 · R'+str(rev),json.dumps(p,ensure_ascii=False,indent=2)])
    details.insert(1,['项目依据与偏好',json.dumps([s['facts'],s['prefs']],ensure_ascii=False,indent=2)])
    version_rows=[['轮次','父版本','合入版本','状态','合入时间','回退时间']]
    for rd in s['rounds']:
        version_rows.append([rd['rev'],rd['parent'],rd.get('versionId','—'),rd['state'],rd.get('integrated','—'),rd.get('rolledBack','—')])
    tables['版本']=version_rows
    write('VERSIONS.md','当前版本 '+s['versionId']+' · '+compact['delivery']+'\n\n'+render(version_rows))
    state+=' · '+compact['delivery'] if compact['delivery']!=state else ''
    import learning
    write('requirements/LEARNING.md',dump(learning.candidates(s))+'\n\n'+dump(learning.lessons(s)))
    extra=__import__('continuity').tables(s)
    if p.get('sessions'):
        kinds={'local':'本地脚本','handoff':'同模块摘要交接','isolated':'独立任务'}
        extra['会话策略']=[['任务','模块身份','执行方式','来源轮次']]+[[k,x['id'],kinds[x['mode']],x.get('rev','—')] for k,x in p['sessions'].items()]
    if r.get('peer'):extra['独立复核']=[['结论','依据'],[r['peer']['decision']['verdict'],r['peer']['decision']['reason']]]
    outcomes=__import__('experience').review(s)
    if outcomes:extra['偏好效果']=[['偏好','认可','否决','建议']]+[[v['key'],v['positive'],v['negative'],v['policy']] for v in outcomes.values()]
    tables.update(extra)
    append=''.join('\n\n## '+k+'\n\n'+render(t) for k,t in extra.items())
    write('PROJECT.md',goal+append+'\n\n'+state+'\n\n'+render(tables['模块'])+'\n\n'+render(sessions))
    write('PROGRESS.md',render(tables['历史']))
    summary.update(version=compact['version'],delivery=compact['delivery'])
    write('handoff.md',dump(summary))
    from ledger import export
    export(s,project.root,tables,write,render)
    write('architecture/OVERVIEW.md','已合入范围累计，不含待合入候选及已回退版本。\n\n'+render(tables['架构'])+'\n\n'+render(tables['依赖']))
    write('sessions/INDEX.md',render(sessions))
    tables['简报']=__import__('journal34').export(s,root)
    write('work/INDEX.md',render(tables['简报']))
    data=dict(title=title,time=s['updated'],id=s['project'],seq=s['seq'],state=state,goal=goal,tables=tables,details=details,
        metrics=[['当前轮次','R'+str(rev)+' · '+r.get('mode','—')],['任务复验',f"{progress} / {summary['tasks']}"],['已登记 Token',format(u['known'],',')],['登记缺口',missing]])
    content=Path(__file__).with_name('dashboard.html').read_text(encoding='utf8').replace('__DATA__',dump(data).replace('<','\\u003c'))
    atomic(root/'index.html',content)
    return summary

def serve(project,port):
    cache={}
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get('Host') not in ('127.0.0.1:'+str(self.server.server_port),'localhost:'+str(self.server.server_port)):
                return self.send_error(403)
            name=self.path.split('?')[0].strip('/') or 'index.html'
            if name=='seq':body=str(project.read()['seq']).encode();mime='text/plain'
            elif name in ('index.html','PROJECT.md','PROGRESS.md','handoff.md'):
                version=sha(dump(project.status()).encode())
                if cache.get('version')!=version:
                    build(project)
                    for file in ('index.html','PROJECT.md','PROGRESS.md','handoff.md'):
                        cache[file]=(project.home/'views'/file).read_bytes()
                    cache['version']=version
                body=cache[name]
                mime='text/html' if name.endswith('.html') else 'text/plain'
            else:return self.send_error(404)
            self.send_response(200);self.send_header('Content-Type',mime+'; charset=utf-8')
            self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
        def log_message(self,*args):pass
    with HTTPServer(('127.0.0.1',port),Handler) as server:
        print('http://127.0.0.1:'+str(server.server_port),flush=True)
        server.serve_forever()
