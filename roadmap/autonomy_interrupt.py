from contextlib import closing
import argparse,json,sqlite3
from .autonomy_outbox import Outbox
from .requirement_intake import encoded,sha
from .semantic_plan import need
from .scoped_host import plain


def main(argv=None):
    p=argparse.ArgumentParser(description='Retire a pending blind actor attempt and resume with a fresh epoch')
    for key in ('state','expected-job','reason'):
        p.add_argument('--'+key,required=True)
    a=p.parse_args(argv)
    try:
        need(plain(a.reason), 'interruption must describe a local supervisor-observed boundary')
        out=Outbox(a.state)
        with closing(out):
            with out.transaction():
                row=out.conn.execute('SELECT body FROM pipeline WHERE id=1').fetchone()
                need(row,'missing blind pipeline')
                s=json.loads(row[0]); old=s['job']
                need(old==a.expected_job,'pending job changed; do not retry blindly')
                row=out.conn.execute('SELECT record,status FROM jobs WHERE job=?',(old,)).fetchone()
                need(row and row[1]=='pending','only a pending job may be interrupted')
                from .autonomy_host import require_terminal_host
                require_terminal_host(out.conn,old)
                record=json.loads(row[0]); rev,_,_=out.current()
                if record['role']=='implementer' and 'worker_slot' not in record['payload']:
                    slot=len(s.get('done',[])) % 2
                    record['payload']['worker_slot']=s['worker_slot']=slot
                out.advance(rev,reason=a.reason)
                nxt=out.issue(role=record['role'],kind=record['kind'],payload=record['payload'],logical='resume:'+old)
                s['job']=nxt['job_id']
                out.conn.execute('UPDATE pipeline SET body=? WHERE id=1',(encoded(s),))
            out.publish_pending()
            print(json.dumps(dict(old_job=old,new_job=nxt['job_id'],epoch=nxt['epoch'],
                                  phase=s['phase'],completed_unchanged=len(s.get('done',[])),
                                  candidate_commit=s.get('candidate_commit'))))
            return 0
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
        p.exit(2,f'CPC blind interrupt rejected: {exc}\n')


def audit_retired(out):
    for old,body in out.conn.execute("SELECT job,record FROM jobs WHERE status='retired'"):
        job=json.loads(body)
        if out.conn.execute("SELECT 1 FROM audit WHERE event IN ('late_receipt_rejected','planner_rejected') AND item=?",(old,)).fetchone():
            continue
        try:
            wire=out.bytes_at(out.path(job['role'],'out',old))
        except (FileNotFoundError,ValueError):
            continue
        from hashlib import sha256
        out.log('late_receipt_rejected',old,sha256(wire).hexdigest())
