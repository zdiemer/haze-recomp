"""Asset-free checks of the SPU subtree fusion generator on a synthetic image.

The synthetic subtree has a tail jump, a loop, two call sites of one helper,
a jump table and a shared epilogue. The execution check compiles it with the
validation hook, which runs the original translation and the fused function
from the same state and compares registers, local store and return state.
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
from patches.spu_fuse import fuse

PREFIX = 'spu_t_spu_func_'


def call(link, target):
    return (f'ctx->gpr[0] = spu_link(0x{link:X}); {{ int32_t _si = (int32_t)ctx->image_id; '
            f'ctx->host_depth++; {PREFIX}{target:08X}(ctx); spu_drain_call(ctx, 0x{link:X}); '
            f'ctx->host_depth--; spu_img_restore(ctx, _si); }}')


def tail(target):
    return f'{{ ctx->pc = 0x{target:X}; g_spu_trampoline_fn = {PREFIX}{target:08X}; return; }}'


IMAGE = f'''#include "spu_recomp.h"
#include "spu_helpers.h"

void {PREFIX}00000100(spu_context* ctx) {{
        ctx->gpr[80] = spu_il(0);
        ctx->gpr[81] = spu_il(0);
        ctx->gpr[1] = spu_ai(ctx->gpr[1], -64);
        spu_ls_write128(ctx, ctx->gpr[1]._u32[0] + 0x10, ctx->gpr[0]);
        {tail(0x110)}
}}

void {PREFIX}00000110(spu_context* ctx) {{
loc_00000110:
        ctx->gpr[3] = spu_ori(ctx->gpr[80], 0);
        {call(0x118, 0x200)}
        ctx->gpr[81] = spu_a(ctx->gpr[81], ctx->gpr[3]);
        ctx->gpr[80] = spu_ai(ctx->gpr[80], 1);
        ctx->gpr[4] = spu_ceqi(ctx->gpr[80], 4);
        /* nop */;
        if (ctx->gpr[4]._u32[0] == 0) goto loc_00000110;
        ctx->gpr[3] = spu_ori(ctx->gpr[81], 0);
        {call(0x140, 0x200)}
        ctx->gpr[0] = spu_ls_read128(ctx, ctx->gpr[1]._u32[0] + 0x10);
        ctx->gpr[1] = spu_ai(ctx->gpr[1], 64);
        SPU_RET(ctx);
}}

void {PREFIX}00000200(spu_context* ctx) {{
        ctx->gpr[5] = spu_andi(ctx->gpr[3], 1);
        ctx->gpr[6] = spu_shli(ctx->gpr[5], 2);
        ctx->gpr[2] = spu_ls_read128(ctx, ctx->gpr[6]._u32[0] + 0x400);
        ctx->gpr[2] = spu_rotqby(ctx->gpr[2], ctx->gpr[6]);
        ctx->pc = ctx->gpr[2]._u32[0]; g_spu_trampoline_fn = spu_indirect_branch; return;
}}

void {PREFIX}00000240(spu_context* ctx) {{
        ctx->gpr[3] = spu_shli(ctx->gpr[3], 1);
        {tail(0x260)}
}}

void {PREFIX}00000250(spu_context* ctx) {{
        ctx->gpr[3] = spu_ai(ctx->gpr[3], 100);
        spu_ls_write128(ctx, 0x800, ctx->gpr[3]);
        {tail(0x260)}
}}

void {PREFIX}00000260(spu_context* ctx) {{
        ctx->gpr[7] = spu_il(7);
        SPU_RET(ctx);
}}

void {PREFIX}00000300(spu_context* ctx) {{
        ctx->stop_code = 0x1u; ctx->status = SPU_STATUS_STOPPED_BY_STOP; spu_stop(ctx); return;
}}

static const spu_func_entry spu_function_table[] = {{
    {{ 0x100u, {PREFIX}00000100, "" }},
}};
'''
TABLES = {0x200: (0x240, 0x250)}

HARNESS = r'''
#include "haze_spu_fuse.h"
#include "spu_helpers.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
SPU_THREAD_LOCAL uint32_t g_spu_pch[8];
SPU_THREAD_LOCAL unsigned g_spu_pch_n;
int g_spu_ls_watch_n = 0;
void spu_t_spu_func_00000100(spu_context*);
void spu_t_spu_func_00000200(spu_context*);
void spu_t_spu_func_00000240(spu_context*);
void spu_t_spu_func_00000250(spu_context*);
void spu_t_spu_func_00000260(spu_context*);
static int faults;

void spu_indirect_branch(spu_context* ctx) {
    switch (ctx->pc & SPU_LS_MASK) {
    case 0x240: spu_t_spu_func_00000240(ctx); return;
    case 0x250: spu_t_spu_func_00000250(ctx); return;
    default: fprintf(stderr, "unexpected branch %X\n", ctx->pc); exit(4);
    }
}
void spu_drain_call(spu_context* ctx, uint32_t return_pc) {
    for (;;) {
        if (ctx->pc == return_pc && (!g_spu_trampoline_fn || g_spu_trampoline_fn == spu_indirect_branch)) {
            g_spu_trampoline_fn = NULL;
            return;
        }
        void (*fn)(spu_context*) = g_spu_trampoline_fn;
        g_spu_trampoline_fn = NULL;
        if (fn) fn(ctx); else spu_indirect_branch(ctx);
    }
}
void spu_img_restore(spu_context* ctx, int32_t image) { (void)ctx; (void)image; }
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr;
}
void spu_halt(spu_context* ctx) { (void)ctx; ++faults; }
void spu_stop(spu_context* ctx) { (void)ctx; exit(5); }

static void put32(uint8_t* ls, uint32_t at, uint32_t value) {
    ls[at] = (uint8_t)(value >> 24); ls[at + 1] = (uint8_t)(value >> 16);
    ls[at + 2] = (uint8_t)(value >> 8); ls[at + 3] = (uint8_t)value;
}

int main(int argc, char** argv) {
    static uint8_t ls[SPU_LS_SIZE];
    static spu_context ctx;
    ctx.ls = ls;
    put32(ls, 0x400, 0x240);
    put32(ls, 0x404, argc > 1 ? 0x270 : 0x250);  /* "fault": an unlisted target */
    for (int r = 0; r < 128; ++r)
        for (int i = 0; i < 4; ++i) ctx.gpr[r]._u32[i] = 0x01010101u * (uint32_t)(r + i);
    ctx.gpr[1]._u32[0] = 0x3FF00;
    ctx.gpr[0] = spu_link(0x1234);
    ctx.host_depth = 1;
    spu_t_spu_func_00000100(&ctx);
    if (argc > 1) return faults == 1 ? 0 : 6;
    spu_drain_call(&ctx, 0x1234);
    uint32_t stored = ((uint32_t)ls[0x800] << 24) | ((uint32_t)ls[0x801] << 16) |
                      ((uint32_t)ls[0x802] << 8) | ls[0x803];
    printf("r3=%u r81=%u r7=%u r1=%X pc=%X stored=%u faults=%d\n", ctx.gpr[3]._u32[0],
           ctx.gpr[81]._u32[0], ctx.gpr[7]._u32[0], ctx.gpr[1]._u32[0], ctx.pc, stored, faults);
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


class SpuFuse(unittest.TestCase):
    def generate(self, source=IMAGE, tables=TABLES):
        return fuse(source, PREFIX, 0x100, tables, 'fused_100')

    def test_shape(self):
        text, count, calls = self.generate()
        self.assertEqual((count, calls), (6, 2))
        fused = text[text.index('static void fused_100(spu_context* ctx) {'):]
        fused = fused[:fused.index('\n}\n')]
        self.assertNotIn('ctx->gpr', fused.replace('memcpy(R, ctx->gpr', '').replace('memcpy(ctx->gpr, R', ''))
        self.assertIn('goto L_00000110;', fused)
        self.assertIn('F00000110_loc_00000110:', fused)
        self.assertIn('case 0x240: goto L_00000240; case 0x250: goto L_00000250; default: goto FAULT;', fused)
        self.assertIn('case 0: if (t != 0x118u) goto FAULT; goto C_0;', fused)
        self.assertIn('case 1: if (t != 0x140u) goto FAULT; goto C_1;', fused)
        self.assertNotIn('L_00000300', fused)
        # The root keeps its name and table entry; the original body stays for validation.
        self.assertIn(f'void {PREFIX}00000100(spu_context* ctx) {{\n#ifdef HAZE_SPU_FUSE_VALIDATE', text)
        self.assertIn('static void fused_100_original(spu_context* ctx) {', text)
        self.assertLess(text.index('static void fused_100(spu_context* ctx) {'),
                        text.index('static const spu_func_entry spu_function_table[]'))

    def test_rejects_unfusable(self):
        cases = {
            'leaves the subtree': (IMAGE.replace(tail(0x260), tail(0x300), 1), TABLES),
            'channel': (IMAGE.replace('ctx->gpr[7] = spu_il(7);', 'spu_wrch(ctx, 16, ctx->gpr[3]);'), TABLES),
            'unlisted table': (IMAGE, {}),
            'other return register': (IMAGE.replace('ctx->gpr[7] = spu_il(7);\n        SPU_RET(ctx);',
                                                    'SPU_RET_REG(ctx, 4);'), TABLES),
        }
        for name, (source, tables) in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                self.generate(source, tables)

    def test_execution(self):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        with tempfile.TemporaryDirectory(prefix='haze-spu-fuse-') as name:
            temp = Path(name)
            declarations = ''.join(f'void {PREFIX}{a:08X}(spu_context* ctx);\n'
                                   for a in (0x100, 0x110, 0x200, 0x240, 0x250, 0x260, 0x300))
            (temp / 'spu_recomp.h').write_text('#include "spu_context.h"\n' + declarations +
                                               'void spu_stop(spu_context* ctx);\n'
                                               'typedef struct { uint32_t a; void (*f)(spu_context*); '
                                               'const char* n; } spu_func_entry;\n')
            (temp / 'image.c').write_text(self.generate()[0])
            (temp / 'harness.c').write_text(HARNESS)
            outputs = {}
            for variant, defines in (('fused', []), ('validated', ['/DHAZE_SPU_FUSE_VALIDATE'])):
                exe = temp / f'{variant}.exe'
                build = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', *defines, f'/I{temp}',
                                        f'/I{sdk}', f'/I{ROOT / "port"}', str(temp / 'image.c'),
                                        str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_spu_fuse.c'),
                                        f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
                self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
                run = subprocess.run([str(exe)], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertNotIn('MISMATCH', run.stderr)
                outputs[variant] = run.stdout.strip()
                if variant == 'fused':
                    # An unlisted jump-table target faults instead of running on.
                    fault = subprocess.run([str(exe), 'fault'], capture_output=True, text=True)
                    self.assertEqual(fault.returncode, 0, fault.stderr)
                    self.assertIn('left its subtree: target=0x00270', fault.stderr)
            # 0, 1+100, 2*2, 3+100 summed, then doubled; r1 and the link come back.
            self.assertEqual(outputs['fused'], 'r3=416 r81=208 r7=7 r1=3FF00 pc=1234 stored=103 faults=0')
            self.assertEqual(outputs['validated'], outputs['fused'])


if __name__ == '__main__':
    unittest.main()
