"""Persistent pull-only actor exchange; does not authenticate model identities."""
import json
from pathlib import Path
import secrets
import sqlite3
from contextlib import contextmanager
import os
import stat
import tempfile

from .requirement_intake import encoded, sha
from .semantic_plan import need, strict_pairs

ROLES = frozenset(('planner', 'reviewer', 'implementer', 'examiner'))
JOB = 'cpc.autonomy-job.v1'
RESULT = 'cpc.autonomy-result.v1'
MAX_RECORD = 524288


def mark_project_owner(state, project_db):
    marker=Path(state)/'project-owner.json'
    owner=encoded(dict(schema='cpc.project-owned-lane.v1',project_db=str(Path(project_db).resolve())))+b'\n'
    fd,name=tempfile.mkstemp(prefix='.project-owner-',dir=marker.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(owner);stream.flush();os.fsync(stream.fileno())
        try:
            os.link(name,marker)
        except FileExistsError:
            need(Outbox.bytes_at(marker)==owner,'lane ownership does not match trusted project ledger')
    finally:
        Path(name).unlink()


class Outbox:
    def __init__(self, state, *, create=False, project_context=None):
        from .windows_paths import reject_reparse
        reject_reparse(state)
        self.root = Path(state).resolve()
        marker=self.root/'project-owner.json'
        try:
            declared=json.loads(self.bytes_at(marker))
        except FileNotFoundError:
            pass
        else:
            need(project_context is not None and declared==dict(schema='cpc.project-owned-lane.v1',
                 project_db=str(Path(project_context).resolve())),
                 'project-owned lane must be advanced through autonomy-project')
        db = self.root / 'autonomy.sqlite'
        need(create or db.is_file(), 'no established autonomy run')
        if create:
            self.root.mkdir(mode=0o700)
        self.conn=None
        try:
            self.conn = sqlite3.connect(db, timeout=10, isolation_level=None)
            if create:
                self.conn.executescript('''
                CREATE TABLE meta(id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT, epoch INTEGER, nonce TEXT);
                CREATE TABLE jobs(
                    job TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, record BLOB NOT NULL,
                    epoch INTEGER NOT NULL, status TEXT NOT NULL, result BLOB);
                CREATE TABLE audit(seq INTEGER PRIMARY KEY, event TEXT, item TEXT, detail TEXT);
                ''')
                for role in ROLES:
                    for area in ('in', 'out'):
                        (self.root / 'exchange' / role / area).mkdir(parents=True, mode=0o700)
        except BaseException:
            if self.conn is not None:self.close()
            raise

    def close(self):
        self.conn.close()

    @contextmanager
    def transaction(self):
        self.conn.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def baseline(self, revision):
        self.conn.execute('INSERT INTO meta VALUES(1, ?, 1, ?)', (revision, secrets.token_hex(16)))

    def current(self):
        row = self.conn.execute('SELECT revision, epoch, nonce FROM meta WHERE id=1').fetchone()
        need(row, 'run was not initialized')
        return row

    def log(self, event, job, detail=''):
        self.conn.execute('INSERT INTO audit(event,item,detail) VALUES(?,?,?)', (event, job, detail))

    def advance(self, new_revision, *, reason):
        """Requires the caller's separately verified change event and held transaction."""
        _, epoch, _ = self.current()
        need(reason, 'version advance requires explicit reason')
        self.conn.execute("UPDATE jobs SET status='retired' WHERE status='pending'")
        self.conn.execute('UPDATE meta SET revision=?,epoch=? WHERE id=1', (new_revision, epoch + 1))
        self.log('advanced', new_revision, reason)

    def issue(self, *, role, kind, payload, logical):
        need(role in ROLES, 'unknown role')
        revision, epoch, nonce = self.current()
        key = sha([epoch, logical])
        record = dict(schema=JOB, role=role, kind=kind, payload=payload, revision=revision, epoch=epoch)
        record['job_id'] = sha([nonce, key, record])
        body = encoded(record)
        need(len(body) <= MAX_RECORD, 'actor work card exceeds bound')
        seen = self.conn.execute('SELECT record FROM jobs WHERE key=?', (key,)).fetchone()
        if seen:
            need(seen[0] == body, 'same logical job already has different immutable inputs')
        else:
            self.conn.execute("INSERT INTO jobs VALUES (?,?,?,?,'pending',NULL)",
                              (record['job_id'], key, body, epoch))
            self.log('issued', record['job_id'])
        return record

    def path(self, role, direction, job_id):
        need(role in ROLES and direction in ('in', 'out'), 'unknown exchange lane')
        need(isinstance(job_id, str) and len(job_id) == 64
             and all(c in '0123456789abcdef' for c in job_id), 'invalid job identifier')
        return self.root / 'exchange' / role / direction / (job_id + '.json')


    @staticmethod
    def bytes_at(path):
        from .windows_paths import regular_fd
        fd = regular_fd(path)
        with os.fdopen(fd,'rb') as stream:
            info = os.fstat(stream.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= MAX_RECORD+1,
                 'expected bounded regular exchange file')
            body = stream.read(MAX_RECORD+2)
        need(len(body) <= MAX_RECORD + 1, 'oversize exchange file')
        return body

    def publish_pending(self):
        """Publish committed jobs. Recovery will never mint a second logical card."""
        for (body,) in self.conn.execute("SELECT record FROM jobs WHERE status='pending' ORDER BY rowid"):
            job = json.loads(body)
            target = self.path(job['role'], 'in', job['job_id'])
            wire = body + b'\n'
            try:
                need(self.bytes_at(target) == wire, 'outbox card changed after issuance')
            except FileNotFoundError:
                with tempfile.NamedTemporaryFile('wb', dir=target.parent, delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(wire)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    # Exclusive publish. A worker may already have the original bytes.
                    try:
                        os.link(temp, target)
                    except FileExistsError:
                        pass
                finally:
                    temp.unlink()
                need(self.bytes_at(target) == wire, 'outbox card changed during recovery')

    def observed_result(self, job_id):
        row = self.conn.execute('SELECT record,status,epoch FROM jobs WHERE job=?', (job_id,)).fetchone()
        need(row and row[1] == 'pending' and row[2] == self.current()[1], 'unknown, stale, or already completed job')
        job = json.loads(row[0])
        try:
            raw = self.bytes_at(self.path(job['role'], 'out', job_id))
        except FileNotFoundError:
            return None
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=strict_pairs)
        need(type(result) is dict and set(result) == {'schema', 'job_id', 'role', 'revision', 'epoch', 'result'},
             'invalid actor result fields')
        need(result['schema'] == RESULT and type(result['epoch']) is int
             and all(result[key] == job[key] for key in ('job_id', 'role', 'revision', 'epoch')),
             'result not bound to current job/role/revision/epoch')
        return result

    def accept(self, job_id, *, validate):
        """Verify a role-specific outcome in the same transaction as workflow state."""
        response = self.observed_result(job_id)
        if response is None:
            return False
        validate(response['result'])
        updated = self.conn.execute("UPDATE jobs SET status='accepted',result=? WHERE job=? AND status='pending'",
                                    (encoded(response), job_id))
        need(updated.rowcount == 1, 'job already consumed')
        self.log('accepted', job_id, sha(response))
        return True
