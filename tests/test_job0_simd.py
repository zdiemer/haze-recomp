"""Asset-free checks of the job-0 SIMD kernel generator on a synthetic loop."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from patches.job0_simd import kernel

LOOP = '''void spu_test_spu_func_00000100(spu_context* ctx) {
loc_00000100:
        ctx->gpr[10] = spu_ai(ctx->gpr[10], 1);
        ctx->gpr[3] = spu_ls_read128(ctx, ctx->gpr[20]._u32[0] + 0x0);
        ctx->gpr[11] = spu_cgt(ctx->gpr[30], ctx->gpr[10]);
        ctx->gpr[4] = spu_shufb(ctx->gpr[3], ctx->gpr[3], ctx->gpr[40]);
        /* nop */;
        ctx->gpr[5] = spu_fm(ctx->gpr[4], ctx->gpr[41]);
        ctx->gpr[6] = spu_fma(ctx->gpr[5], ctx->gpr[41], ctx->gpr[3]);
        ctx->gpr[7] = spu_and(ctx->gpr[6], ctx->gpr[42]);
        ctx->gpr[8] = spu_fa(ctx->gpr[5], ctx->gpr[6]);
        ctx->gpr[9] = spu_cflts(ctx->gpr[8], 150);
        ctx->gpr[20] = spu_ai(ctx->gpr[20], 16);
        spu_ls_write128(ctx, ctx->gpr[21]._u32[0] + 0x0, ctx->gpr[9]);
        ctx->gpr[21] = spu_ai(ctx->gpr[21], 16);
        if (ctx->gpr[11]._u32[0] != 0) goto loc_00000100;
        { ctx->pc = 0x200; g_spu_trampoline_fn = spu_test_spu_func_00000200; return; }
}
'''


class Job0Simd(unittest.TestCase):
    def generate(self, source=LOOP):
        return kernel(source, 'simd', 'step')

    def test_shape(self):
        text, stats = self.generate()
        self.assertEqual(stats['carried'], [10, 20, 21])
        self.assertEqual(stats['controls'], 1)
        # r6 reaches a bitwise consumer; r8 is final but only after the loop.
        self.assertEqual(stats['escapes'], 1)
        self.assertEqual(stats['finals'], 2)
        self.assertIn('static __attribute__((noinline)) void step(spu_context* ctx) {', text)
        self.assertIn('_mm_permutexvar_epi8(x40, r3)', text)
        self.assertIn('_mm_fmadd_ps(', text)
        self.assertIn('_mm_cvttps_epi32(_mm_mul_ps(', text)
        self.assertIn('ctx->pc = 0x200; g_spu_trampoline_fn = spu_test_spu_func_00000200;', text)
        # The flag check and fallback precede the store; the store follows.
        check = text.index('if (bad | (_mm_getcsr()')
        self.assertLess(text.index('r9 = _mm_cvttps_epi32'), check)
        self.assertLess(check, text.index('haze_job0_simd_st('))
        step = text[:text.index('static HAZE_JOB0_SIMD_TARGET')]
        self.assertIn('spu_ls_write128(ctx', step)
        self.assertNotIn('goto loc_00000100', step)

    def test_rejects_unsupported(self):
        cases = {
            'operation': LOOP.replace('spu_and(', 'spu_nand('),
            'store order': LOOP.replace('        ctx->gpr[20] = spu_ai(ctx->gpr[20], 16);\n', '').replace(
                '        ctx->gpr[21] = spu_ai(ctx->gpr[21], 16);\n',
                '        ctx->gpr[12] = spu_fa(ctx->gpr[5], ctx->gpr[5]);\n'),
            'loop-variant control': LOOP.replace('gpr[21] = spu_ai(ctx->gpr[21]', 'gpr[40] = spu_ai(ctx->gpr[40]'),
            'channel': LOOP.replace('/* nop */;', 'spu_wrch(ctx, 16, ctx->gpr[3]);'),
            'branch target': LOOP.replace('goto loc_00000100', 'goto loc_00000104'),
        }
        for name, source in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.generate(source)

    def test_compare_loop(self):
        # A depth-pyramid shape: float compares and selects, repeating while
        # its counter compare is zero.
        source = '''void spu_test_spu_func_00000300(spu_context* ctx) {
loc_00000300:
        ctx->gpr[3] = spu_ls_read128(ctx, ctx->gpr[20]._u32[0] + ctx->gpr[22]._u32[0]);
        ctx->gpr[23] = spu_ai(ctx->gpr[23], 1);
        ctx->gpr[4] = spu_ls_read128(ctx, ctx->gpr[21]._u32[0] + 0x10);
        ctx->gpr[5] = spu_fcgt(ctx->gpr[3], ctx->gpr[4]);
        ctx->gpr[6] = spu_selb(ctx->gpr[3], ctx->gpr[4], ctx->gpr[5]);
        ctx->gpr[7] = spu_ceq(ctx->gpr[24], ctx->gpr[23]);
        ctx->gpr[20] = spu_ai(ctx->gpr[20], 16);
        spu_ls_write128(ctx, ctx->gpr[21]._u32[0] + 0x0, ctx->gpr[6]);
        ctx->gpr[21] = spu_ai(ctx->gpr[21], 32);
        if (ctx->gpr[7]._u32[0] == 0) goto loc_00000300;
        { ctx->pc = 0x400; g_spu_trampoline_fn = spu_test_spu_func_00000400; return; }
}
'''
        text, stats = self.generate(source)
        self.assertEqual(stats['escapes'] + stats['finals'], 0)
        self.assertIn('r5 = _mm_cmpgt_epi32(haze_job0_simd_fkey(r3), haze_job0_simd_fkey(r4));', text)
        self.assertIn('r7 = _mm_cmpeq_epi32(r24, r23);', text)
        self.assertIn('} while (haze_job0_simd_word(r7) == 0);', text)
        self.assertIn('haze_job0_simd_ld(ls, haze_job0_simd_word(r20) + haze_job0_simd_word(r22))', text)

    def test_float_compare_key(self):
        compiler = clang_cl()
        root = Path(__file__).resolve().parents[1]
        sdk = root / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        program = r'''
#include "haze_job0_simd.h"
#include <stdio.h>
static const uint32_t edges[] = {0, 0x80000000u, 1, 0x80000001u, 0x007FFFFFu, 0x807FFFFFu, 0x00800000u,
    0x80800000u, 0x3F800000u, 0xBF800000u, 0x7F7FFFFFu, 0xFF7FFFFFu, 0x7F800000u, 0xFF800000u,
    0x7FC00000u, 0xFFFFFFFFu, 0x7FFFFFFFu, 0x40490FDBu, 0xC0490FDBu};
static HAZE_JOB0_SIMD_TARGET int gt(uint32_t a, uint32_t b) {
    return _mm_cvtsi128_si32(_mm_cmpgt_epi32(haze_job0_simd_fkey(_mm_set1_epi32((int)a)),
                                             haze_job0_simd_fkey(_mm_set1_epi32((int)b)))) != 0;
}
int main(void) {
    if (!haze_job0_simd_supported()) { puts("skip"); return 0; }
    const unsigned n = sizeof edges / sizeof edges[0];
    unsigned checked = 0, wrong = 0;
    uint32_t x = 0x12345678u;
    for (unsigned i = 0; i < n + 4000; ++i)
        for (unsigned j = 0; j < n + 40; ++j) {
            uint32_t a = i < n ? edges[i] : (x = x * 1664525u + 1013904223u);
            uint32_t b = j < n ? edges[j] : (x = x * 1664525u + 1013904223u);
            if (gt(a, b) != spu_float_gt(a, b)) ++wrong;
            ++checked;
        }
    printf("%u %u\n", checked, wrong);
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='haze-fkey-') as name:
            temp = Path(name)
            (temp / 'fkey.c').write_text(program)
            exe = temp / 'fkey.exe'
            build = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', f'/I{sdk}', f'/I{root / "port"}',
                                    str(temp / 'fkey.c'), f'/Fe{exe}', f'/Fo{temp}\\'],
                                   capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            if run.stdout.strip() == 'skip':
                self.skipTest('the host lacks AVX-512 VBMI')
            checked, wrong = map(int, run.stdout.split())
            self.assertGreater(checked, 100000)
            self.assertEqual(wrong, 0)


def clang_cl():
    found = shutil.which('clang-cl')
    if found:
        return found
    vswhere = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / \
        'Microsoft Visual Studio/Installer/vswhere.exe'
    if vswhere.is_file():
        vs = subprocess.run([str(vswhere), '-latest', '-property', 'installationPath'],
                            capture_output=True, text=True).stdout.strip()
        candidate = Path(vs) / 'VC/Tools/Llvm/x64/bin/clang-cl.exe'
        if candidate.is_file():
            return str(candidate)
    return None


if __name__ == '__main__':
    unittest.main()
