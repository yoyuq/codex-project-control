"""Exercise actual file replacements with rollback and stale-state checks."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from roadmap import workspace_delivery as delivery
from roadmap.contract import Blocked


class Transaction(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.original={'module.py':b'old\n','test_module.py':None}
        self.new={'module.py':b'new\n','test_module.py':b'test\n'}
        self.target=self.root/'module.py'
        self.test=self.root/'test_module.py'
        self.target.write_bytes(b'old\r\n')
        self.flow=dict(patch={'tree':'x'},target=dict(head='h',index='i',conflict=False,
                       before={'module.py':delivery.signature(b'old\r\n'),'test_module.py':None}))
        self.enterContext(patch.object(delivery,'check_target'))

    def apply(self, verify, checkpoint=lambda:None):
        delivery.apply(self.root,self.flow,self.original,self.new,lambda:None,verify,checkpoint)

    def test_failed_final_check_rolls_back_exact_original_bytes(self):
        with self.assertRaises(Blocked):
            self.apply(lambda data:dict(passed=False))
        self.assertEqual(self.target.read_bytes(),b'old\r\n')
        self.assertFalse(self.test.exists())

    def test_late_user_edit_never_overwritten(self):
        def verify(data):
            self.target.write_bytes(b'new personal changes')
            return dict(passed=True)
        with self.assertRaises(Blocked):
            self.apply(verify)
        self.assertEqual(self.target.read_bytes(),b'new personal changes')
        self.assertFalse(self.test.exists())
        self.assertEqual(self.flow['journal']['rollback_incomplete'],['module.py'])

    def test_pause_between_files_reverts_then_resumes(self):
        def pause():
            if self.target.read_bytes()==b'new\n':
                raise Blocked('paused','pause')
        with self.assertRaises(Blocked) as failure:
            self.apply(lambda data:dict(passed=True),pause)
        self.assertEqual(failure.exception.code,'paused')
        self.assertEqual(self.target.read_bytes(),b'old\r\n')
        self.apply(lambda data:dict(passed=True))
        self.assertEqual(self.target.read_bytes(),b'new\n')
        self.assertTrue(self.flow['journal']['verified'])

    def test_changed_before_apply_is_never_written(self):
        self.target.write_bytes(b'personal')
        with self.assertRaises(Blocked):
            self.apply(lambda data:dict(passed=True))
        self.assertEqual(self.target.read_bytes(),b'personal')
        self.assertFalse(self.test.exists())

    def test_new_path_collision_before_write(self):
        self.test.write_bytes(b'other')
        with self.assertRaises(Blocked):
            self.apply(lambda data:dict(passed=True))
        self.assertEqual(self.test.read_bytes(),b'other')
        self.assertEqual(self.target.read_bytes(),b'old\r\n')
