"""Asset-free checks of the condition-register local pass (scripts/patches/ppu_cr_locals.py).

A synthetic lifted module covers compares, branches, lifted calls that change
the register, a drained indirect call, an HLE import that returns directly, a
jump table whose default calls out, a register move, and a Haze patch helper
that changes the register before its line jumps to a named label. It is
compiled as
written and as transformed; both must leave the same registers for every
input.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from patches import ppu_cr_locals

PRELUDE = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct ppu_context { uint64_t gpr[32]; uint32_t cr; uint64_t lr; uint64_t ctr; } ppu_context;
static void (*g_trampoline_fn)(void*);
#define DRAIN_TRAMPOLINE(ctx) do { while (g_trampoline_fn) { void(*_tf)(void*) = g_trampoline_fn; g_trampoline_fn = 0; _tf((void*)(ctx)); } } while (0)
static void ps3_indirect_call(ppu_context* ctx) { ctx->cr ^= 0x00F00000u; ctx->gpr[3] += 7; }
static void ps3_hle_call(unsigned nid, ppu_context* ctx) { ctx->cr = nid; }
/* A Haze patch helper: handles some calls natively and the line then jumps. */
static int haze_try(ppu_context* ctx) { if (ctx->gpr[3] % 3) return 0; ctx->cr ^= 0x0F000000u; return 1; }
void func_00001000(ppu_context* ctx);
void func_00002000(ppu_context* ctx);
void func_00003000(ppu_context* ctx);
'''

MODULE = r'''void func_00001000(ppu_context* ctx) {
        ctx->cr = (ctx->cr & ~(0xFu << 28)) | (2u << 28);
        if (ctx->gpr[3] & 1) return;
        ctx->gpr[4] = ctx->cr;
}

void func_00002000(ppu_context* ctx) {
        ps3_hle_call(0x1234u, ctx); return;  /* import stub */
}

void func_00003000(ppu_context* ctx) {
        { int64_t a = (int32_t)ctx->gpr[3]; int64_t b = 5; uint32_t cr_val = (a < b) ? 8 : (a > b) ? 4 : 2; ctx->cr = (ctx->cr & ~(0xFu << 0)) | (cr_val << 0); }
        if (((ctx->cr >> 0) & 8)) goto loc_00003020;
        ctx->lr = 0x00003010; func_00001000(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[5] = ctx->cr;
loc_00003020:
        ctx->cr = (ctx->cr & 0xFFF0FFFFu) | ((uint32_t)ctx->gpr[6] & 0x000F0000u);
        if (((ctx->cr >> 4) & 2)) goto loc_00003040;
        ps3_indirect_call(ctx); DRAIN_TRAMPOLINE(ctx);
        ctx->gpr[7] = ctx->cr;
loc_00003040:
        if (ctx->gpr[3] < 8 && haze_try(ctx)) goto haze_done;
        ctx->cr = ctx->cr + 1;
haze_done:
        ctx->gpr[10] = ctx->cr;
        if (ctx->gpr[3] == 9) { ctx->lr = 0x00003048; func_00002000(ctx); DRAIN_TRAMPOLINE(ctx); ctx->gpr[8] = ctx->cr; return; }
        ctx->ctr = ctx->gpr[3];
        switch ((uint32_t)ctx->ctr) { case 1u: goto loc_00003060; case 2u: { g_trampoline_fn = (void(*)(void*))func_00001000; return; }
        default: ps3_indirect_call(ctx); return; }
loc_00003060:
        ctx->gpr[9] = ctx->cr;
}
'''

MAIN = r'''
int main(void) {
    for (uint64_t x = 0; x < 12; ++x)
        for (uint32_t r6 = 0; r6 < 0x40000u; r6 += 0x10000u) {
            ppu_context ctx = {0};
            ctx.gpr[3] = x; ctx.gpr[6] = r6; ctx.cr = 0x13572468u;
            func_00003000(&ctx);
            DRAIN_TRAMPOLINE(&ctx);
            printf("%llx %08x", (unsigned long long)x, ctx.cr);
            for (int r = 3; r < 11; ++r) printf(" %llx", (unsigned long long)ctx.gpr[r]);
            printf("\n");
        }
    return 0;
}
'''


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


class PpuCrLocals(unittest.TestCase):
    def test_rewrite(self):
        patched, changed = ppu_cr_locals.patch(MODULE)
        self.assertEqual(changed, 2)                       # func_00002000 never names ctx->cr
        self.assertNotIn('ctx->cr >>', patched)
        self.assertIn('        uint32_t _cr = ctx->cr;\n', patched)
        self.assertIn('ctx->cr = _cr; ctx->lr = 0x00003010; func_00001000(ctx); DRAIN_TRAMPOLINE(ctx); _cr = ctx->cr;',
                      patched)
        # A return after a call keeps the callee's register; a plain one stores the local.
        self.assertIn('ps3_hle_call(0x1234u, ctx); return;', patched)
        self.assertIn('if (ctx->gpr[3] & 1) { ctx->cr = _cr; return; }', patched)
        # The store goes after a label, where a jump to it lands.
        self.assertIn('        default: ctx->cr = _cr; ps3_indirect_call(ctx); return; } _cr = ctx->cr;', patched)
        # A jump taken after a call reloads the register first.
        self.assertIn('if (ctx->gpr[3] < 8 && haze_try(ctx)) { _cr = ctx->cr; goto haze_done; } _cr = ctx->cr;', patched)
        with self.assertRaises(ValueError):
            ppu_cr_locals.patch(MODULE.replace('gpr[9]', 'gpr[_cr]'))

    def test_execution(self):
        compiler = clang_cl()
        if not compiler:
            self.skipTest('clang-cl is unavailable')
        patched, _ = ppu_cr_locals.patch(MODULE)
        outputs = []
        with tempfile.TemporaryDirectory(prefix='haze-cr-') as name:
            temp = Path(name)
            for label, module in (('original', MODULE), ('patched', patched)):
                (temp / f'{label}.cpp').write_text(PRELUDE + module + MAIN)
                exe = temp / f'{label}.exe'
                built = subprocess.run([compiler, '/nologo', '/TP', '/O2', '/W0', str(temp / f'{label}.cpp'),
                                        f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
                self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
                run = subprocess.run([str(exe)], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                outputs.append(run.stdout)
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(len(outputs[0].splitlines()), 48)


if __name__ == '__main__':
    unittest.main()
