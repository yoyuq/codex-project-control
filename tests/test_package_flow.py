import concurrent.futures
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from roadmap import framework_flow as flow, model_worker, windows_guard
from test_model_worker import stream


class Portable(unittest.TestCase):
    def test_async_signature(self):
        src='async def fetch(url):\n    return url\n'
        self.assertIn('fetch',flow.catalog({'api.py':src.encode()})['api.py'])
        with self.assertRaises(ValueError):
            flow.regions.splice(src,'fetch',src.replace('async ',''))
        self.assertIn('strip',flow.regions.splice(src,'fetch',src.replace('return url','return url.strip()')))

    def test_index_and_exact_ownership(self):
        index=flow.catalog({'app/core.py':b'class Query:\n    def first(self): pass\n',
                            'utils/client.py':b'def parse(raw): pass\n'})
        self.assertEqual(index,{'app/core.py':{'Query':['first']},'utils/client.py':{'parse':[]}})
        a=dict(path='app/core.py',symbol='Query',goal='first',failures=['a'])
        b=dict(path='utils/client.py',symbol='parse',goal='parse',failures=['b'])
        tasks=model_worker.parse('locate',stream(dict(tasks=[a,b])),{})['tasks']
        flow.allocate(tasks,index,['a','b'])
        for rows in ([a],[a,a],[a,b|dict(symbol='unknown')],[a,b|dict(failures=['a'])],
                     [a,a|dict(failures=['b'])]):
            with self.assertRaises(ValueError):
                flow.allocate(rows,index,['a','b'])

    def test_anchors(self):
        edits=[dict(before='abc',after='de'),dict(before='de',after='')]
        parsed=model_worker.parse('revise',stream(dict(edits=edits)),{})
        self.assertEqual(flow.replace('abc-de',parsed['edits']),'de-')
        for old in ('ab','abc','absent','-'):
            with self.assertRaises(ValueError):
                flow.replace('abc--de',edits+[dict(before=old,after='x')])

    def test_worker_scope(self):
        with self.assertRaises(ValueError):
            model_worker.parse('narrow',stream(dict(paths=['unknown.py'])),dict(paths=['app.py']))
        with self.assertRaises(ValueError):
            model_worker.parse('revise',stream(dict(edits=[dict(before='x',after='',file='m')])),{})
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            binary=base/'codex.exe'
            binary.write_bytes(b'one')
            args=(base/'repo',base/'out')
            actor=model_worker.team(binary,*args,structured=True,package=True)['host']
            model_worker.validate(actor,*args)
            binary.write_bytes(b'two')
            with self.assertRaises(ValueError):
                model_worker.validate(actor,*args)

    def test_immutable_runtime(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(windows_guard,'_runtime_snapshot',None):
            base=Path(tmp).resolve()
            for name in ('encodings/__init__.py','module.py','site-packages/app.py','__pycache__/old.pyc'):
                path=base/'Lib'/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'abc')
            with concurrent.futures.ThreadPoolExecutor(6) as pool:
                blobs=list(pool.map(windows_guard._stdlib,[base]*12))
            self.assertTrue(all(b is blobs[0] and isinstance(b,bytes) for b in blobs))
            with zipfile.ZipFile(io.BytesIO(blobs[0])) as z:
                self.assertEqual(z.namelist(),['encodings/__init__.py','module.py','module.pyc'])
                import importlib.util
                self.assertEqual(z.read('module.pyc')[8:16],importlib.util.source_hash(b'abc'))
                self.assertEqual(z.read(z.namelist()[0]),b'abc')

    def test_git_failure_is_specific_and_redacted(self):
        from roadmap import requirement_intake as intake
        from subprocess import CompletedProcess
        failure=CompletedProcess([],128,b'',b'sensitive checkout diagnostic')
        with patch.object(intake,'local_git_executable',return_value='git'), \
                patch.object(intake.subprocess,'run',return_value=failure):
            with self.assertRaisesRegex(ValueError,'ls-tree, exit=128') as raised:
                intake.local_git(Path.cwd(),'ls-tree','HEAD')
            self.assertNotIn('sensitive',str(raised.exception))

    def test_incomplete_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            (out/'exchange').mkdir()
            (out/'exchange/a.json').write_bytes(b'{"state":"in_flight"}')
            with self.assertRaises(ValueError):
                flow.receipts(out)
