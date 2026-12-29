"""Resource ownership regression; hold references to prove close does not rely on GC."""
from contextlib import closing, redirect_stdout, redirect_stderr
import io
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from roadmap import autonomy_start, autonomy_tick, autonomy_run, autonomy_interrupt
from roadmap.autonomy_outbox import Outbox
from roadmap.autonomy_project import Project
from roadmap.runtime_guard import Ledger


class ResourceLifetime(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo=self.root/'repo';self.repo.mkdir()
        env=dict(os.environ,GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1')
        def git(*args):return subprocess.check_output(['git','-C',str(self.repo),*args],env=env)
        git('init','-q','--template=');git('config','--local','core.autocrlf','false')
        (self.repo/'alpha.py').write_bytes(b'def value(): return 1\n')
        git('add','-A');git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','base')
        self.pin=git('rev-parse','HEAD').decode().strip()

    def released(self,conn,path):
        # Holding a Connection reference must not keep the DB open.
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute('SELECT 1')
        moved=path.with_suffix('.renamed')
        path.rename(moved);moved.rename(path)

    def test_outbox_transaction_closes_after_commit_and_rollback(self):
        state=self.root/'out'
        owner=Outbox(state,create=True);conn=owner.conn
        with closing(owner):
            with owner.transaction():owner.baseline(self.pin)
        self.released(conn,state/'autonomy.sqlite')
        owner=Outbox(state);conn=owner.conn
        with self.assertRaisesRegex(RuntimeError,'abort'):
            with closing(owner), owner.transaction():
                owner.log('rolled-back','fixture');raise RuntimeError('abort')
        self.released(conn,state/'autonomy.sqlite')
        with closing(Outbox(state)) as reopened:
            self.assertEqual(reopened.current()[0],self.pin)
            self.assertEqual(reopened.conn.execute('SELECT count(*) FROM audit').fetchone()[0],0)

    def test_cli_owner_releases_on_success_error_and_timeout(self):
        state=self.root/'run';owners=[]
        def open_owner(*a,**kw):
            owner=Outbox(*a,**kw);owners.append(owner);return owner
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            with patch.object(autonomy_start,'Outbox',open_owner):
                self.assertEqual(autonomy_start.main(['--repo',str(self.repo),'--state',str(state),'--brief','Improve value']),0)
            self.released(owners[-1].conn,state/'autonomy.sqlite')
            with patch.object(autonomy_tick,'Outbox',open_owner):
                self.assertEqual(autonomy_tick.main(['--state',str(state)]),0)
            self.released(owners[-1].conn,state/'autonomy.sqlite')
            with patch.object(autonomy_interrupt,'Outbox',open_owner):
                with self.assertRaises(SystemExit) as exc:
                    autonomy_interrupt.main(['--state',str(state),'--expected-job','wrong','--reason','fixture observed stale'])
                self.assertEqual(exc.exception.code,2)
            self.released(owners[-1].conn,state/'autonomy.sqlite')
            with patch.object(autonomy_run,'Outbox',open_owner):
                self.assertEqual(autonomy_run.main(['--state',str(state),'--timeout','1','--poll','.1']),75)
            self.released(owners[-1].conn,state/'autonomy.sqlite')
        self.assertEqual(len(owners),4)

    def test_project_and_guard_close_and_constructor_failure(self):
        project=Project(self.root/'project',self.repo);conn=project.conn
        with self.assertRaisesRegex(RuntimeError,'abort'):
            with closing(project),project.transaction():
                project.event(None,'rolled-back',{});raise RuntimeError('abort')
        self.released(conn,project.db)
        with closing(Project(project.state)) as again:
            self.assertEqual(again.conn.execute('SELECT count(*) FROM journal').fetchone()[0],0)

        ledger=Ledger(self.root/'guard.db');conn=ledger.db
        with closing(ledger):
            self.assertTrue(ledger.reserve('slot','role','attempt','revision'))
        self.released(conn,self.root/'guard.db')
        # A malformed database fails during schema/query setup; captured
        # connections remain referenced to reject accidental GC-only cleanup.
        bad=self.root/'bad-project';bad.mkdir()
        with closing(sqlite3.connect(bad/'project.sqlite')) as db,db:
            db.execute('CREATE TABLE bad(x TEXT)')
        opened=[];actual=sqlite3.connect
        def record(*args,**kw):
            db=actual(*args,**kw);opened.append(db);return db
        with patch('roadmap.autonomy_project.sqlite3.connect',record):
            with self.assertRaises(sqlite3.Error):Project(bad)
        self.released(opened[-1],bad/'project.sqlite')
        bad_guard=self.root/'bad-guard.db';bad_guard.write_bytes(b'not a SQLite file')
        with patch('roadmap.runtime_guard.sqlite3.connect',record):
            with self.assertRaises(sqlite3.Error):Ledger(bad_guard)
        self.released(opened[-1],bad_guard)

        target=self.root/'bad-outbox';mkdir=Path.mkdir
        def break_exchange(path,*args,**kw):
            if path.parent.parent==target/'exchange':
                raise RuntimeError('fixture exchange mkdir')
            return mkdir(path,*args,**kw)
        with patch('roadmap.autonomy_outbox.sqlite3.connect',record),patch.object(Path,'mkdir',break_exchange):
            with self.assertRaisesRegex(RuntimeError,'fixture exchange mkdir'):
                Outbox(target,create=True)
        self.released(opened[-1],target/'autonomy.sqlite')

    def test_full_oracle_presealed_decode_error_closes_retained_owner(self):
        import binascii
        from types import SimpleNamespace
        from roadmap import task,autonomy_outbox
        root=self.root/'full-state';root.mkdir()
        with closing(Outbox(root/'full',create=True)) as out:
            with out.transaction():out.baseline(self.pin)
        owners=[]
        def open_owner(*args,**kwargs):
            owner=Outbox(*args,**kwargs);owners.append(owner);return owner
        bad=dict(request=dict(repo=str(self.repo),commit=self.pin,tree='invalid-fixture',
                        oracle=dict(value_b64='!',sha256='invalid')))
        # Mock only the earlier pure validations; real connection is opened
        # and malformed presealed bytes raise before any verifier execution.
        with patch.object(task,'exact_checkout'),patch.object(task,'full_view',return_value=({'phase':'examiner'},{'job_id':'fixture'},None)),patch.object(autonomy_outbox,'Outbox',open_owner):
            with self.assertRaises(binascii.Error):
                task.verify_full(root,bad,SimpleNamespace(accept_local_supervisor=True))
        self.assertEqual(len(owners),1)
        self.released(owners[0].conn,root/'full'/'autonomy.sqlite')

    def test_provider_guard_binding_error_closes_retained_owner(self):
        from roadmap import implementation_provider as provider
        state=self.root/'provider';state.mkdir();owners=[]
        def open_guard(*args,**kwargs):
            owner=Ledger(*args,**kwargs);owners.append(owner);return owner
        old=[dict(path='alpha.py',mode='100644',content_b64='ZGVmIHZhbHVlKCk6IHJldHVybiAxCg==')]
        plan=(old,dict(content_b64='ZGVmIHZhbHVlKCk6IHJldHVybiAyCg=='),'unused')
        # A real Ledger is opened then real binding validation fails, without
        # launching any protected write, and remains query-inaccessible.
        with patch.object(provider,'Ledger',open_guard),patch.object(provider,'watch_files',return_value=True),patch.object(provider,'execute_lease') as execute:
            with self.assertRaisesRegex(ValueError,'empty receipt identity'):
                provider.apply_projection(state,dict(approved_path='alpha.py',source_commit=self.pin,offer_id=''),plan)
            execute.assert_not_called()
        self.assertEqual(len(owners),1)
        self.released(owners[0].db,state/'provider_guard.db')
        self.assertEqual((state/'provider_projection'/'alpha.py').read_bytes(),b'def value(): return 1\n')
