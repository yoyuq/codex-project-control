"""Regression tests for cold start, bounded admission and fail-closed probes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock

from roadmap import windows_guard as guard, single, scheduling, task_capabilities as caps


class Lifecycle(unittest.TestCase):
    def test_host_capacity_accounts_for_physical_and_commit_pressure(self):
        mb=1024**2
        for available,remaining,slots in [(400,6000,2),(8192,900,2),(2048,8192,3),(8192,8192,4)]:
            self.assertEqual(guard.host_slots(available*mb,remaining*mb),slots)
        k=Mock()
        k.CreateMutexW.side_effect=[11,12,13]
        k.WaitForMultipleObjects.return_value=2
        with guard.admission(k,slots=3,group='ModelWorker'):
            self.assertEqual(k.WaitForMultipleObjects.call_args.args[0],3)
            self.assertIn('ModelWorker',k.CreateMutexW.call_args.args[-1])
        k.ReleaseMutex.assert_called_once_with(13)

    def test_control_disposes_unavailable_endpoint_and_proves_new_one(self):
        import socket
        factory=socket.socket
        failed=Mock()
        error=PermissionError()
        error.winerror=10013
        failed.bind.side_effect=error
        trace={'metrics':{}}
        sockets=[failed]
        def create(*args,**kwargs):
            return sockets.pop() if sockets else factory(*args,**kwargs)
        with patch.object(socket,'socket',side_effect=create):
            with guard.local_control(socket.AF_INET,'127.0.0.1',trace) as listener:
                self.assertGreater(listener.getsockname()[1],0)
        failed.close.assert_called_once()
        self.assertEqual(trace['metrics']['endpoint_reallocations'],[dict(stage='network.ipv4.bind',winerror=10013)])

    def test_control_persistent_failure_never_accepted(self):
        import socket
        error=PermissionError()
        error.winerror=10013
        trace={}
        with patch.object(socket,'socket') as factory:
            factory.return_value.bind.side_effect=error
            with self.assertRaises(PermissionError):
                guard.local_control(socket.AF_INET,'127.0.0.1',trace)
            self.assertEqual(factory.return_value.close.call_count,3)
        self.assertEqual(trace['stage'],'network.ipv4.bind')

    def test_progress_is_not_a_verdict(self):
        good=b'CPC_IMPORTS_START\nCPC_WINDOWS_GUARD_VERIFIED\n'
        steps=guard.READY+b'CPC_FILES_VERIFIED\nCPC_NETWORK_CHECKED\n'
        guard.check_probe(0,good,steps,None,0.2)
        for rc,out,err,why,stage in [
            (125,b'',b'','startup_timeout','launch'),
            (125,b'CPC_IMPORTS_START\n',b'','startup_timeout','imports'),
            (125,b'',guard.READY,'timeout','filesystem'),
            (1,b'',guard.READY+b'CPC_FILES_VERIFIED\n',None,'network'),
            (0,good,b'',None,'imports'),
            (0,good+b'noise',steps,None,'child'),
            (125,good,steps,'timeout','child'),
            (0,good,steps,'output_limit','child'),
        ]:
            with self.subTest(stage=stage,rc=rc,why=why):
                with self.assertRaises(guard.GuardFailure) as raised:
                    guard.check_probe(rc,out,err,why,11.5)
                d=raised.exception.diagnostic
                self.assertEqual(d['stage'],'probe.'+stage)
                self.assertEqual(d['exit'],rc)
                self.assertEqual(d['elapsed_ms'],11500)

    def test_busy_queue_never_launches_or_leaks(self):
        k=Mock()
        k.CreateMutexW.side_effect=[11,12]
        k.WaitForMultipleObjects.return_value=258
        with patch.object(guard,'api',return_value=(k,None,None)),patch.object(guard,'_isolated') as run:
            with self.assertRaisesRegex(guard.GuardFailure,'queue_timeout'):
                guard.guarded_oracle('oracle.python',None,{},b'')
            run.assert_not_called()
        k.ReleaseMutex.assert_not_called()
        self.assertEqual(k.CloseHandle.call_count,2)

    def test_bulk_wait_shares_budget_and_releases_before_execution(self):
        k=Mock()
        k.CreateMutexW.side_effect=[11,12,13]
        k.WaitForSingleObject.return_value=128
        k.WaitForMultipleObjects.return_value=1
        with patch.object(guard.time,'monotonic',side_effect=[1,11]):
            with guard.admission(k,bulk=True):
                k.ReleaseMutex.assert_called_once_with(13)
                self.assertEqual(k.WaitForMultipleObjects.call_args.args[-1],guard.QUEUE_MS-10000)
        self.assertEqual(k.ReleaseMutex.call_args.args,(12,))
        self.assertEqual(k.CloseHandle.call_count,3)

    def test_bulk_timeout_does_not_acquire_slot(self):
        k=Mock()
        k.CreateMutexW.side_effect=[11,12,13]
        k.WaitForSingleObject.return_value=258
        with self.assertRaisesRegex(guard.GuardFailure,'queue_timeout'):
            with guard.admission(k,bulk=True):
                self.fail('admitted after queue timeout')
        k.WaitForMultipleObjects.assert_not_called()
        k.ReleaseMutex.assert_not_called()
        self.assertEqual(k.CloseHandle.call_count,3)

    def test_release_on_failure_and_abandoned_owner(self):
        for slot in (0,1,128,129):
            k=Mock()
            k.CreateMutexW.side_effect=[11,12]
            k.WaitForMultipleObjects.return_value=slot
            with self.assertRaisesRegex(ValueError,'intentional'):
                with guard.admission(k):
                    raise ValueError('intentional')
            k.ReleaseMutex.assert_called_once_with(11+slot%128)
            self.assertEqual(k.CloseHandle.call_count,2)

    def test_diagnosis_reaches_supervisor(self):
        err=guard.GuardFailure('probe.imports','startup_timeout',exit=125,elapsed_ms=25100)
        with patch.object(caps.sys,'platform','win32'),patch.object(caps,'capability_check',return_value={'availability':'prerequisites_present'}),patch.object(guard,'guarded_oracle',side_effect=err):
            proof=caps.oracle_runner('oracle.python',None,None,{},b'',[])
        self.assertEqual(proof['reason'],'guard_unavailable')
        self.assertFalse(proof['passed'])
        for phase in ('baseline','candidate','independent exam'):
            with self.assertRaises(single.Blocked) as raised:
                single.check_guard(proof,phase)
            row=scheduling.failure(raised.exception)
            self.assertEqual(row['phase'],'blocked_capability')
            self.assertIn('stage=probe.imports reason=startup_timeout exit=125 elapsed_ms=25100',row['reason'])
            self.assertIn(phase,row['reason'])


@unittest.skipUnless(sys.platform=='win32','requires actual AppContainer')
class NativeLifecycle(unittest.TestCase):
    def setUp(self):
        self.state=Path(self.enterContext(tempfile.TemporaryDirectory()))

    def verify(self,script=None):
        return caps.oracle_runner('oracle.python',Path.cwd(),self.state,{'gamma.py':b'answer=42\n'},
                 script or b'import gamma,json; print(json.dumps(dict(checks=[dict(id="ok",passed=gamma.answer==42)])))',['ok'])

    def test_real_slow_start_and_unmodified_controls(self):
        # Exceed the old shared 10s deadline before any policy checks.
        delayed=guard.PROBE.replace('import os,socket','import time; time.sleep(11)\nimport os,socket')
        self.assertNotEqual(delayed,guard.PROBE)
        with patch.object(guard,'PROBE',delayed):
            result=self.verify()
        self.assertTrue(result['passed'],result)
        self.assertFalse(list(self.state.iterdir()))

    def test_stuck_control_blocks_without_launching_oracle(self):
        stuck=guard.PROBE.replace('def denied(fn):','import time; time.sleep(5)\ndef denied(fn):')
        with patch.object(guard,'PROBE',stuck),patch.object(guard,'PROBE_SECONDS',1),patch.object(guard,'run',wraps=guard.run) as spy:
            result=self.verify()
        self.assertFalse(result['passed'])
        self.assertEqual(result['diagnostic']['stage'],'probe.filesystem')
        self.assertEqual(result['diagnostic']['reason'],'timeout')
        self.assertEqual(spy.call_count,1)
        self.assertTrue(spy.call_args.kwargs['probe_only'])
        self.assertFalse(list(self.state.iterdir()))

    def test_candidate_cannot_extend_deadline(self):
        script=b'import time,sys; print("CPC_BOOT_WAIT",file=sys.stderr,flush=True); print("CPC_IMPORTS_READY",file=sys.stderr,flush=True); time.sleep(5)'
        with patch.object(guard,'ORACLE_SECONDS',1):
            result=self.verify(script)
        self.assertEqual(result['reason'],'oracle_timeout',result)
        self.assertFalse(result['passed'])

    def test_bootstrap_timeout_cannot_enter_business_script(self):
        delayed='import time; time.sleep(4)\n'+guard.BOOT_GATE
        with patch.object(guard,'BOOT_GATE',delayed),patch.object(guard,'STARTUP_SECONDS',2):
            # Only delay the business prelude. The real probe retains its own startup limit.
            original=guard.run
            def launch(*args,**kw):
                with patch.object(guard,'STARTUP_SECONDS',25 if kw.get('probe_only') else 2):
                    return original(*args,**kw)
            with patch.object(guard,'run',side_effect=launch):
                result=self.verify()
        self.assertFalse(result['passed'],result)
        self.assertEqual(result['diagnostic']['stage'],'oracle.bootstrap')
        self.assertEqual(result['diagnostic']['reason'],'startup_timeout')
        self.assertFalse(list(self.state.iterdir()))
