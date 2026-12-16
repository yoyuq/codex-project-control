from core import *
import html
from http.server import BaseHTTPRequestHandler,HTTPServer

def build(project,out=None):
    s=project.status()
    root=Path(out) if out else project.home/'views'
    if root.exists():check(not any(p.is_symlink() or p.is_junction() for p in root.rglob('*')),'Linked view directory')
    logs=[e for e in project.event(None) if e[0]<=s['seq']]
    title=s['title'];rev=s['rev']
    r=s['rounds'][-1] if rev else {}
    p=r.get('plan',{})
    u=summarize(s['usage'])
    rows=sorted(s['attempts'].values(),key=lambda x:x['seq'])
    state=r.get('state','Not assigned')
    if state=='Accepted' and s.get('external_gate'):state=s['external_gate']
    goal=p.get('goal','Align requirements first')
    tables={'Module':[['Module','Task','Current owner / Latest session','Planned model','Acceptance status','Dependencies']],
            'sessions':[['Role','Round','sessions','Actual model','Status','Token']],
            'Architecture':[['Module','Enter','Writes','Contracts','Upstream']],
            'Usage':[['Purpose','sessions','Enter','Cached','Output','Total']],
            'History':[['Event','Time','Controls','Round','Summary']]}
    tables['Risk']=[['Source','object','Status','Follow-up']]
    for k,f in s['facts'].items():tables['Risk'].append(['Engineering evidence',k,f.get('state','Unverified'),f['text']])
    for past in s['rounds']:
        for x in past.get('issues',[]):tables['Risk'].append(['R'+str(past['rev']),x['ticket'],x['feedback'],x['action']])
    sessions=tables['sessions']
    for ctrl in s.get('controllers',[]):
        sessions.append(['Lead analysis','—',ctrl['sid'],ctrl['model'],'Current' if ctrl['sid']==s['controller'] else 'History',u['parts'][ctrl['sid']]['total']])
    if not s.get('controllers'):sessions.append(['Lead',rev,s['controller'],s['model'],'Term '+str(s['epoch']),'Disconnected'])
    details=[];progress=0
    def write(name,text):atomic(root/name,head+text+'\n')
    head='# '+title+' · #'+str(s['seq'])+' · '+s['updated']+'\n\n'
    def render(table):
        return '\n'.join('| '+' | '.join(str(x).replace('|','/').replace('\n',' ') for x in line)+' |' for line in table[:1]+[['---']*len(table[0])]+table[1:])
    if s.get('repair'):
        repair=s['repair']
        sessions.append([repair['task'],rev,repair['sid'],repair['model'],'Partial rework',u['parts'][repair['sid']]['total']])
    for x in rows:
        sid=x.get('sid') or x['ticket']
        amount='Included '+x['costTicket'] if 'costTicket' in x else u['parts'].get(sid,{}).get('total','Unknown')
        sessions.append([x['task'],x['rev'],sid,x['model'],x['state'],amount])
        info={k:v for k,v in x.items() if k not in ('folder','base','originCap')}
        body=json.dumps(info,ensure_ascii=False,indent=2)
        details.append(['Execution log · '+x['task']+' / '+x['ticket'],body])
        write('sessions/'+x['ticket']+'/work.md','## '+str(sid)+' · '+x['state']+'\n\n~~~json\n'+body+'\n~~~')
    last={}
    for rd in s['rounds']:
        for key,task in rd['plan']['tasks'].items():last[task['module']]=(key,task,rd['rev'])
    for mod,(key,task,num) in last.items():
        if num==rev:continue
        a=next((x for x in reversed(rows) if x['task']==key and x['rev']==num),{})
        tables['Module'].append([mod,key,'History '+str(a.get('sid','—')),task['model'],'History R'+str(num),','.join(task['deps']) or '—'])
        tables['Architecture'].append([mod,','.join(task['reads']),','.join(task['writes']),','.join(task.get('contracts',[])) or '—',','.join(task['deps']) or '—'])
    for k,t in p.get('tasks',{}).items():
        a=next((x for x in reversed(rows) if x['task']==k and x['rev']==rev),{})
        status=a.get('state','Unclaimed')
        if status=='Verification passed':progress+=1
        who=a.get('sid') or a.get('ticket','—')
        who=('History ' if a and status!='Running' else '')+who
        tables['Module'].append([t['module'],k,who,t['model'],status,','.join(t['deps']) or '—'])
        tables['Architecture'].append([t['module'],','.join(t['reads']),','.join(t['writes']),','.join(t.get('contracts',[])) or '—',','.join(t['deps']) or '—'])
    from ledger import catalog
    accepted=catalog(s)[0]
    for m in last:
        if m not in accepted:write('modules/'+m+'/README.md','## '+m+'\n\n'+render([a for i,a in enumerate(tables['Module']) if not i or a[0]==m])+'\n\n'+render([a for i,a in enumerate(tables['Architecture']) if not i or a[0]==m]))
        ids=[x for x in rows if s['rounds'][x['rev']-1]['plan']['tasks'][x['task']]['module']==m]
        write('modules/'+m+'/history.md','\n\n'.join(f"R{x['rev']} · {x['ticket']} · {x['model']} · {x['state']}" for x in ids))
    for sid,a in u['parts'].items():tables['Usage'].append([a['category'],sid,a['input'],a['cached'],a['output'],a['total']])
    for seq,at,op,info in reversed(logs):tables['History'].append([seq,at,op,json.loads(info)['rev'],info])
    for old in s['rounds']:
        path='rounds/R'+str(old['rev'])
        write(path+'/plan.md',old['hash']+'\n\n~~~json\n'+json.dumps(old['plan'],ensure_ascii=False,indent=2)+'\n~~~')
        write(path+'/acceptance.md',old['state']+'\n\n'+dump(old.get('proof',{}))+'\n\n Human reference '+old.get('human',''))
    missing=len(u['missing'])+sum(bool(x.get('unknown')) and not x.get('sid') for x in rows)
    summary=dict(project=title,controller=s['controller'],epoch=s['epoch'],round=rev,seq=s['seq'],goal=goal,state=state,
        hash=r.get('hash'),verified=progress,tasks=len(p.get('tasks',{})),knownTokens=u['known'],gaps=missing,
        open=[x['ticket'] for x in rows if x['state'] in ('Running','Awaiting verification')],next=p.get('stop'))
    for earlier in s['rounds']:
        attempts=[a for a in rows if a['rev']==earlier['rev']]
        costs=[u['parts'][sid]['total'] for sid in {x.get('sid') for x in attempts} if sid in u['parts']]
        details.append([f"Round R{earlier['rev']} · {earlier['state']}",dump(dict(mode=earlier['mode'],attempts=len(attempts),failed=sum(x['state'] in ('Failure','Blocked') for x in attempts),known=sum(costs),budget=earlier['plan']['budget'],completed=earlier['state']=='Accepted',missing=sum(x.get('sid') not in u['parts'] for x in attempts)))])
    from compact import summary as short_view
    compact=short_view(project)
    if compact['seq']==s['seq']:
        details.insert(0,['Management overhead · Registered basis',dump(dict(management=compact['management'],known=compact['known'],share=compact.get('managementPercent','Incomplete registration'),missing=compact['missing']))])
    details.insert(0,['Goals and approved scope · R'+str(rev),json.dumps(p,ensure_ascii=False,indent=2)])
    details.insert(1,['Project evidence and preferences',json.dumps([s['facts'],s['prefs']],ensure_ascii=False,indent=2)])
    version_rows=[['Round','Parent version','Merged version','Status','Merge time','Rollback time']]
    for rd in s['rounds']:
        version_rows.append([rd['rev'],rd['parent'],rd.get('versionId','—'),rd['state'],rd.get('integrated','—'),rd.get('rolledBack','—')])
    tables['Version']=version_rows
    write('VERSIONS.md','Current version '+s['versionId']+' · '+compact['delivery']+'\n\n'+render(version_rows))
    state+=' · '+compact['delivery'] if compact['delivery']!=state else ''
    import learning
    write('requirements/LEARNING.md',dump(learning.candidates(s))+'\n\n'+dump(learning.lessons(s)))
    extra=__import__('continuity').tables(s)
    if p.get('sessions'):
        kinds={'local':'Local script','handoff':'Same-module summary handoff','isolated':'Independent task'}
        extra['Session strategy']=[['Task','Module identity','Execution mode','Source round']]+[[k,x['id'],kinds[x['mode']],x.get('rev','—')] for k,x in p['sessions'].items()]
    if r.get('peer'):extra['Independent review']=[['Decision','Basis'],[r['peer']['decision']['verdict'],r['peer']['decision']['reason']]]
    outcomes=__import__('experience').review(s)
    if outcomes:extra['Preference outcome']=[['Preference','Accepted preference','Rejected','Suggestion']]+[[v['key'],v['positive'],v['negative'],v['policy']] for v in outcomes.values()]
    tables.update(extra)
    append=''.join('\n\n## '+k+'\n\n'+render(t) for k,t in extra.items())
    write('PROJECT.md',goal+append+'\n\n'+state+'\n\n'+render(tables['Module'])+'\n\n'+render(sessions))
    write('PROGRESS.md',render(tables['History']))
    summary.update(version=compact['version'],delivery=compact['delivery'])
    write('handoff.md',dump(summary))
    from ledger import export
    export(s,project.root,tables,write,render)
    write('architecture/OVERVIEW.md','Cumulative merged scope, Excludes pending and rolled-back candidates. \n\n'+render(tables['Architecture'])+'\n\n'+render(tables['Dependencies']))
    write('sessions/INDEX.md',render(sessions))
    tables['Brief']=__import__('journal34').export(s,root)
    write('work/INDEX.md',render(tables['Brief']))
    data=dict(title=title,time=s['updated'],id=s['project'],seq=s['seq'],state=state,goal=goal,tables=tables,details=details,
        metrics=[['Current round','R'+str(rev)+' · '+r.get('mode','—')],['Task verification',f"{progress} / {summary['tasks']}"],['Registered Token',format(u['known'],',')],['Registration gap',missing]])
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
