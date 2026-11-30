"""Fail closed on a changed job-list poll, predicate or delay call."""
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from patches.patch_job_list_wait import patch,CALL,DECLARATION,DIGESTS
from patches.patch_title_prompt import patch as patch_title

class JobListWaitPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=ROOT/'generated/ppu/ppu_recomp_002.cpp'
        if not path.exists():raise unittest.SkipTest('Requires private BLUS30094 lift')
        cls.source=path.read_bytes().replace(b'\r\n',b'\n').decode('latin1')

    def test_only_the_delay_call_changes_and_composes(self):
        for source in (self.source,patch_title(self.source)):
            result=patch(source)
            self.assertEqual(result.count('haze_job_list_wait_call(ctx)'),1)
            restored=result.replace(DECLARATION,'',1)
            restored=restored.replace(CALL.replace('func_0068EFC0','haze_job_list_wait_call'),CALL,1)
            self.assertEqual(restored,source)
            self.assertEqual(result.count('func_004771A0(ctx)'),source.count('func_004771A0(ctx)'))

    def test_reject_changed_boundary_or_repeat(self):
        for address in DIGESTS:
            entry=f'void func_{address}(ppu_context* ctx) {{'
            with self.subTest(address=address),self.assertRaises(ValueError):
                patch(self.source.replace(entry,entry+'\n        /* changed */',1))
        with self.assertRaises(ValueError):patch(patch(self.source))

if __name__=='__main__':unittest.main()
