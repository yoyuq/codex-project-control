"""Concurrency, dependency invalidation and deterministic cache semantics."""
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from roadmap import contract, scheduling
from roadmap.knowledge_adapter import Snapshot


class Scheduling(unittest.TestCase):
    def test_completion_orders(self):
        for slow in ('A','B'):
            with self.subTest(slow=slow):
                lanes={n:dict(id=n,deps=['A','B'] if n=='C' else [],phase='queued') for n in 'ABC'}
                order=[]
                barrier=threading.Barrier(2,timeout=10)
                def prepare(lane):
                    n=lane['id']
                    def perform():
                        if n!='C':
                            barrier.wait()
                            if n==slow:
                                time.sleep(.1)
                        else:
                            self.assertEqual(sorted(order),['A','B'])
                        order.append(n)
                        return dict(phase='accepted')
                    return [n+'.py'],Path('unused'),perform
                scheduling.schedule(lanes,2,prepare,lambda:None)
                self.assertEqual(order[-2:],[slow,'C'])

    def test_conflict_and_wait(self):
        lanes={n:dict(id=n,deps=[],phase='queued') for n in 'ABC'}
        called=[]
        def prepare(lane):
            def work():
                called.append(lane['id'])
                return dict(phase='approval_wait' if lane['id']=='A' else 'accepted')
            return [dict(A='one',B='ONE',C='two')[lane['id']]],Path('unused'),work
        scheduling.schedule(lanes,3,prepare,lambda:None)
        self.assertEqual(sorted(called),['A','C'])
        self.assertEqual(lanes['B']['phase'],'conflict')
        self.assertEqual(lanes['C']['phase'],'accepted')

    def test_initializer_invalidation(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        files={'pkg/__init__.py':b'FLAG=1','pkg/reader.py':b'def read(): pass'}
        from unittest.mock import patch
        import hashlib
        def scan():
            k=Snapshot(root,'package')
            selected=[(p,hashlib.sha1(b'blob '+str(len(v)).encode()+b'\\0'+v).hexdigest(),len(v))
                      for p,v in files.items()]
            with patch('roadmap.knowledge_adapter.read_blobs',return_value=list(files.values())):
                k.read(None,'pin',selected)
            k.options('pkg/reader.py','',{},lambda *args:[])
            return k.stats['reused']
        self.assertEqual((scan(),scan()),(0,1))
        files['pkg/__init__.py']=b'FLAG=2'
        self.assertEqual(scan(),0)

    def test_incremental_contracts(self):
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo=tmp/'app'
        repo.mkdir()
        def git(*cmd):
            return subprocess.check_output(['git','-C',str(repo),'-c','user.name=test','-c','core.autocrlf=false',
                                             '-c','user.email=test@example.org',*cmd]).decode().strip()
        git('init','-q','--template=')
        for name in ['alpha','beta','gamma','delta']:
            prefix={'gamma':'from alpha import alpha\n','delta':'__import__("beta")\n'}.get(name,'')
            (repo/(name+'.py')).write_text(prefix+f'def {name}(x):\n    """>>> {name}(4)\n    True\n    """\n    return x<4\n')
        git('add','.')
        git('commit','-qm','fixture')

        def discover(name,on=True):
            k=Snapshot(tmp/'knowledge',str(repo),on)
            result=contract.discover(repo,git('rev-parse','HEAD'),'fix '+name,knowledge=k)
            self.assertEqual(result['function'],name)
            return result,k.stats
        a,cold=discover('alpha')
        b,warm=discover('beta')
        self.assertEqual((cold['blob_reads'],warm['blob_reads'],warm['reused']),(4,0,3))
        self.assertEqual(warm['unknown'],['delta.py'])
        self.assertEqual(discover('beta',False)[0],b)
        f=repo/'alpha.py'
        f.write_text(f.read_text().replace('x<4','x<=4'))
        git('commit','-qam','upstream')
        changed,stats=discover('alpha')
        self.assertNotEqual(changed,a)
        self.assertEqual((stats['blob_reads'],stats['analyzed'],stats['reused']),(1,3,1))
        for file in (tmp/'knowledge').glob('*/b-*'):
            file.write_bytes(b'{}')
        self.assertEqual(discover('alpha')[0],changed)
