"""Compare image 42's host functions with their translations.

Needs the private BLUS30094 lift: the harness compiles the translated
functions from generated/spu next to port/haze_img42_native.c and runs both on
the same random local store and registers, then compares what the callers
read (a context-sensitive liveness pass over the image; see
haze_img42_native.h): r1, r80 up, r3 (only its preferred word for the
segment-box test), the return state and the local store outside the
translation's frame below r1. Inputs mix plausible geometry with arbitrary bit
patterns so the extended-range and zero-exponent paths of the SPU arithmetic
run too. Needs clang-cl and AVX-512F.
"""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from patches.patch_img42_native import PREFIX
from test_img40_native import AVX512_CHECK, TIERS, clang_cl, tier_env

SOURCE = ROOT / 'generated/spu/spu_0041_at_00F2E380/spu_recomp.c'

# Translated functions the harness runs, renamed so they do not clash.
TRANSLATED = (0x4E08, 0x4FD8, 0x4FDC, 0x4FE8, 0x4CE8, 0x74A8, 0x75D0, 0x6F08,
              0x38D8, 0x3A40, 0x3A90, 0x3C18, 0x3D90, 0x3F28)

# Harness modes: the host function, its translation and its frame size.
MODES = ('segment-box', 'to-local', 'record-hit')

HARNESS = r'''
#include "haze_img42_native.h"
#include "spu_recomp.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
''' + AVX512_CHECK + r'''
// Only the record cache's miss path uses these; the harness never runs it.
u128 spu_rdch(spu_context* ctx, uint32_t channel) { (void)ctx; (void)channel; abort(); }
void spu_wrch(spu_context* ctx, uint32_t channel, u128 value) { (void)ctx; (void)channel; (void)value; abort(); }
void spu_halt(spu_context* ctx) { (void)ctx; abort(); }
SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
int g_spu_ls_watch_n = 0;
volatile int g_yz_lockstep_on = 0;
void spu_indirect_branch(spu_context* ctx) { (void)ctx; }
void spu_ls_watch_slow(uint32_t lsa, int is_write, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)lsa; (void)is_write; (void)p; (void)pc; (void)lr;
}
// The translated callers' drain loop: run tail jumps until the callee returns.
void spu_drain_call(spu_context* ctx, uint32_t return_pc) {
    while (ctx->pc != return_pc) g_spu_trampoline_fn(ctx);
}
void spu_img_restore(spu_context* ctx, int32_t saved_img) { (void)ctx; (void)saved_img; }

%TRANSLATED%

static unsigned long long s_state = 0x9E3779B97F4A7C15ull;
static uint32_t next(void) {
    s_state ^= s_state << 13; s_state ^= s_state >> 7; s_state ^= s_state << 17;
    return (uint32_t)s_state;
}
static uint32_t bits(float f) { uint32_t b; memcpy(&b, &f, 4); return b; }
static float uniform(float lo, float hi) { return lo + (hi - lo) * (float)(next() >> 8) / 16777216.0f; }
// Mostly plausible coordinates, sometimes arbitrary bits or exact edge values.
static uint32_t value(float lo, float hi) {
    const uint32_t pick = next() % 16;
    if (pick == 0) return next();
    if (pick == 1) return next() & 0x807FFFFFu;                  // zero exponent
    if (pick == 2) return (next() & 0x807FFFFFu) | 0x7F800000u;  // extended range
    if (pick == 3) return 0;
    return bits(uniform(lo, hi));
}
static void put(spu_context* ctx, uint32_t address, uint32_t v) {
    uint8_t* p = ctx->ls + address;
    p[0] = (uint8_t)(v >> 24); p[1] = (uint8_t)(v >> 16); p[2] = (uint8_t)(v >> 8); p[3] = (uint8_t)v;
}

static spu_context input, translated, native;

// Runs a translated function to its return as the caller's drain loop would.
static void run_translated(spu_context* ctx, void (*entry)(spu_context*)) {
    const uint32_t link = ctx->gpr[0]._u32[0];
    g_spu_trampoline_fn = 0;
    entry(ctx);
    spu_drain_call(ctx, link);
}

int main(int argc, char** argv) {
    g_spu_float_native = native_tier();
    if (!g_spu_float_native) return 77;
    const int cases = atoi(argv[1]), mode = atoi(argv[2]);
    unsigned overlaps = 0;
    for (int n = 0; n < cases; ++n) {
        memset(&input, 0, sizeof input);
        input.ls = input.ls_store;
        input.host_depth = 1;
        for (uint32_t a = 0; a < 0x1000; a += 4) put(&input, 0x1000 + a, next());
        for (int r = 0; r < 128; ++r)
            for (int i = 0; i < 4; ++i) input.gpr[r]._u32[i] = next();
        // A segment and a box around one centre, at varying alignments.
        const uint32_t segment = 0x1000 + (next() % 64) * 4, box = 0x1200 + (next() % 64) * 4;
        const float cx = uniform(-50, 50), cy = uniform(-50, 50), cz = uniform(-50, 50);
        for (int i = 0; i < 3; ++i) {
            const float c = i == 0 ? cx : i == 1 ? cy : cz, half = uniform(0, 20);
            put(&input, box + 4 * i, next() % 8 ? bits(c - half) : value(-100, 100));
            put(&input, box + 12 + 4 * i, next() % 8 ? bits(c + half) : value(-100, 100));
            put(&input, segment + 4 * i, next() % 8 ? bits(c + uniform(-40, 40)) : value(-100, 100));
            put(&input, segment + 12 + 4 * i, value(-1, 1));
        }
        put(&input, segment + 24, value(0, 80));
        input.gpr[0]._u32[0] = 0x65D8;
        input.gpr[1]._u32[0] = 0x30000;
        uint32_t stack;
        int bad;
        if (mode == 0) {
            input.gpr[3]._u32[0] = segment;
            input.gpr[4]._u32[0] = box;
            translated = input; translated.ls = translated.ls_store;
            native = input; native.ls = native.ls_store;
            run_translated(&translated, img42_translated_00004E08);
            if (!haze_img42_segment_box(&native)) { printf("declined\n"); return 2; }
            overlaps += translated.gpr[3]._u32[0] == 1;
            bad = native.gpr[3]._u32[0] != translated.gpr[3]._u32[0];
            stack = HAZE_IMG42_SEGMENT_BOX_STACK;
        } else if (mode == 2) {
            // A record cache: 512 slots of 13 words, the tags, the hit
            // counter. Most lookups hit; a miss must decline unchanged.
            const uint32_t cache = 0x8000, out = 0x1800 + (next() % 16) * 4;
            for (uint32_t a = 0; a < 0x7010; a += 4) put(&input, cache + a, next());
            const uint32_t key = next() % 2 ? next() : next() % 0x10000;
            const uint32_t slot = (uint32_t)((uint64_t)key * 0x4EC4EC4Fu >> 32) >> 4 & 511;
            const int hit = next() % 8 != 0;
            put(&input, cache + HAZE_IMG42_RECORD_TAGS + 4 * slot, hit ? key : key ^ (1u + next() % 0xFFFF));
            input.gpr[3]._u32[0] = cache;
            input.gpr[4]._u32[0] = out;
            input.gpr[5]._u32[0] = key;
            translated = input; translated.ls = translated.ls_store;
            native = input; native.ls = native.ls_store;
            if (!hit) {
                if (haze_img42_record_hit(&native) || memcmp(native.ls, input.ls, SPU_LS_SIZE) ||
                    memcmp(native.gpr, input.gpr, sizeof input.gpr)) {
                    printf("miss changed state, case %d\n", n);
                    return 1;
                }
                continue;
            }
            overlaps += 1;
            run_translated(&translated, img42_translated_000038D8);
            if (!haze_img42_record_hit(&native)) { printf("declined a hit\n"); return 2; }
            bad = memcmp(&native.gpr[3], &translated.gpr[3], sizeof(u128)) != 0;
            stack = HAZE_IMG42_RECORD_HIT_STACK;
        } else {
            // An object matrix (rows, then the position) and a result buffer,
            // sometimes the segment itself.
            const uint32_t object = 0x1400 + (next() % 16) * 16;
            const uint32_t out = next() % 4 ? 0x1800 + (next() % 16) * 4 : segment;
            for (uint32_t i = 0; i < 16; ++i) put(&input, object + 4 * i, i % 4 == 3 ? next() : value(-2, 2));
            for (uint32_t i = 0; i < 3; ++i) put(&input, object + 0x30 + 4 * i, value(-100, 100));
            input.gpr[3]._u32[0] = out;
            input.gpr[4]._u32[0] = segment;
            input.gpr[5]._u32[0] = object;
            translated = input; translated.ls = translated.ls_store;
            native = input; native.ls = native.ls_store;
            run_translated(&translated, img42_translated_00004CE8);
            if (!haze_img42_to_local(&native)) { printf("declined\n"); return 2; }
            bad = memcmp(&native.gpr[3], &translated.gpr[3], sizeof(u128)) != 0;
            stack = HAZE_IMG42_TO_LOCAL_STACK;
        }
        bad |= native.pc != translated.pc;
        for (int r = 0; r < 128 && !bad; ++r)
            if ((r <= 1 || r >= 80) && memcmp(&native.gpr[r], &translated.gpr[r], sizeof(u128))) bad = 1;
        if (!bad && memcmp(native.ls + 0x30000, translated.ls + 0x30000, SPU_LS_SIZE - 0x30000)) bad = 1;
        if (!bad && memcmp(native.ls, translated.ls, 0x30000 - stack)) bad = 1;
        if (bad) {
            printf("mismatch mode %d case %d: native %08X translated %08X\n", mode, n,
                   native.gpr[3]._u32[0], translated.gpr[3]._u32[0]);
            return 1;
        }
    }
    printf("ok %u overlaps of %d\n", overlaps, cases);
    return 0;
}
'''


def translated_functions(source):
    out = []
    for address in TRANSLATED:
        name = f'{PREFIX}{address:08X}'
        match = re.search(r'^void ' + name + r'\(spu_context\* ctx\) \{\n.*?^\}\n', source, re.S | re.M)
        if not match:
            raise ValueError(f'translated {address:X} not found')
        out.append(match.group(0))
    text = '\n'.join(out)
    for address in TRANSLATED:
        text = text.replace(f'{PREFIX}{address:08X}', f'img42_translated_{address:08X}')
    declarations = ''.join(f'static void img42_translated_{a:08X}(spu_context* ctx);\n' for a in TRANSLATED)
    return declarations + re.sub(r'^void img42_translated_', 'static void img42_translated_', text, flags=re.M)


class Image42Native(unittest.TestCase):
    def test_patch_keeps_translations_and_triplet_copy(self):
        if not SOURCE.exists():
            self.skipTest('Requires private BLUS30094 lift')
        from patches.patch_img42_native import FUNCTIONS, patch
        source = SOURCE.read_text()
        result = patch(source)
        self.assertEqual(result.count('#include "haze_spu_triplet_copy.h"'), 1)
        self.assertEqual(result.count('#include "haze_img42_native.h"'), 1)
        for address, (native, _, _) in FUNCTIONS.items():
            name = f'{PREFIX}{address:08X}'
            body = re.search(r'^void ' + name + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n', source, re.S | re.M).group(1)
            self.assertIn(f'static void img42_translated_{address:08X}(spu_context* ctx) {{\n{body}}}', result)
            self.assertIn(f'if (!{native}(ctx)) img42_translated_{address:08X}(ctx);', result)
        with self.assertRaises(ValueError):
            patch(result)

    def test_functions_match_translation(self):
        if not SOURCE.exists():
            self.skipTest('Requires private BLUS30094 lift')
        compiler = clang_cl()
        sdk = ROOT / 'external/ps3recomp/runtime/spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        source = SOURCE.read_text()
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            (temp / 'harness.c').write_text(HARNESS.replace('%TRANSLATED%', translated_functions(source)))
            exe = temp / 'harness.exe'
            built = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', '-msse4.1',
                                    '/DSPU_FLOAT_NATIVE_RUNTIME=1', f'/I{sdk}', f'/I{ROOT / "port"}', f'/I{SOURCE.parent}',
                                    str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_img42_native.c'),
                                    str(ROOT / 'port' / 'haze_img42_native_avx2.c'),
                                    str(sdk / 'spu_float_native.c'), f'/Fe{exe}', f'/Fo{temp}\\'],
                                   capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            for (mode, label), (tier, env, _) in ((m, t) for m in enumerate(MODES) for t in TIERS):
                with self.subTest(label, tier=tier):
                    run = subprocess.run([str(exe), '200000', str(mode)], capture_output=True, text=True,
                                         env=tier_env(env))
                    if run.returncode == 77:
                        self.skipTest('the CPU lacks this float tier')
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    if label == 'segment-box':
                        overlaps = int(run.stdout.split()[1])
                        self.assertGreater(overlaps, 1000, run.stdout)
                        self.assertLess(overlaps, 190000, run.stdout)


if __name__ == '__main__':
    unittest.main()
