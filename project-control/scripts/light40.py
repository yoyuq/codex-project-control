"""Native-session sidecar. Never dispatch, approve, promote or change project code."""
from core import local,check,dump,sha
import json,sqlite3,uuid,datetime,os,contextlib
def intent(visual=False):
    return ('授权边界和验收必须满足。规划是建议，自主选择设计和实现，可改进已有范围内的细节。'
            +('从用户首要任务决定信息层级、构图和交互，兼顾窄屏、空态与可读性。不增加业务范围。' if visual else ''))
def route(c,p):
    tasks=p['tasks']
    check(type(p.get('goal'))==str and p['goal'].strip(),'缺目标')
    check(type(tasks)==dict and tasks,'缺任务')
    managed=any((x/'.control').exists() for x in (c.root,*c.root.parents))
    reasons=[]
    if managed:reasons.append('已受控')
    if any(p.get(k) for k in ('migration','breaking','critical','handoff','separate')):reasons.append('独立审查')
    if len(tasks)!=1:reasons.append('协作')
    if p.get('risk')!='普通' or p.get('formalTrial') or p.get('drive') or p.get('transport')=='readonly':reasons.append('隔离或风险')
    for t in tasks.values():
        check(type(t)==dict and type(t.get('writes',[]))==list and type(t.get('tests',[]))==list,'任务格式')
        if any(t.get(k) for k in ('critical','separate','deps','migration','breaking','handoff')):reasons.append('依赖或变更')
        if not t.get('module') or not t.get('tests') or not t.get('writes'):reasons.append('边界不全')
        for f in t.get('writes',[]):local(c.root,f)
    return dict(route='managed' if reasons else 'current',reasons=reasons,modelCalls=0,authority=False)
def record(c,op,p,routeInfo=None):
    routeInfo=routeInfo or {}
    # One small local journal, separate from the signed delivery database.
    root=c.root
    if op=='open':
        check(route(c,p)['route']=='current','使用受控路径')
        check(p.get('confirmed') is True,'先确认整轮计划')
        t=next(iter(p['tasks'].values()))
        check(all(not x.startswith('.workflow/') for x in t['writes']),'不可改管理记录')
        check(isinstance(t['writes'],list) and len(t['writes'])<=20 and isinstance(t['tests'],list),'检查范围')
    folder=local(root,'.workflow')
    folder.mkdir(exist_ok=True)
    db=local(folder,'native40.sqlite')
    for suffix in ('-journal','-wal','-shm'):local(folder,db.name+suffix)
    def snap(files):
        out={}
        for k in files:
            f=local(root,k)
            check(not f.exists() or f.is_file() and f.stat().st_size<=8000000,'仅记录小型文件')
            out[k]=sha(f.read_bytes()) if f.is_file() else None
        return out
    def note(v):
        check(type(v)==str and 0<len(v.strip())<=300 and '\n' not in v and '\r' not in v,'需要简短单行说明')
        return v
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    with contextlib.closing(sqlite3.connect(db)) as con,con:
        con.execute('BEGIN IMMEDIATE')
        con.execute('CREATE TABLE IF NOT EXISTS events(id TEXT,kind TEXT,data TEXT,PRIMARY KEY(id,kind))')
        last=con.execute('SELECT data FROM events ORDER BY rowid DESC LIMIT 1').fetchone()
        prev=json.loads(last[0]) if last else {}
        if op=='recent':
            return [json.loads(r[0]) for r in con.execute('SELECT data FROM events ORDER BY rowid DESC LIMIT 5')]
        if op=='open':
            check(prev.get('kind')!='open','尚有未结任务')
            row=dict(id=uuid.uuid4().hex,kind='open',route=routeInfo.get('route'),cardHash=routeInfo.get('digest'),module=note(t['module']),goal=note(p['goal']),plan=sha(dump(p).encode()),before=snap(t['writes']),checks=[note(v) for v in t['tests']],session=os.getenv('CODEX_THREAD_ID'),modelDeclared=note(p.get('model','未知')))
        else:
            check(op=='close' and prev.get('kind')=='open' and prev['id']==p['id'],'任务不匹配')
            check(p['result'] in ('tested','blocked','cancelled'),'状态无效')
            evidence=p.get('evidence',[])
            check(isinstance(evidence,list) and len(evidence)<=10,'证据列表无效')
            proofs=snap(evidence)
            check(p['result']!='tested' or proofs and all(proofs.values()) and not set(proofs).intersection(prev['before']) and all(local(root,x).stat().st_size for x in proofs),'缺少实测记录')
            after=snap(prev['before'])
            row=dict(id=p['id'],kind='close',module=prev['module'],plan=prev['plan'],result=p['result'],evidence=proofs,note=note(p['note']),after=after,changed=[k for k in after if after[k]!=prev['before'][k]])
        row.update(at=now,authority=False,modelCalls=0)
        con.execute('INSERT INTO events VALUES (?,?,?)',(row['id'],op,dump(row)))
        return row

