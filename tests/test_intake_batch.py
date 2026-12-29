import subprocess
import unittest
from unittest.mock import patch
from roadmap.requirement_intake import read_blobs


class BatchFraming(unittest.TestCase):
    def test_exact_batch_identity_and_framing(self):
        oid='a'*40;selected=[('a.py',oid,3),('b.py',oid,3)];record=f'{oid} blob 3\n'.encode()+b'abc\n'
        with patch('roadmap.requirement_intake.subprocess.run',return_value=subprocess.CompletedProcess([],0,record*2,b'')) as run:
            self.assertEqual(read_blobs('.',selected),[b'abc',b'abc']);self.assertEqual(run.call_count,1)
        for malformed in (record+record+b'x',record+record[:-1],record.replace(b'blob',b'tree')*2,
                          record.replace(oid.encode(),b'b'*40)*2,record.replace(b'blob 3',b'blob 4')*2):
            with self.subTest(malformed=malformed[:50]),patch('roadmap.requirement_intake.subprocess.run',return_value=subprocess.CompletedProcess([],0,malformed,b'')):
                with self.assertRaises(ValueError):read_blobs('.',selected)
