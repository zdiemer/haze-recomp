"""Asset-free checks of the SPU loop-region fusion generator on a synthetic image.

The synthetic region has a loop split over two functions, a member with its
own internal loop, a local-store load and store, and an exit to a function
outside the region. The execution check compiles it three ways: fused, with
the gate closed (original bodies through the trampoline) and with the
validation hook, which compares registers, local store and exit state.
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
from patches.spu_region import fuse_region

PREFIX = 'spu_t_spu_func_'
MEMBERS = (0x110, 0x120, 0x140)


def tail(target):
    return f'{{ ctx->pc = 0x{target:X}; g_spu_trampoline_fn = {PREFIX}{target:08X}; return; }}'


IMAGE = f'''#include "spu_recomp.h"
#include "spu_helpers.h"

void {PREFIX}00000100(spu_context* ctx) {{
        ctx->gpr[80] = spu_il(0);
        ctx->gpr[81] = spu_il(0);
        ctx->gpr[5] = spu_il(0);
        {tail(0x140)}
}}

void {PREFIX}00000110(spu_context* ctx) {{
        ctx->gpr[7] = spu_shli(ctx->gpr[80], 2);
        ctx->gpr[8] = spu_ls_read128(ctx, ctx->gpr[7]._u32[0] + 0x400);
        ctx->gpr[8] = spu_rotqby(ctx->gpr[8], ctx->gpr[7]);
        ctx->gpr[81] = spu_a(ctx->gpr[81], ctx->gpr[8]);
        ctx->gpr[80] = spu_ai(ctx->gpr[80], 1);
        /* nop */;
        {tail(0x120)}
}}

void {PREFIX}00000120(spu_context* ctx) {{
        ctx->gpr[4] = spu_ceqi(ctx->gpr[80], 10);
        if (ctx->gpr[4]._u32[0] == 0) {tail(0x110)}
        spu_ls_write128(ctx, 0x800, ctx->gpr[81]);
        {tail(0x130)}
}}

void {PREFIX}00000130(spu_context* ctx) {{
        ctx->gpr[9] = spu_il(9);
        {tail(0x130)}
}}

void {PREFIX}00000140(spu_context* ctx) {{
loc_00000140:
        ctx->gpr[5] = spu_ai(ctx->gpr[5], 1);
        ctx->gpr[6] = spu_ceqi(ctx->gpr[5], 3);
        if (ctx->gpr[6]._u32[0] == 0) goto loc_00000140;
        {tail(0x110)}
}}

static const spu_func_entry spu_function_table[] = {{
    {{ 0x100u, {PREFIX}00000100, "" }},
}};
'''

HARNESS = r'''
#include "haze_spu_region.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
SPU_THREAD_LOCAL uint32_t g_spu_pch[8];
SPU_THREAD_LOCAL unsigned g_spu_pch_n;
int g_spu_ls_watch_n = 0;
volatile int g_yz_lockstep_on = 0;
void spu_t_spu_func_00000100(spu_context*);
static unsigned hops;

void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr;
}
// The whole-function validator drains to the link; regions never call it.
void spu_drain_call(spu_context* ctx, uint32_t return_pc) { (void)ctx; (void)return_pc; abort(); }

static void put32(uint8_t* ls, uint32_t at, uint32_t value) {
    ls[at] = (uint8_t)(value >> 24); ls[at + 1] = (uint8_t)(value >> 16);
    ls[at + 2] = (uint8_t)(value >> 8); ls[at + 3] = (uint8_t)value;
}

int main(int argc, char** argv) {
    static spu_context ctx;
    ctx.ls = ctx.ls_store;
    g_spu_smc_watch = 0;
    g_spu_ls_probe = argc > 1 ? 1 : 0;   /* "original": a diagnostic hook closes the gate */
    for (uint32_t i = 0; i < 10; ++i) put32(ctx.ls, 0x400 + 4 * i, 3 * i + 1);
    for (int r = 0; r < 128; ++r)
        for (int i = 0; i < 4; ++i) ctx.gpr[r]._u32[i] = 0x01010101u * (uint32_t)(r + i);
    spu_t_spu_func_00000100(&ctx);
    while (ctx.pc != 0x130) {
        void (*fn)(spu_context*) = g_spu_trampoline_fn;
        g_spu_trampoline_fn = NULL;
        fn(&ctx);
        ++hops;
    }
    uint32_t stored = ((uint32_t)ctx.ls[0x800] << 24) | ((uint32_t)ctx.ls[0x801] << 16) |
                      ((uint32_t)ctx.ls[0x802] << 8) | ctx.ls[0x803];
    printf("r81=%u r80=%u r5=%u r8=%u stored=%u next=%d hops=%u\n", ctx.gpr[81]._u32[0],
           ctx.gpr[80]._u32[0], ctx.gpr[5]._u32[0], ctx.gpr[8]._u32[0], stored,
           g_spu_trampoline_fn != NULL, hops);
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


class SpuRegion(unittest.TestCase):
    def generate(self, source=IMAGE, members=MEMBERS):
        return fuse_region(source, PREFIX, members, 'region_t')

    def test_shape(self):
        text = self.generate()
        fused = text[text.index('static void region_t(spu_context* ctx, unsigned entry) {'):]
        fused = fused[:fused.index('\n}\n')]
        loads = [line for line in fused.split('\n') if line.startswith('    u128 g')]
        self.assertEqual(len(loads), 7)   # r4-r8, r80 and r81
        body = fused[fused.index('switch (entry)'):]
        # Registers stay in locals except where the region leaves.
        exits = [line for line in body.split('\n') if 'ctx->gpr' in line]
        self.assertEqual(len(exits), 1)
        self.assertIn('ctx->pc = 0x130; g_spu_trampoline_fn = spu_t_spu_func_00000130; return;', exits[0])
        self.assertIn('goto L_00000110;', body)
        self.assertIn('goto F00000140_loc_00000140;', body)
        # Outside functions are untouched; each member keeps its public entry.
        self.assertIn(f'void {PREFIX}00000100(spu_context* ctx) {{\n        ctx->gpr[80]', text)
        for address in MEMBERS:
            self.assertIn(f'void {PREFIX}{address:08X}(spu_context* ctx) {{\n'
                          f'    if (!haze_spu_region_ready(ctx))', text)
            self.assertIn(f'static void region_t_original_{address:08X}(spu_context* ctx) {{', text)

    def test_rejects_unfusable(self):
        call = ('ctx->gpr[0] = spu_link(0x118); { int32_t _si = (int32_t)ctx->image_id; ctx->host_depth++; '
                f'{PREFIX}00000130(ctx); spu_drain_call(ctx, 0x118); ctx->host_depth--; '
                'spu_img_restore(ctx, _si); }')
        cases = {
            'call': IMAGE.replace('ctx->gpr[80] = spu_ai(ctx->gpr[80], 1);', call),
            'channel': IMAGE.replace('ctx->gpr[4] = spu_ceqi', 'spu_wrch(ctx, 16, ctx->gpr[3]);\n'
                                                                '        ctx->gpr[4] = spu_ceqi'),
            'return': IMAGE.replace('ctx->gpr[6] = spu_ceqi(ctx->gpr[5], 3);', 'SPU_RET(ctx);'),
        }
        for name, source in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.generate(source)
        with self.assertRaises(ValueError):
            self.generate(members=(0x110, 0x999))

    def test_execution(self):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        with tempfile.TemporaryDirectory(prefix='haze-spu-region-') as name:
            temp = Path(name)
            declarations = ''.join(f'void {PREFIX}{a:08X}(spu_context* ctx);\n'
                                   for a in (0x100, 0x110, 0x120, 0x130, 0x140))
            (temp / 'spu_recomp.h').write_text('#include "spu_context.h"\n' + declarations +
                                               'typedef struct { uint32_t a; void (*f)(spu_context*); '
                                               'const char* n; } spu_func_entry;\n')
            (temp / 'image.c').write_text(self.generate())
            (temp / 'harness.c').write_text(HARNESS)
            outputs = {}
            for variant, defines, arguments in (('fused', [], []), ('original', [], ['original']),
                                                ('validated', ['/DHAZE_SPU_REGION_VALIDATE'], [])):
                exe = temp / f'{variant}.exe'
                build = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', *defines, f'/I{temp}',
                                        f'/I{sdk}', f'/I{ROOT / "port"}', str(temp / 'image.c'),
                                        str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_spu_region.c'),
                                        f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
                self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
                run = subprocess.run([str(exe), *arguments], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertNotIn('MISMATCH', run.stderr)
                outputs[variant] = run.stdout.strip()
            # Sum of 3i+1 for i < 10; the fused run reaches 0x130 in one hop
            # from the entry, the original in one per member call.
            self.assertEqual(outputs['fused'], 'r81=145 r80=10 r5=3 r8=28 stored=145 next=1 hops=1')
            self.assertEqual(outputs['original'], 'r81=145 r80=10 r5=3 r8=28 stored=145 next=1 hops=21')
            self.assertEqual(outputs['validated'], outputs['fused'])


if __name__ == '__main__':
    unittest.main()
