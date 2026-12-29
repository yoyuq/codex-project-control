"""Project-level CPC ledger. Coordinates independent reviewed candidate lanes; never auto-merges."""
import argparse
from contextlib import closing, contextmanager, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from . import autonomy_start
from . import autonomy_reexamine as reexamine
from . import autonomy_project_interrupt as project_interrupt
from . import autonomy_selective as selective
from .autonomy_artifacts import publish
from .autonomy_interrupt import audit_retired
from .autonomy_outbox import Outbox, mark_project_owner
from .autonomy_tick import tick
from .implementation_handoff import gitstr
from .requirement_intake import encoded, local_git, sha
from .semantic_plan import need

TERMINAL={'accepted','blocked','quarantined','impact_hold'}
MAX_LANES=64
ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')


def flush(value):
    print(json.dumps(value,sort_keys=True,ensure_ascii=False),flush=True)


def reader(path):
    need(path.is_file(),'no established project ledger')
    return sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=60)


class Project:
    def __init__(self,state,repo=None,allow_bounded=False):
        self.state=Path(state).resolve()
        self.db=self.state/'project.sqlite'
        if repo is not None:
            repo=Path(repo).resolve(strict=True)
            need(not self.state.is_relative_to(repo) and not repo.is_relative_to(self.state),'project state overlaps source')
            reported = Path(local_git(repo,'rev-parse','--show-toplevel').decode('utf-8').strip())
            need(reported.is_absolute() and reported.samefile(repo),'exact Git root required')
            pin=gitstr(repo,'rev-parse','HEAD^{commit}');tree=gitstr(repo,'rev-parse',pin+'^{tree}')
            need(not local_git(repo,'status','--porcelain','--untracked-files=all'),
                 'project needs a clean disposable checkout (the isolated Git view ignores global core.autocrlf; configure the disposable copy explicitly if needed)')
            self.state.mkdir(mode=0o700)
            (self.state/'lanes').mkdir(mode=0o700)
            self.conn=sqlite3.connect(self.db,timeout=60,isolation_level=None)
            self.conn.executescript('''
            CREATE TABLE meta(id INTEGER PRIMARY KEY CHECK(id=1),repo TEXT,base TEXT,tree TEXT);
            CREATE TABLE lanes(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,brief TEXT,digest TEXT, phase TEXT,body BLOB);
            CREATE TABLE journal(seq INTEGER PRIMARY KEY,lane TEXT,event TEXT,body BLOB);
            ''')
            self.conn.execute('INSERT INTO meta VALUES(1,?,?,?)',(str(repo),pin,tree))
        else:
            need(self.db.is_file(),'no established project ledger')
            self.conn=sqlite3.connect(self.db,timeout=60,isolation_level=None)
        row=self.conn.execute('SELECT repo,base,tree FROM meta WHERE id=1').fetchone()
        need(row,'project startup incomplete')
        self.repo=Path(row[0]);self.pin=row[1];self.tree=row[2]
        selective.table(self)
        if repo is not None and allow_bounded:
            self.conn.execute('INSERT INTO project_options VALUES(1,1)')

    @contextmanager
    def transaction(self):
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def check_pin(self):
        need(gitstr(self.repo,'rev-parse','HEAD^{commit}')==self.pin and
             gitstr(self.repo,'rev-parse',self.pin+'^{tree}')==self.tree,'project baseline no longer matches frozen checkout')

    def event(self,lane,kind,data):
        self.conn.execute('INSERT INTO journal(lane,event,body) VALUES(?,?,?)',(lane,kind,encoded(data)))

    def add(self,id,brief):
        need(ID.fullmatch(id) and isinstance(brief,str) and bool(brief.strip()) and len(brief.encode('utf8'))<=8000
             and all(c.isprintable() or c in '\n\r\t' for c in brief),'invalid requirement id or text')
        self.check_pin()
        data=dict(id=id,brief_sha256=sha(brief),phase='queued')
        with self.transaction():
            old=self.conn.execute('SELECT brief,digest,body FROM lanes WHERE id=?',(id,)).fetchone()
            if old:
                need(old[0]==brief and old[1]==sha(brief),'requirement id is already assigned different immutable text')
                return json.loads(old[2])|dict(duplicate=True)
            count=self.conn.execute('SELECT count(*) FROM lanes').fetchone()[0]
            need(count<MAX_LANES,'project requirement limit reached')
            self.conn.execute('INSERT INTO lanes(id,brief,digest,phase,body) VALUES(?,?,?,?,?)',
                              (id,brief,sha(brief),'queued',encoded(data)))
            current_pin,current_tree=selective.current(self)
            if current_pin!=self.pin:selective.route_set(self,id,1,current_pin,current_tree)
            self.event(id,'requirement_reserved',dict(brief_sha256=sha(brief)))
        return data|dict(duplicate=False)

    def child(self,id,generation=0):
        need(ID.fullmatch(id),'invalid persisted lane id')
        base=self.state/'lanes'; path=base/(id if generation==0 else f'{id}.g{generation}')
        need(not base.is_symlink() and not path.is_symlink(),'unsafe lane path')
        return path

    def status(self):
        lanes=[json.loads(r[0]) for r in self.conn.execute('SELECT body FROM lanes ORDER BY seq')]
        overlaps=[]
        for i,left in enumerate(lanes):
            for right in lanes[i+1:]:
                if left['phase'] in ('blocked','quarantined') or right['phase'] in ('blocked','quarantined'):
                    continue
                common=sorted(set(left.get('reviewed_paths',[])) & set(right.get('reviewed_paths',[])))
                if not common:continue
                a,b=left.get('candidate_path_blobs',{}),right.get('candidate_path_blobs',{})
                different=sorted(p for p in common if p in a and p in b and a[p]!=b[p])
                overlaps.append(dict(lanes=[left['id'],right['id']],reviewed_overlap=common,
                                     divergent_candidate_paths=different,automatic_merge=False))
        current_commit,current_tree=selective.current(self)
        from .autonomy_project_compose import summarize
        integration=summarize(self,lanes)
        return dict(schema='cpc.autonomy-project.v1',base_commit=self.pin,base_tree=self.tree,requirements=lanes,
                    current_commit=current_commit,current_tree=current_tree,
                    active=sum(x['phase'] not in TERMINAL for x in lanes),
                    same_base_candidates=len({v.get('lane_base_commit',self.pin) for v in lanes})<=1,
                    candidate_merge_supported=False, candidate_composition_supported=True, selective_redispatch_supported=True,known_scope_overlaps=overlaps,
                    integrated_candidate=integration,project_release_ready=False)

    def step(self,id):
        with self.transaction():
            row=self.conn.execute('SELECT brief,digest,phase,body FROM lanes WHERE id=?',(id,)).fetchone()
            need(row,'unknown project lane')
            brief,digest,old,raw=row
            before=json.loads(raw)
            if old in TERMINAL:
                return before
            base=dict(id=id,brief_sha256=digest)
            try:
                generation,pin,tree,impact=selective.route(self,id)
                base.update(generation=generation,lane_base_commit=pin,lane_base_tree=tree,impact=impact)
                path=self.child(id,generation)
                base['exchange']=str(path/'exchange')
                if not path.exists():
                    need(old=='queued','persisted lane disappeared; never recreate a timed-out worker')
                    if generation:
                        selective.init_revision_lane(self,path,brief,pin,tree,impact)
                    else:
                        args=['--repo',str(self.repo),'--brief',brief,'--state',str(path)]
                        if selective.bounded(self):args.append('--allow-bounded-candidates')
                        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
                            try:
                                rc=autonomy_start.main(args)
                            except SystemExit as stop:
                                raise ValueError('lane initialization failed: '+err.getvalue().strip()[:450]) from stop
                        need(rc==0,'lane initialization did not complete')
                # Child SQLite may already exist after a supervisor died. Exact bind before continuing.
                with closing(reader(path/'autonomy.sqlite')) as child_db:
                    rec=child_db.execute('SELECT body FROM pipeline WHERE id=1').fetchone()
                    pin_row=child_db.execute('SELECT revision FROM meta WHERE id=1').fetchone()
                    need(rec and pin_row and pin_row[0]==pin,'incomplete or foreign lane state')
                    checkpoint=json.loads(rec[0]); b=checkpoint['base']
                    need(b['repo']==str(self.repo) and b['source_tree']==tree and b['brief']==brief,
                         'lane reused for different base or requirement')
                mark_project_owner(path,self.db)
                child=Outbox(path,project_context=self.db)
                try:
                    with child.transaction():
                        if old=='reexamine_pending':
                            reexamine.resume(self,child,before,brief,generation,pin,tree)
                        if old=='interrupt_pending':
                            project_interrupt.resume(self,child,before,brief,generation,pin,tree)
                        reexamine.audit_old_receipt(child)
                        audit_retired(child)
                        # First reconcile reservation without consuming actor
                        # output; later invalid results follow normal quarantine.
                        s=reexamine._pipeline(child) if old in ('reexamine_pending','interrupt_pending') else reexamine.advance(self,child)
                    child.publish_pending()
                    candidate=s.get('candidate_commit');candidate_tree=s.get('candidate_tree')
                    if candidate:
                        need(gitstr(self.repo,'rev-parse',candidate+'^{tree}')==candidate_tree and
                             gitstr(self.repo,'merge-base',pin,candidate)==pin,'candidate is not proven on project branch')
                    reviewed=sorted({p for task in s.get('plan',{}).get('tasks',[]) for p in task['paths']}) if s.get('review',{}).get('decision')=='accept' else []
                    objects={}
                    if candidate:
                        raw=local_git(self.repo,'diff-tree','-r','--no-commit-id','--no-renames','--name-only','-z',pin,candidate)
                        for v in raw.split(b'\0'):
                            if v:
                                path=v.decode('ascii')
                                need(path in reviewed,'candidate contains an unreviewed path')
                                objects[path]=gitstr(self.repo,'rev-parse','--verify',candidate+':'+path)
                    directory=publish(child,s)
                    out=base|dict(phase=s['phase'],job=s.get('job'),candidate_commit=candidate,candidate_tree=candidate_tree,
                                  snapshot=directory,reason=s.get('reason'),acceptance=s.get('acceptance'),
                                  planner_block=s.get('planner_block'),
                                  reviewed_paths=reviewed,candidate_path_blobs=objects)
                    marker=reexamine.public_summary(s)
                    if marker:out['reexamination']=marker
                    interrupt=project_interrupt.public(s)
                    if interrupt:out['interrupt']=interrupt
                finally:
                    child.conn.close()
            except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.SubprocessError) as exc:
                if old in ('reexamine_pending','interrupt_pending'):
                    # Durable project intent can be safely retried after a
                    # partial child commit or filesystem publication failure.
                    raise
                out=base|dict(phase='quarantined',reason=str(exc)[:450])
            if before!=out:
                self.conn.execute('UPDATE lanes SET phase=?,body=? WHERE id=?',(out['phase'],encoded(out),id))
                self.event(id,'lane_progress',out)
            return out

    def steps(self):
        self.check_pin()
        selective.audit_superseded(self)
        ids=[r[0] for r in self.conn.execute("SELECT id FROM lanes WHERE phase NOT IN ('accepted','blocked','quarantined','impact_hold') ORDER BY seq")]
        for id in ids:
            self.step(id)
        return self.status()


def main(argv=None):
    if argv and argv[0] in ('compose','finalize'):
        from .autonomy_project_compose import main as compose_main
        return compose_main(argv)
    p=argparse.ArgumentParser(description=__doc__,
        epilog='Whole candidate: compose --state DIR. Independent examination: finalize --help.'); sub=p.add_subparsers(dest='op',required=True)
    for name in ('init','add','run','status','change','resolve-hold','reexamine','reexamination-evidence','interrupt'):
        a=sub.add_parser(name); a.add_argument('--state',required=True)
        if name=='init':
            a.add_argument('--repo',required=True);a.add_argument('--allow-bounded-candidates',action='store_true')
        if name in ('change','resolve-hold','reexamine','reexamination-evidence'):
            a.add_argument('--evidence',required=True);a.add_argument('--accept-local-supervisor',action='store_true')
        if name=='reexamine':
            a.add_argument('--oracle-evidence',required=True)
        if name=='reexamination-evidence':
            a.add_argument('--lane',required=True)
        if name=='interrupt':
            for key in ('lane','job','role','reason'):a.add_argument('--'+key,required=True)
            a.add_argument('--epoch',required=True,type=int)
            a.add_argument('--accept-local-supervisor',action='store_true')
        if name=='add':
            a.add_argument('--id',required=True);a.add_argument('--brief',required=True)
        if name=='run':
            a.add_argument('--once',action='store_true');a.add_argument('--timeout',type=int,default=1200)
            a.add_argument('--poll',type=float,default=2.0)
    a=p.parse_args(argv)
    project=None
    try:
        project=Project(a.state,a.repo if a.op=='init' else None,getattr(a,'allow_bounded_candidates',False))
        if a.op=='interrupt':
            flush(project_interrupt.command(project,lane=a.lane,job=a.job,role=a.role,epoch=a.epoch,
                                             reason=a.reason,authorized=a.accept_local_supervisor));return 0
        if a.op=='reexamination-evidence':
            need(a.accept_local_supervisor,'explicit trusted local supervisor required')
            flush(reexamine.submit_fresh(project,a.lane,Outbox.bytes_at(Path(a.evidence)),True));return 0
        if a.op=='reexamine':
            flush(reexamine.command(project,a.evidence,a.oracle_evidence,a.accept_local_supervisor));return 0
        if a.op=='resolve-hold':
            flush(selective.resolve_hold(project,selective.read_event(a.evidence),a.accept_local_supervisor));return 0
        if a.op=='change':
            flush(selective.route_event(project,selective.read_event(a.evidence),a.accept_local_supervisor));return 0
        if a.op in ('init','status'):
            if a.op=='status':
                project.conn.execute('BEGIN')
            view=project.status()
            if a.op=='status':
                from .autonomy_host import status as host_status
                from .coordinator import describe
                hosts=host_status(project.state,project.conn,True)['lanes']
                by_id={h['lane']:h for h in hosts}
                for lane in view['requirements']:
                    lane.update(describe(lane,by_id.get(lane['id'])))
                project.conn.commit()
            flush(view);return 0
        if a.op=='add':
            flush(project.add(a.id,a.brief));return 0
        need(1<=a.timeout<=3600 and .1<=a.poll<=20,'run time/poll outside configured limits')
        deadline=time.monotonic()+a.timeout;last=None
        while True:
            view=project.steps()
            if view!=last:flush(view);last=view
            if a.once:return 0
            if not view['active']:
                return int(any(x['phase']!='accepted' for x in view['requirements']))
            if time.monotonic()>=deadline:return 75
            time.sleep(a.poll)
    except KeyboardInterrupt:
        return 130
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.SubprocessError) as exc:
        p.exit(2,f'CPC project rejected: {exc}\n')
    finally:
        if project is not None:project.conn.close()
