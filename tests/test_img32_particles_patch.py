"""Image 32's particle loop patch: only the loop entry changes.

The loop itself is checked against the translation by the captured combat
batches (tests/test_job13_native_replay.c through scripts/build.ps1) and by
-SpuNativeValidate builds; this checks the patch's boundaries.
"""
import argparse
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from patches import port
from patches.patch_img32_particles import loop, patch
from patches.patch_job13_native import patch as patch_job13

SOURCE = ROOT/'generated/spu/spu_0031_at_00ECEC00/spu_recomp.c'
# The 01.36 lift's image; the patch runs on it under its 01.00 name.
SOURCE_0136 = ROOT/'generated/spu/spu_0031_at_00EF0900/spu_recomp.c'


def function(source, name):
    match = re.search(r'^(?:static )?void ' + name + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n', source, re.S | re.M)
    return match.group(1) if match else None


class Img32ParticlesPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = SOURCE if SOURCE.exists() else SOURCE_0136
        if not source.exists():
            raise unittest.SkipTest('Requires the locally generated BLUS30094 lift')
        cls.source = source.read_bytes().replace(b'\r\n', b'\n').decode('latin1')
        for old, new in port.SPU_IMAGES['01.36'].items():
            cls.source = cls.source.replace(new, old)
        cls.entry, cls.exit = loop(cls.source)
        cls.translated = 'img32_translated_' + cls.entry[-8:]

    def test_only_the_loop_entry_changes(self):
        base = patch_job13(self.source)
        patched = patch(self.source)
        # The translated entry keeps the original body; the exit is untouched.
        entry, exit_ = self.entry, self.exit
        self.assertEqual(function(patched, self.translated), function(base, entry))
        self.assertEqual(function(patched, exit_), function(base, exit_))
        wrapper = function(patched, entry)
        self.assertIn('haze_spu_region_ready(ctx)', wrapper)
        self.assertIn('img32_particles_run(ctx, 0u)', wrapper)
        self.assertEqual(patched.count('haze_img32_particles(ctx)'), 1)
        # Apart from the entry and the two includes, the source is the
        # audited job-13 patch.
        start = patched.index('static void ' + self.translated)
        end = patched.index('\n}\n', patched.index('void ' + entry + '(spu_context* ctx) {')) + 3
        restored = (patched[:start] + 'void ' + entry + '(spu_context* ctx) {\n' + function(base, entry) + '}\n' +
                    patched[end:])
        restored = restored.replace('#include "haze_img32_particles.h"\n#include "haze_spu_region.h"\n', '', 1)
        self.assertEqual(restored, base)

    def test_changed_image_and_repeated_patch_rejected(self):
        for source in (self.source + '\n', patch(self.source)):
            with self.assertRaises(ValueError):
                patch(source)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path)
    args, remainder = parser.parse_known_args()
    if args.source:
        SOURCE = args.source
    unittest.main(argv=[sys.argv[0], *remainder])
