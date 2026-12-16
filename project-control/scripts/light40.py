"""Native-session sidecar. Never dispatch, approve, promote or change project code."""
from core import local,check,dump,sha
import json,sqlite3,uuid,datetime,os,contextlib
def intent(visual=False):
    return ('Honor authorization limits and acceptance criteria. Plan is advisory, Choose design and implementation independently, Refine details within scope. '
            +('Base information hierarchy on the primary user task, composition and interaction, Support narrow screens, empty states and readability. Keep business scope unchanged. ' if visual else ''))
def route(c,p):
    tasks=p['tasks']
    check(type(p.get('goal'))==str and p['goal'].strip(),'Missing goal')
    check(type(tasks)==dict and tasks,'Missing task')
    managed=any((x/'.control').exists() for x in (c.root,*c.root.parents))
    reasons=[]
    if managed:reasons.append('Managed')
    if any(p.get(k) for k in ('migration','breaking','critical','handoff','separate')):reasons.append('Independent assessment')
    if len(tasks)!=1:reasons.append('Collaboration')
    if p.get('risk')!='Ordinary' or p.get('formalTrial') or p.get('drive') or p.get('transport')=='readonly':reasons.append('Isolation or risk')
    for t in tasks.values():
        check(type(t)==dict and type(t.get('writes',[]))==list and type(t.get('tests',[]))==list,'Task format')
        if any(t.get(k) for k in ('critical','separate','deps','migration','breaking','handoff')):reasons.append('Dependency or change')
        if not t.get('module') or not t.get('tests') or not t.get('writes'):reasons.append('Incomplete scope')
        for f in t.get('writes',[]):local(c.root,f)
    return dict(route='managed' if reasons else 'current',reasons=reasons,modelCalls=0,authority=False)
def record(c,op,p,routeInfo=None):
    routeInfo=routeInfo or {}
    # One small local journal, separate from the signed delivery database.
    root=c.root
    if op=='open':
        check(route(c,p)['route']=='current','Use managed path')
        check(p.get('confirmed') is True,'Confirm full plan first')
        t=next(iter(p['tasks'].values()))
        check(all(not x.startswith('.workflow/') for x in t['writes']),'Do not edit management records')
        check(isinstance(t['writes'],list) and len(t['writes'])<=20 and isinstance(t['tests'],list),'Check scope')
    folder=local(root,'.workflow')
    folder.mkdir(exist_ok=True)
    db=local(folder,'native40.sqlite')
    for suffix in ('-journal','-wal','-shm'):local(folder,db.name+suffix)
    def snap(files):
        out={}
        for k in files:
            f=local(root,k)
            check(not f.exists() or f.is_file() and f.stat().st_size<=8000000,'Only small files recorded')
            out[k]=sha(f.read_bytes()) if f.is_file() else None
        return out
    def note(v):
        check(type(v)==str and 0<len(v.strip())<=300 and '\n' not in v and '\r' not in v,'Provide a short single line')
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
            check(prev.get('kind')!='open','Open tasks remain')
            row=dict(id=uuid.uuid4().hex,kind='open',route=routeInfo.get('route'),cardHash=routeInfo.get('digest'),module=note(t['module']),goal=note(p['goal']),plan=sha(dump(p).encode()),before=snap(t['writes']),checks=[note(v) for v in t['tests']],session=os.getenv('CODEX_THREAD_ID'),modelDeclared=note(p.get('model','Unknown')))
        else:
            check(op=='close' and prev.get('kind')=='open' and prev['id']==p['id'],'Task mismatch')
            check(p['result'] in ('tested','blocked','cancelled'),'Invalid state')
            evidence=p.get('evidence',[])
            check(isinstance(evidence,list) and len(evidence)<=10,'Invalid evidence list')
            proofs=snap(evidence)
            check(p['result']!='tested' or proofs and all(proofs.values()) and not set(proofs).intersection(prev['before']) and all(local(root,x).stat().st_size for x in proofs),'Missing actual run')
            after=snap(prev['before'])
            row=dict(id=p['id'],kind='close',module=prev['module'],plan=prev['plan'],result=p['result'],evidence=proofs,note=note(p['note']),after=after,changed=[k for k in after if after[k]!=prev['before'][k]])
        row.update(at=now,authority=False,modelCalls=0)
        con.execute('INSERT INTO events VALUES (?,?,?)',(row['id'],op,dump(row)))
        return row

