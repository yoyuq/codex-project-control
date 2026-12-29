"""Trusted reviewed contract routing: reissue, preserve, or hold without mixing receipts."""
from contextlib import closing
from difflib import SequenceMatcher
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import stat

from .autonomy_outbox import Outbox, mark_project_owner
from .autonomy_tick import planner_outcomes
from .implementation_handoff import gitstr
from .organize import safe
from .requirement_intake import HEX, encoded, local_git, packet, sha
from .scoped_host import is_tag
from .semantic_plan import need, strict_pairs

SCHEMA='cpc.project-change.v1'


def fields(x, spec):
    return type(x) is dict and set(x)==set(spec.split())


def table(project):
    project.conn.execute('CREATE TABLE IF NOT EXISTS routes(lane TEXT PRIMARY KEY, generation INTEGER, pin TEXT, tree TEXT, witness BLOB)')
    project.conn.execute('CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY, id TEXT UNIQUE, new_commit TEXT, new_tree TEXT, output BLOB)')
    project.conn.execute('CREATE TABLE IF NOT EXISTS retired(job TEXT PRIMARY KEY,lane TEXT,generation INTEGER,role TEXT,change_id TEXT,rejected INTEGER DEFAULT 0)')
    project.conn.execute('CREATE TABLE IF NOT EXISTS project_options(id INTEGER PRIMARY KEY CHECK(id=1),bounded INTEGER NOT NULL)')


def current(project):
    return project.conn.execute('SELECT new_commit,new_tree FROM changes ORDER BY seq DESC LIMIT 1').fetchone() or (project.pin,project.tree)


def route(project,id):
    row=project.conn.execute('SELECT generation,pin,tree,witness FROM routes WHERE lane=?',(id,)).fetchone()
    return (row[0],row[1],row[2],json.loads(row[3])) if row else (0,project.pin,project.tree,None)


def route_set(project,id,generation,pin,tree,witness=None):
    project.conn.execute('INSERT OR REPLACE INTO routes VALUES(?,?,?,?,?)',(id,generation,pin,tree,encoded(witness)))


def bounded(project):
    row=project.conn.execute('SELECT bounded FROM project_options WHERE id=1').fetchone()
    return bool(row and row[0])


def changed(project,base,new):
    raw=local_git(project.repo,'diff-tree','-r','--no-commit-id','--no-renames','--name-only','-z',base,new)
    names={b.decode('utf-8','surrogateescape') for b in raw.split(b'\0') if b}
    need(len(names)<=64,'change path budget exceeded')
    return names


def anchored(project,pin,ref):
    need(fields(ref,'path blob first_line last_line') and type(ref['path']) is str and safe(ref['path'])
         and type(ref['blob']) is str and HEX.fullmatch(ref['blob']) and type(ref['first_line']) is int
         and type(ref['last_line']) is int and 1<=ref['first_line']<=ref['last_line']<=200000
         and ref['last_line']-ref['first_line']<20,'invalid evidence anchor')
    actual=local_git(project.repo,'ls-tree','-lz','--full-tree',pin,'--',':(literal)'+ref['path'])
    need(actual.endswith(b'\0') and actual.count(b'\0')==1,'anchor path not unique')
    left,name=actual[:-1].split(b'\t',1); mode,kind,blob,size=left.decode('ascii').split()
    need(name.decode('utf-8')==ref['path'] and mode in ('100644','100755') and kind=='blob' and blob==ref['blob']
         and int(size)<=128*1024,'anchor does not bind a bounded ordinary Git blob')
    data=local_git(project.repo,'cat-file','blob',blob)
    need(len(data)==int(size),'anchor read drifted')
    lines=data.decode('utf-8').splitlines(keepends=True)
    a,b=ref['first_line']-1,ref['last_line']; need(b<=len(lines),'anchor line not found')
    return lines,(a,b)


def verify_pair(project,base,new,pair,paths):
    need(fields(pair,'before after'),'missing before/after evidence')
    a,old=anchored(project,base,pair['before']); b,fresh=anchored(project,new,pair['after'])
    path=pair['before']['path']; need(path==pair['after']['path'] and path in paths,'anchors do not bind one changed path')
    need(a[old[0]:old[1]]!=b[fresh[0]:fresh[1]],'behavior anchors contain no changed bytes')
    def intersects(lo,hi,span):
        return max(lo,span[0])<min(hi,span[1]) if lo!=hi else span[0]<=lo<=span[1]
    need(any(k!='equal' and intersects(i,j,old) and intersects(m,n,fresh)
             for k,i,j,m,n in SequenceMatcher(None,a,b,autojunk=True).get_opcodes()),
         'behavior anchors do not overlap the same observed diff hunk')
    return path


def read_event(path):
    with open(path,'rb') as f:data=f.read(196609)
    need(len(data)<=196608,'impact event budget exceeded')
    return json.loads(data.decode('utf-8'),object_pairs_hook=strict_pairs)


def read_lane(project,view):
    id=view['id']; generation,pin,tree,_=route(project,id)
    path=project.child(id,generation); db=path/'autonomy.sqlite'
    if not db.is_file():return None,None
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=10)) as c:
        row=c.execute('SELECT body FROM pipeline WHERE id=1').fetchone()
        if not row:return None,None
        s=json.loads(row[0]); need(s.get('job')==view.get('job'),'project lane moved; re-observe independent evidence')
        need(s['base']['repo']==str(project.repo) and s['base']['source_tree']==tree,'foreign project lane')
        job=c.execute('SELECT record,status FROM jobs WHERE job=?',(s['job'],)).fetchone()
        need(job,'lane job missing')
        return s,(json.loads(job[0]),job[1])


def verify_lane_review(project,view,pipeline,proof,ids):
    need(fields(proof,'lane job_id plan_id review_id closure contracts reads') and proof['lane']==view['id']
         and proof['job_id']==view.get('job') and pipeline and pipeline.get('review',{}).get('decision')=='accept'
         and proof['plan_id']==pipeline.get('plan_id') and proof['review_id']==sha(pipeline['review'])
         and proof['closure'] in ('closed','unknown') and type(proof['contracts']) is list
         and all(is_tag(k) and k in ids for k in proof['contracts']) and len(proof['contracts'])==len(set(proof['contracts']))
         and type(proof['reads']) is list and len(proof['reads'])<=32 and (proof['reads'] or proof['closure']=='unknown'),
         'lane review is not bound to the current independently reviewed plan or lacks read evidence')
    pin=route(project,view['id'])[1]
    for item in proof['reads']:anchored(project,pin,item)
    names={x['path'] for x in proof['reads']}
    need(len(names)==len(proof['reads']),'duplicate read evidence')
    return names


def route_event(project,event,authorized):
    need(authorized,'explicit trusted local supervisor required for independently reviewed behavior evidence')
    need(fields(event,'schema base_commit base_tree new_commit new_tree contracts reviews') and event['schema']==SCHEMA,
         'invalid contract change envelope')
    eid=sha(event)
    with project.transaction():
        old=project.conn.execute('SELECT output FROM changes WHERE id=?',(eid,)).fetchone()
        if old:return json.loads(old[0])|dict(duplicate=True)
        project.check_pin()
        need(not project.conn.execute("SELECT 1 FROM lanes WHERE phase IN ('reexamine_pending','interrupt_pending')").fetchone(),
             'resume the reserved actor transition before changing the project baseline')
        base,new=event['base_commit'],event['new_commit']
        need((base,event['base_tree'])==current(project) and isinstance(new,str) and HEX.fullmatch(new) and base!=new
             and gitstr(project.repo,'rev-parse',new+'^{commit}')==new
             and gitstr(project.repo,'rev-parse',new+'^{tree}')==event['new_tree']
             and gitstr(project.repo,'merge-base',base,new)==base,'event is not an exact forward project change')
        paths=changed(project,base,new)
        need(paths and type(event['contracts']) is list and 0<len(event['contracts'])<=16 and type(event['reviews']) is list
             and len(event['reviews'])<=64,'empty or oversized behavior evidence')
        project.conn.execute('CREATE TABLE IF NOT EXISTS contract_versions(id TEXT PRIMARY KEY, version TEXT)')
        ids=set();covered=set()
        for spec in event['contracts']:
            need(fields(spec,'id old_version new_version anchors') and is_tag(spec['id']) and spec['id'] not in ids
                 and is_tag(spec['old_version']) and is_tag(spec['new_version']) and spec['old_version']!=spec['new_version']
                 and type(spec['anchors']) is list and 0<len(spec['anchors'])<=6,'invalid independently reviewed contract version')
            known=project.conn.execute('SELECT version FROM contract_versions WHERE id=?',(spec['id'],)).fetchone()
            need(not known or known[0]==spec['old_version'],'contract version drift or stale event')
            ids.add(spec['id'])
            covered.update(verify_pair(project,base,new,pair,paths) for pair in spec['anchors'])
            project.conn.execute('INSERT OR REPLACE INTO contract_versions VALUES(?,?)',(spec['id'],spec['new_version']))
        views={x['id']:x for x in project.status()['requirements']}
        proofs={}
        for review in event['reviews']:
            id=review.get('lane') if type(review) is dict else None
            need(isinstance(id,str) and id in views and id not in proofs,'unknown or duplicate reviewed lane')
            proofs[id]=review
        outcomes=[]
        for id,view in views.items():
            gen,pin,tree,_=route(project,id); pipeline,job=read_lane(project,view)
            proof=proofs.get(id)
            reads=verify_lane_review(project,view,pipeline,proof,ids) if proof else set()
            writes=set(view.get('reviewed_paths',[])); local_paths=changed(project,pin,new)
            direct=sorted(writes&local_paths); reads_changed=sorted(reads&local_paths)
            contract_ids=sorted(proof['contracts']) if proof else []
            known=bool(proof and proof['closure']=='closed' and covered==paths and writes)
            if direct or reads_changed or contract_ids:
                disposition='reissued'
            elif known and view['phase']=='impact_hold':
                disposition='reissued'  # held card is retired; never revive an old receipt
            elif known:
                disposition='preserved'
            else:
                disposition='hold'
            info=dict(lane=id,disposition=disposition,event_id=eid,previous_job=view.get('job'),
                      direct_changed_paths=direct,read_changed_paths=reads_changed,contract_ids=contract_ids,
                      verified_unchanged_paths=sorted((reads|writes)-local_paths) if disposition=='preserved' else [],
                      unresolved=disposition=='hold',read_review_id=sha(proof) if proof else None,
                      source_base=pin,source_tree=tree,target_commit=new,target_tree=event['new_tree'])
            if disposition=='preserved':
                updated=view|dict(impact=info)
                route_set(project,id,gen,pin,tree,info)
            else:
                if job and job[1]=='pending':
                    r=job[0]
                    from .autonomy_host import require_terminal_host
                    require_terminal_host(project.conn,r['job_id'])
                    project.conn.execute('INSERT OR IGNORE INTO retired(job,lane,generation,role,change_id) VALUES(?,?,?,?,?)',
                                         (r['job_id'],id,gen,r['role'],eid))
                phase='queued' if disposition=='reissued' else 'impact_hold'
                gen+=int(disposition=='reissued')
                newpin,newtree=(new,event['new_tree']) if disposition=='reissued' else (pin,tree)
                updated=dict(id=id,brief_sha256=view['brief_sha256'],phase=phase,
                             job=None if disposition=='reissued' else view.get('job'),impact=info,
                             lane_base_commit=newpin,lane_base_tree=newtree,generation=gen)
                route_set(project,id,gen,newpin,newtree,info)
            project.conn.execute('UPDATE lanes SET phase=?,body=? WHERE id=?',(updated['phase'],encoded(updated),id))
            project.event(id,'contract_'+disposition,info)
            outcomes.append(info)
        result=dict(schema='cpc.project-change.result.v1',change_id=eid,target_commit=new,target_tree=event['new_tree'],
                    reviewed_contracts=sorted(ids),all_changed_paths_anchored=covered==paths,outcomes=outcomes,
                    semantic_completeness_claimed=False,automatic_merge=False)
        project.conn.execute('INSERT INTO changes(id,new_commit,new_tree,output) VALUES(?,?,?,?)',
                             (eid,new,event['new_tree'],encoded(result)))
    return result|dict(duplicate=False)


def init_revision_lane(project,path,brief,pin,tree,impact):
    need(gitstr(project.repo,'rev-parse',pin+'^{tree}')==tree,'new lane tree drifted')
    out=Outbox(path,create=True)
    try:
        with out.transaction():
            out.baseline(pin); _,_,nonce=out.current()
            first=packet(project.repo,pin,brief,nonce,1)
            root=path/'intake';root.mkdir(mode=0o700);locations=[]
            for page in range(1,first['page_count']+1):
                p=root/(str(page)+'.json')
                item=first if page==1 else packet(project.repo,pin,brief,nonce,page)
                p.write_bytes(encoded(item)+b'\n');locations.append(str(p))
            base=dict(repo=str(project.repo),brief=brief,intake=locations,source_tree=tree,contract_change=impact)
            flag=bounded(project)
            if flag:base['allow_bounded_candidates']=True
            out.conn.execute('CREATE TABLE pipeline(id INTEGER PRIMARY KEY CHECK(id=1),body BLOB NOT NULL)')
            job=out.issue(role='planner',kind='blind_requirement_plan',payload=base | dict(planner_outcomes=planner_outcomes(flag) if flag else planner_outcomes()),logical='planner')
            body=dict(phase='planner',base=base,job=job['job_id'],provenance=None)
            out.conn.execute('INSERT INTO pipeline VALUES(1,?)',(encoded(body),))
        mark_project_owner(path,project.db)
        out.publish_pending()
    finally:
        out.conn.close()


def audit_superseded(project):
    with project.transaction():
        rows=project.conn.execute('SELECT job,lane,generation,role,change_id FROM retired WHERE rejected=0').fetchall()
        for job,id,generation,role,event_id in rows:
            path=project.child(id,generation)
            if not (path/'autonomy.sqlite').is_file():continue
            old=Outbox(path,project_context=project.db)
            try:
                with old.transaction():
                    old.conn.execute("UPDATE jobs SET status='retired' WHERE job=? AND status='pending'",(job,))
                try:
                    wire=old.bytes_at(old.path(role,'out',job))
                except (FileNotFoundError,ValueError):
                    continue
                digest=sha256(wire).hexdigest()
                project.event(id,'late_contract_receipt_rejected',dict(job=job,digest=digest,change_id=event_id))
                project.conn.execute('UPDATE retired SET rejected=1 WHERE job=?',(job,))
            finally:
                old.conn.close()


def resolve_hold(project,proof,authorized):
    need(authorized,'explicit trusted local supervisor approval required to restart a held lane')
    need(fields(proof,'schema lane held_job change_id target_commit target_tree reviewer decision reason')
         and proof['schema']=='cpc.project-hold-resolution.v1'
         and proof['decision']=='new_planning_only' and is_tag(proof['reviewer'])
         and type(proof['reason']) is str and bool(proof['reason'].strip()) and proof['reason'].isprintable()
         and len(proof['reason'].encode('utf-8'))<=1024 and isinstance(proof['lane'],str),
         'invalid held-lane reviewed restart record')
    resolution=sha(proof); id=proof['lane']
    with project.transaction():
        project.check_pin()
        project.conn.execute('CREATE TABLE IF NOT EXISTS resolutions(id TEXT PRIMARY KEY, input BLOB NOT NULL, output BLOB NOT NULL)')
        old=project.conn.execute('SELECT output FROM resolutions WHERE id=?',(resolution,)).fetchone()
        if old:return json.loads(old[0])|dict(duplicate=True)
        row=project.conn.execute('SELECT phase,body FROM lanes WHERE id=?',(id,)).fetchone()
        need(row and row[0]=='impact_hold','only a currently held lane is eligible')
        view=json.loads(row[1]); gen,origin,_,_=route(project,id); new,tree=current(project)
        need(proof['held_job']==view.get('job') and proof['change_id']==view.get('impact',{}).get('event_id')
             and (proof['target_commit'],proof['target_tree'])==(new,tree),
             'held-lane restart does not bind exact previous job, change and current tree')
        from .autonomy_host import require_terminal_host
        _,held=read_lane(project,view)
        if not held or held[1]!='accepted':
            require_terminal_host(project.conn,proof['held_job'])
        gen+=1
        impact=dict(disposition='reissued_after_hold',resolution_id=resolution,prior_hold_change=proof['change_id'],
                    previous_job=proof['held_job'],source_base=origin,target_commit=new,target_tree=tree,
                    unresolved=False,requires_fresh_plan_and_review=True,preservation_not_claimed=True)
        route_set(project,id,gen,new,tree,impact)
        queued=dict(id=id,brief_sha256=view['brief_sha256'],phase='queued',job=None,impact=impact,
                    generation=gen,lane_base_commit=new,lane_base_tree=tree)
        project.conn.execute("UPDATE lanes SET phase='queued',body=? WHERE id=?",(encoded(queued),id))
        project.event(id,'held_lane_restart_authorized',impact)
        project.conn.execute('INSERT INTO resolutions VALUES(?,?,?)',(resolution,encoded(proof),encoded(queued)))
    return queued|dict(duplicate=False)
