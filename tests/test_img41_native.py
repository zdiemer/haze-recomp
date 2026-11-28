"""Asset-free checks of the native image-41 key search on a synthetic track.

The game's validation build compares every call with the translation; this
covers each result path on a hand-built local store: the u16 and float key
formats, clamps at both ends, exact hits, brackets, the inactive-hook fallback
and the prologue/stack writes the translation leaves behind.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r'''
#include "haze_img41_native.h"
#include "spu_helpers.h"
#include <stdio.h>
#include <string.h>

SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
int g_spu_ls_watch_n = 0;
void spu_indirect_branch(spu_context* ctx) { (void)ctx; }
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr;
}

static uint8_t ls[SPU_LS_SIZE];
static void put32(uint32_t at, uint32_t v) {
    ls[at] = (uint8_t)(v >> 24); ls[at + 1] = (uint8_t)(v >> 16); ls[at + 2] = (uint8_t)(v >> 8); ls[at + 3] = (uint8_t)v;
}
static void put16(uint32_t at, uint32_t v) { ls[at] = (uint8_t)(v >> 8); ls[at + 1] = (uint8_t)v; }
static uint32_t get32(uint32_t at) {
    return (uint32_t)ls[at] << 24 | (uint32_t)ls[at + 1] << 16 | (uint32_t)ls[at + 2] << 8 | ls[at + 3];
}
static uint32_t bits(float f) { uint32_t b; memcpy(&b, &f, 4); return b; }

/* Track at 0x1000: count, header (format << 11 | stride), keys from +4.
 * Format 2: u16 key times in 1/1024; format 0: float key times. */
static void track(uint32_t at, uint32_t format, const float* times, uint32_t count) {
    const uint32_t stride = format == 2 ? 2 : 4;
    put16(at, count); put16(at + 2, format << 11 | stride);
    for (uint32_t i = 0; i < count; ++i) {
        if (format == 2) put16(at + 4 + stride * i, (uint32_t)(times[i] * 1024.0f));
        else put32(at + 4 + stride * i, bits(times[i]));
    }
}

static int search(spu_context* ctx, uint32_t at, float t, uint32_t hint, uint32_t* low, uint32_t* high) {
    ctx->gpr[0]._u32[0] = 0x2222; ctx->gpr[1]._u32[0] = 0x3F000; ctx->gpr[1]._u32[1] = 0x1000;
    ctx->gpr[3]._u32[0] = at; ctx->gpr[4]._u32[0] = bits(t);
    ctx->gpr[5]._u32[0] = 0x3F020; ctx->gpr[6]._u32[0] = 0x3F030;
    for (int r = 80; r <= 90; ++r) ctx->gpr[r]._u32[0] = 0x80000000u + (uint32_t)r;
    put32(0x3F020, hint); put32(0x3F030, 0xDEAD);
    if (!haze_img41_key_search(ctx)) return -1;
    for (int r = 80; r <= 90; ++r) if (ctx->gpr[r]._u32[0] != 0x80000000u + (uint32_t)r) return -2;
    if (ctx->gpr[1]._u32[0] != 0x3F000 || ctx->pc != 0x2222 || get32(0x3F010) != 0x2222) return -3;
    if (get32(0x3F000 - 0xD0) != 0x3F000 || get32(0x3F000 - 0xA0) != 0x80000059u) return -4;
    *low = get32(0x3F020); *high = get32(0x3F030);
    return (int)ctx->gpr[3]._u32[0];
}

int main(void) {
    static spu_context ctx;
    ctx.ls = ls; ctx.image_id = 41; ctx.host_depth = 1;
    g_spu_ls_probe = 0; g_spu_smc_watch = 0;
    static const uint32_t table[7] = { 0x7528, 0x7528, 0x74D0, 0x7528, 0x74D0, 0x7528, 0x74D0 };
    for (int i = 0; i < 7; ++i) put32(0x74B4 + 4 * i, table[i]);
    static const float times[8] = { 0.0f, 0.25f, 0.5f, 1.0f, 1.5f, 2.0f, 3.0f, 4.0f };
    static const float probes[] = { 0.0f, 0.1f, 0.25f, 0.6f, 1.25f, 1.75f, 2.5f, 3.5f, 4.0f, 9.0f };
    for (uint32_t format = 0; format <= 2; format += 2) {
        track(0x1000, format, times, 8);
        for (unsigned p = 0; p < sizeof probes / sizeof probes[0]; ++p) {
            uint32_t low, high;
            int found = search(&ctx, 0x1000, probes[p], 0, &low, &high);
            printf("%u %g %d %u %u\n", format, probes[p], found, low, high);
        }
        uint32_t low, high;
        int found = search(&ctx, 0x1000, 3.5f, 4, &low, &high);
        printf("%u hint4 %d %u %u\n", format, found, low, high);
    }
    g_spu_ls_watch_n = 1;
    uint32_t low, high;
    printf("hooked %d\n", search(&ctx, 0x1000, 1.0f, 0, &low, &high));
    g_spu_ls_watch_n = 0;
    put32(0x74B4, 0x74D0);
    printf("table %d\n", search(&ctx, 0x1000, 1.0f, 0, &low, &high));
    return 0;
}
'''

# format, time -> found, low, high: at or below the hint key the search
# clamps to 0; at or past the last key to the last index; within 1e-5 of a key
# it returns that key twice; otherwise the bracketing pair.
EXPECTED_PER_FORMAT = [
    ('0', 1, 0, 0), ('0.1', 1, 0, 1), ('0.25', 1, 1, 1), ('0.6', 1, 2, 3), ('1.25', 1, 3, 4),
    ('1.75', 1, 4, 5), ('2.5', 1, 5, 6), ('3.5', 1, 6, 7), ('4', 1, 7, 7), ('9', 1, 7, 7),
]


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


class Img41Native(unittest.TestCase):
    def test_key_search(self):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        with tempfile.TemporaryDirectory(prefix='haze-img41-') as name:
            temp = Path(name)
            (temp / 'harness.c').write_text(HARNESS)
            exe = temp / 'harness.exe'
            build = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', f'/I{sdk}', f'/I{ROOT / "port"}',
                                    str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_img41_native.c'),
                                    f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
        expected = []
        for fmt in ('0', '2'):
            expected += [f'{fmt} {t} {f} {lo} {hi}' for t, f, lo, hi in EXPECTED_PER_FORMAT]
            expected.append(f'{fmt} hint4 1 6 7')
        expected += ['hooked -1', 'table -1']
        self.assertEqual(run.stdout.split('\n')[:-1], expected)


if __name__ == '__main__':
    unittest.main()
