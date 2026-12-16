"""Read-only snapshot transfer and version-aware, redacted incident references."""
import json,sqlite3,re,contextlib
from core import check,stamp,sha,dump,Path,local,Project,atomic
import mission

def snapshot(root):
    root=root.resolve()
    db=root/'.control/data.sqlite'
    check(db.is_file() and db.resolve()==db,'No valid project database')
    with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
        con.execute('BEGIN')
        s=json.loads(con.execute('select data from state').fetchone()[0])
        events=[(seq,op,sha(detail.encode())) for seq,op,detail in con.execute('select seq,op,detail from log order by seq')]
    check(s['version'] in ('2.0.0-rc.2','2.0.0-rc.3','2.0.0-rc.3.1','2.0.0-rc.9','2.0.0-rc.10','2.0.0-rc.18','2.0.0-rc.24','2.0.0-rc.25','2.0.0-rc.26','2.0.0-rc.34','2.0.0-rc.35','2.0.0-rc.36','2.0.0-rc.37','2.0.0-rc.38','2.0.0-rc.39','2.0.0-rc.40','2.0.0-rc.41','2.0.0-rc.42','2.0.0-rc.48','2.0.0-rc.54') and s['root']==str(root),'Unsupported source version or path')
    check([x[0] for x in events]==list(range(1,s['seq']+1)),'Source event gap')
    check(not s.get('journal') and not s.get('window') and not any(a['state']=='Running' for a in s['attempts'].values()),'Source project still active')
    check(s['head'] and stamp(root,s['head'])==s['head'],'Source project has no stable version')
    check(s['rounds'] and (s['rounds'][-1].get('published') or s['rounds'][-1]['state'] in ('Rolled back','Abandoned')),'Unfinished round')
    rounds=[dict(rev=r['rev'],plan=r['hash'],version=r.get('versionId'),rolledBack=bool(r.get('rolledBack')),modules={k:t['module'] for k,t in r['plan']['tasks'].items()}) for r in s['rounds']]
    return dict(project=s['project'],version=s['versionId'],files=s['head'],events=events,rounds=rounds,source=s['version'])

def inherit(c,root,expected):
    check(not root.resolve().is_relative_to(c.root) and not c.root.is_relative_to(root.resolve()),'Separate source and destination')
    snap=snapshot(root)
    check(mission.digest(snap)==expected,'Source snapshot changed')
    with c.tx('Inherit read-only history') as s:
        check(s.get('mission') and not s['rounds'] and not s.get('origin') and not s.get('window'),'New destination projects only')
        check(stamp(c.root,snap['files'])==snap['files'],'Verify copied files, Target differs from source')
        check(mission.digest(snapshot(root))==expected,'Source changed during migration')
        s.update(origin=snap,head=snap['files'],versionId=snap['version'])
        s.pop('exam',None)
        s['_detail']=dict(origin=snap['project'],hash=expected,version=snap['version'])
    return expected

def diagnose(s,event):
    check(set(event)=={'version','module','code','trace','source'},'Only sanitized index fields allowed')
    check(all(isinstance(x,str) and re.fullmatch('[A-Za-z0-9_.-]{1,80}',x) for x in event.values()),'Use short IDs in the index')
    r=next((r for r in s['rounds'] if r.get('versionId')==event['version'] and r.get('published')),None)
    tasks=[] if not r else [k for k,t in r['plan']['tasks'].items() if t['module']==event['module']]
    tickets=[a['ticket'] for a in s['attempts'].values() if tasks and a['rev']==r['rev'] and a['task'] in tasks]
    return dict(index=event,revision=r['rev'] if tasks else None,related=tickets,assessment='Linked version only, Cause unknown' if tickets else 'No verifiable change')

def incident(c,event):
    with c.tx('Troubleshooting index') as s:
        item=diagnose(s,event)
        uid=mission.digest(event)
        check(uid not in s.setdefault('incidents',{}),'Duplicate index')
        s['incidents'][uid]=item
        s['_detail']=item
        return item

def tables(s):
    result={}
    if s.get('mission'):
        m=mission.brief(s)
        result['Long-term goal']=[['Direction','Acceptance goals','Last merge','Current understanding']]+[[m['goal'],k+' · '+v,m['lastIntegrated'].get(k,'Uncovered'),'Passed' if m['reviewed'] else 'Pending review'] for k,v in m['outcomes'].items()]
        result['User evaluation']=[['Round','Visuals','Controls','Basis']]+[[r['rev'],r['review']['visual'],r['review']['controls'],r['review']['ref']] for r in s['rounds'] if r.get('review')]
    if s.get('incidents'):
        result['Runtime index']=[['Error code','Version','Module','Trace ID','Log location','Related assignment']]+[[*(v['index'][k] for k in ('code','version','module','trace','source')),','.join(v['related']) or 'Unverified'] for v in s['incidents'].values()]
    if s.get('origin'):
        result['Inherited history']=[['Original project','Round','Version','Plan digest']]+[[s['origin']['project'],r['rev'],r.get('version') or 'Unmerged',r['plan']] for r in s['origin']['rounds']]
    return result

