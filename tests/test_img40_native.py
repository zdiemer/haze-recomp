"""Asset-free checks of image 40's host code on synthetic inputs.

The shared-edge search runs on a synthetic local store: a polygon list (vertex
count then vertex indices per polygon), one flag word per polygon and an output
area. A Python model of the search gives the expected pairs, r18 and exit.
The face test's exact SPU arithmetic (haze_spu_float.h) is compared with the
SDK's integer reference on random operands, and the face test itself runs on
a square face against uniform depth buffers. Both need AVX-512F.
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from patches.patch_img40_native import PREFIX, replace_function

POLYGONS = 0x1000   # r30: the first polygon record
FLAGS = 0x2000      # r19: one word per polygon
OUTPUT = 0x3000     # r15: pairs land at +0x2D0 and +0x2D4

HARNESS = r'''
#include "haze_img40_native.h"
#include <stdio.h>
#include <stdlib.h>

SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
int g_spu_ls_watch_n = 0;

int main(int argc, char** argv) {
    static spu_context ctx;
    ctx.ls = ctx.ls_store;
    FILE* f = fopen(argv[1], "rb");
    if (!f || fread(ctx.ls, 1, SPU_LS_SIZE, f) != SPU_LS_SIZE) return 3;
    fclose(f);
    for (int r = 0; r < 128; ++r)
        for (int i = 0; i < 4; ++i) ctx.gpr[r]._u32[i] = 0x01010101u * (uint32_t)(r + i);
    unsigned values[8];
    for (int k = 0; k < 8; ++k) values[k] = (unsigned)strtoul(argv[2 + k], 0, 0);
    const int regs[8] = {19, 20, 21, 22, 25, 30, 15, 18};
    for (int k = 0; k < 8; ++k) ctx.gpr[regs[k]]._u32[0] = values[k];
    ctx.gpr[18]._u32[1] = 100;
    int exit = haze_img40_edge_search(&ctx);
    printf("%d %u %u", exit, ctx.gpr[18]._u32[0], ctx.gpr[18]._u32[1]);
    for (uint32_t a = 0; a < 0x400; a += 4) {
        const uint8_t* p = ctx.ls + %OUTPUT% + 0x2D0 + a;
        printf(" %u", (unsigned)p[0] << 24 | (unsigned)p[1] << 16 | (unsigned)p[2] << 8 | p[3]);
    }
    printf("\n");
    return 0;
}
'''


# native_tier(): the SPU float tier a harness runs, 0 when this CPU lacks it.
# The AVX-512 tier by default; HAZE_TEST_FLOAT_TIER=2 selects the AVX2/FMA
# tier (the *_avx2.c builds, see port/haze_spu_float.h).
AVX512_CHECK = r'''
#include <intrin.h>
#include <stdlib.h>
__attribute__((target("xsave"))) static int native_tier(void) {
    const char* tier = getenv("HAZE_TEST_FLOAT_TIER");
    int info[4], leaf7[4];
    __cpuidex(info, 1, 0);
    if (!(info[2] & (1 << 27))) return 0;
    const unsigned long long state = _xgetbv(0);
    __cpuidex(leaf7, 7, 0);
    if (tier && *tier == '2')
        return (state & 6) == 6 && (info[2] & (1 << 12)) && (info[2] & (1 << 28)) && (leaf7[1] & (1 << 5)) ? 2 : 0;
    return (state & 0xE6) == 0xE6 && (leaf7[1] & (1 << 16)) ? 1 : 0;
}
'''

# (name, environment, extra compiler options for code built per tier)
TIERS = (('avx512', {}, []), ('avx2', {'HAZE_TEST_FLOAT_TIER': '2'}, ['/DHAZE_SPU_FLOAT_AVX2=1']))


def tier_env(extra):
    return {**os.environ, **extra}

FLOAT_HARNESS = r'''
#include "haze_spu_float.h"
#include <stdio.h>
''' + AVX512_CHECK + r'''
int g_spu_float_native;

static unsigned long long s_state = 0x9E3779B97F4A7C15ull;
static uint32_t next(void) {
    s_state ^= s_state << 13; s_state ^= s_state >> 7; s_state ^= s_state << 17;
    return (uint32_t)s_state;
}
// Mostly ordinary values, with zero, tiny, extended-range and raw bit patterns.
static uint32_t value(void) {
    const uint32_t r = next(), mantissa = next() & 0x7FFFFFu;
    uint32_t e;
    switch (r & 7) {
    case 0: e = 0; break;
    case 1: e = 1 + (r >> 8) % 4; break;
    case 2: e = 250 + (r >> 8) % 6; break;
    case 3: return next();
    default: e = 100 + (r >> 8) % 56; break;
    }
    return (r & 0x80000000u) | e << 23 | mantissa;
}
static unsigned long s_bad;
static void check(const char* what, uint32_t got, uint32_t want, uint32_t a, uint32_t b, uint32_t c) {
    if (got != want && s_bad++ < 8)
        printf("%s(%08X, %08X, %08X) = %08X, want %08X\n", what, a, b, c, got, want);
}
static __m128i quad(const uint32_t* v) { return _mm_loadu_si128((const __m128i*)v); }

HAZE_SPU_FLOAT_TARGET int main(void) {
    if (!native_tier()) return 77;
    const uint32_t S = 0x80000000u;
    for (int i = 0; i < 1000000; ++i) {
        uint32_t a[4], b[4], c[4], r[4];
        for (int k = 0; k < 4; ++k) { a[k] = value(); b[k] = value(); c[k] = value(); }
        check("fa", haze_spu_fa(a[0], b[0]), spu_float_add(a[0], b[0]), a[0], b[0], 0);
        check("fs", haze_spu_fs(a[0], b[0]), spu_float_add(a[0], b[0] ^ S), a[0], b[0], 0);
        check("fm", haze_spu_fm(a[0], b[0]), spu_float_mul(a[0], b[0]), a[0], b[0], 0);
        check("fma", haze_spu_fma(a[0], b[0], c[0]), spu_float_madd(a[0], b[0], c[0]), a[0], b[0], c[0]);
        check("fms", haze_spu_fms(a[0], b[0], c[0]), spu_float_madd(a[0], b[0], c[0] ^ S), a[0], b[0], c[0]);
        check("fnms", haze_spu_fnms(a[0], b[0], c[0]), spu_float_madd(a[0] ^ S, b[0], c[0]), a[0], b[0], c[0]);
        check("csflt", haze_spu_csflt(a[1]), spu_float_pack(a[1] & S ? 0u - a[1] : a[1], 0, a[1] & S), a[1], 0, 0);
        {
            const uint32_t y = spu_fi_lane(b[1], haze_spu_frest(b[1])), q = spu_float_mul(a[1], y);
            check("divide", haze_spu_divide(a[1], b[1]),
                  spu_float_madd(spu_float_madd(q ^ S, b[1], a[1]), y, q), a[1], b[1], 0);
        }
        _mm_storeu_si128((__m128i*)r, haze_spu_vfa(quad(a), quad(b)));
        for (int k = 0; k < 4; ++k) check("vfa", r[k], spu_float_add(a[k], b[k]), a[k], b[k], 0);
        _mm_storeu_si128((__m128i*)r, haze_spu_vfs(quad(a), quad(b)));
        for (int k = 0; k < 4; ++k) check("vfs", r[k], spu_float_add(a[k], b[k] ^ S), a[k], b[k], 0);
        _mm_storeu_si128((__m128i*)r, haze_spu_vfm(quad(a), quad(b)));
        for (int k = 0; k < 4; ++k) check("vfm", r[k], spu_float_mul(a[k], b[k]), a[k], b[k], 0);
        _mm_storeu_si128((__m128i*)r, haze_spu_vfma(quad(a), quad(b), quad(c)));
        for (int k = 0; k < 4; ++k) check("vfma", r[k], spu_float_madd(a[k], b[k], c[k]), a[k], b[k], c[k]);
    }
    printf("%lu mismatches\n", s_bad);
    return s_bad != 0;
}
'''

# 0x49F0 on a synthetic local store: an identity view matrix, one square face
# at depth 0.5 and a 64x64 depth buffer filled with one value.
FACE_HARNESS = r'''
#include "haze_img40_native.h"
#include <stdio.h>
#include <stdlib.h>
''' + AVX512_CHECK + r'''
SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
int g_spu_ls_watch_n = 0;
volatile int g_yz_lockstep_on = 0;
int g_spu_float_native;
void spu_indirect_branch(spu_context* ctx) { (void)ctx; }

static void put(spu_context* ctx, uint32_t address, uint32_t value) {
    uint8_t* p = ctx->ls + address;
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16); p[2] = (uint8_t)(value >> 8); p[3] = (uint8_t)value;
}
static void putf(spu_context* ctx, uint32_t address, float value) {
    uint32_t bits; memcpy(&bits, &value, 4); put(ctx, address, bits);
}

int main(int argc, char** argv) {
    if (!native_tier()) return 77;
    static spu_context ctx;
    ctx.ls = ctx.ls_store;
    ctx.host_depth = 1;
    g_spu_smc_watch = 0;
    g_spu_ls_probe = 0;
    g_spu_float_native = atoi(argv[3]) ? native_tier() : 0;
    const uint32_t depth = (uint32_t)strtoul(argv[1], 0, 0);
    const float x = (float)atof(argv[2]), slope = (float)atof(argv[4]);
    for (int i = 0; i < 4; ++i) putf(&ctx, 0x1000 + 0x14 * i, 1.0f);           // identity rows
    const float corner[4][2] = {{-0.5f, -0.5f}, {0.5f, -0.5f}, {0.5f, 0.5f}, {-0.5f, 0.5f}};
    for (int i = 0; i < 4; ++i) {
        putf(&ctx, 0x2000 + 16 * i, x + corner[i][0]);
        putf(&ctx, 0x2004 + 16 * i, corner[i][1]);
        putf(&ctx, 0x2008 + 16 * i, 0.5f + slope * corner[i][1]);
        put(&ctx, 0x3000 + 4 * i, (uint32_t)i);
    }
    for (uint32_t i = 0; i < 64 * 64; ++i) put(&ctx, 0x10000 + 4 * i, depth);
    if (argc > 5) {
        // The occluder: rows 96 to 127 of the 256-wide buffer at 0x8000.
        for (uint32_t i = 0; i < 256 * 40; ++i) put(&ctx, 0x8000 + 4 * i, depth);
        const uint32_t occluder[] = {0x1000, 0x2000, 0x3000, 4, 96, 32};
        for (int i = 0; i < 6; ++i) ctx.gpr[3 + i]._u32[0] = occluder[i];
        ctx.gpr[0]._u32[0] = 0x67E0;
        ctx.gpr[1]._u32[0] = 0x30000;
        const int ran = haze_img40_occluder(&ctx);
        unsigned written = 0, first = 256, last = 0, rows = 0;
        float low = 1e30f, high = -1e30f;
        for (uint32_t r = 0; r < 40; ++r) {
            unsigned in_row = 0;
            for (uint32_t c = 0; c < 256; ++c) {
                const uint8_t* q = ctx.ls + 0x8000 + 1024 * r + 4 * c;
                const uint32_t bits = (uint32_t)q[0] << 24 | (uint32_t)q[1] << 16 | (uint32_t)q[2] << 8 | q[3];
                if (bits == depth) continue;
                float value; memcpy(&value, &bits, 4);
                ++written; ++in_row;
                if (c < first) first = c;
                if (c > last) last = c;
                if (value < low) low = value;
                if (value > high) high = value;
            }
            rows += in_row != 0;
        }
        printf("%d %u %u %u %u %u %u %.4f %.4f\n", ran, ctx.gpr[3]._u32[0], ctx.pc, written, rows, first, last,
               written ? low : 0.0f, written ? high : 0.0f);
        return 0;
    }
    const uint32_t args[] = {0x1000, 0x2000, 0x3000, 4, 0x10000, 64, 0, 64};
    for (int i = 0; i < 8; ++i) ctx.gpr[5 + i]._u32[0] = args[i];
    ctx.gpr[0]._u32[0] = 0x4CF0;
    ctx.gpr[1]._u32[0] = 0x30000;
    const int ran = haze_img40_face_test(&ctx);
    const uint8_t* link = ctx.ls + 0x30010;
    printf("%d %u %u %u %u %u %d\n", ran, ctx.gpr[3]._u32[0], ctx.gpr[3]._u32[1], ctx.gpr[3]._u32[2],
           ctx.gpr[3]._u32[3], ctx.pc, link[2] == 0x4C && link[3] == 0xF0);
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


def build(polygons, flags):
    ls = bytearray(0x40000)
    at = POLYGONS
    starts = []
    for vertices in polygons:
        starts.append(at)
        struct.pack_into('>I', ls, at, len(vertices))
        for k, v in enumerate(vertices):
            struct.pack_into('>I', ls, at + 4 + 4 * k, v)
        at += 4 + 4 * len(vertices)
    for k, flag in enumerate(flags):
        struct.pack_into('>I', ls, FLAGS + 4 * k, flag)
    return bytes(ls), starts


def model(ls, polygons, start, count, flags, found_before):
    """The search, read from the translation: (exit, recorded pairs)."""
    word = lambda a: struct.unpack_from('>I', ls, a)[0]
    pairs, total = [], found_before
    sizes = [len(p) for p in polygons]
    for i in range(start, count):
        if flags[i] != 0 or sizes[i] <= 0:
            continue
        n = sizes[i]
        vertices = polygons[i]
        previous = vertices[-1]
        for j in range(1, n + 1):
            current = vertices[j - 1]
            k, record = 0, POLYGONS
            while True:
                if k == i or flags[k] == 0:
                    # 0x66B4 skips a record of the current polygon's size.
                    record += 4 + 4 * n
                else:
                    m = word(record)
                    last = word(record + 4 * n)   # 0x6548 reads at the current size
                    hit = False
                    if m > 0 and m < 0x80000000:
                        if last == previous and word(record + 4) == current:
                            hit = True
                        elif current == last and word(record + 4) == previous:
                            hit = True
                        else:
                            before = word(record + 4)
                            for t in range(1, m):
                                here = word(record + 4 + 4 * t)
                                if (here == current and before == previous) or (before == current and here == previous):
                                    hit = True
                                    break
                                before = here
                    if hit:
                        if total + 1 > 50:
                            return 2, pairs
                        total += 1
                        pairs.append((previous, current))
                        break
                    record += 4 + 4 * n
                k += 1
                if k == count:
                    break
            previous = current
    return 1, pairs


# The kernel and its AVX2/FMA build (entry points hand over to it).
KERNELS = [ROOT / 'port' / 'haze_img40_native.c', ROOT / 'port' / 'haze_img40_native_avx2.c']


class Img40Native(unittest.TestCase):
    def run_native(self, temp, exe, ls, values):
        image = temp / 'ls.bin'
        image.write_bytes(ls)
        run = subprocess.run([str(exe), str(image), *map(str, values)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        fields = list(map(int, run.stdout.split()))
        return fields[0], fields[1], fields[2], fields[3:]

    def test_edge_search(self):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        # Triangles sharing edges in both orientations, one flagged polygon and
        # one with no shared edge; all the same size, as the search assumes.
        polygons = [(1, 2, 3), (3, 2, 4), (5, 6, 7), (4, 2, 1), (9, 8, 7), (7, 6, 5)]
        flags = [1, 1, 0, 0, 1, 0]
        with tempfile.TemporaryDirectory(prefix='haze-img40-') as name:
            temp = Path(name)
            (temp / 'harness.c').write_text(HARNESS.replace('%OUTPUT%', str(OUTPUT)))
            exe = temp / 'harness.exe'
            built = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', f'/I{sdk}', f'/I{ROOT / "port"}',
                                    str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_img40_native.c'),
                                    f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            ls, starts = build(polygons, flags)
            for start in (0, 2, 3):
                for found_before in (0, 49):
                    with self.subTest(start=start, found_before=found_before):
                        values = (FLAGS, len(polygons), start, starts[start], FLAGS + 4 * start, POLYGONS,
                                  OUTPUT, found_before)
                        exit, r18, lane1, words = self.run_native(temp, exe, ls, values)
                        expected_exit, pairs = model(ls, polygons, start, len(polygons), flags, found_before)
                        self.assertEqual(exit, expected_exit)
                        if exit == 1:
                            self.assertEqual(r18, found_before + len(pairs))
                            self.assertEqual(lane1, 100 + len(pairs))
                        else:
                            self.assertEqual(r18, 0xFFFFFFFF)   # the clgti mask
                        recorded = [(words[2 * k], words[2 * k + 1]) for k in range(len(pairs))]
                        self.assertEqual(recorded, pairs)
                        self.assertEqual(words[2 * len(pairs)], 0)
            # Some edge is actually shared in this layout.
            self.assertTrue(model(ls, polygons, 0, len(polygons), flags, 0)[1])

    def test_function_replacement(self):
        neighbour = f'void {PREFIX}000049E8(spu_context* ctx) {{\n        SPU_RET(ctx);\n}}\n'
        body = '        ctx->gpr[3] = spu_il(0);\n        SPU_RET(ctx);\n'
        source = neighbour + f'\nvoid {PREFIX}000049F0(spu_context* ctx) {{\n{body}}}\n'
        patched = replace_function(source, 0x49F0, 'native_face', 'STACK')
        self.assertIn('static void img40_translated_000049F0(spu_context* ctx) {\n' + body + '}\n', patched)
        self.assertIn('haze_spu_function_validate(ctx, img40_translated_000049F0, native_face, 0x49F0u, STACK);',
                      patched)
        self.assertIn('    if (!native_face(ctx)) img40_translated_000049F0(ctx);', patched)
        self.assertTrue(patched.startswith(neighbour))
        with self.assertRaises(ValueError):
            replace_function(source, 0x4A00, 'native_face', 'STACK')

    def build_native(self, temp, harness, sources=(), options=()):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        (temp / 'harness.c').write_text(harness)
        exe = temp / 'harness.exe'
        built = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', '-msse4.1', '/DSPU_FLOAT_NATIVE_RUNTIME=1',
                                *options, f'/I{sdk}', f'/I{ROOT / "port"}', str(temp / 'harness.c'),
                                *map(str, sources), f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        return exe

    def test_occluder(self):
        for tier, env, _ in TIERS:
            with self.subTest(tier=tier):
                self.check_occluder(env)

    def check_occluder(self, env):
        with tempfile.TemporaryDirectory(prefix='haze-img40-') as name:
            exe = self.build_native(Path(name), FACE_HARNESS, KERNELS)

            def occluder(depth, x=0.0, native=1):
                run = subprocess.run([str(exe), hex(depth), repr(x), str(native), '0', 'occluder'],
                                     capture_output=True, text=True, env=tier_env(env))
                if run.returncode == 77:
                    self.skipTest('the CPU lacks this float tier')
                self.assertEqual(run.returncode, 0, run.stderr)
                fields = run.stdout.split()
                return tuple(map(int, fields[:7])) + tuple(map(float, fields[7:]))

            # The square spans columns and rows 64 to 192; rows 96-127 fall
            # inside the buffer. Truncating arithmetic makes 1/w just under 1,
            # so the right edge lands at 191.94 and its last column is 191.
            # Depth w/z = 2 everywhere, above an empty buffer and below a full
            # one.
            ran, r3, pc, written, rows, first, last, low, high = occluder(0)
            self.assertEqual((ran, r3, pc), (1, 672, 0x67E0))
            self.assertEqual((rows, first, last, written), (32, 64, 191, 32 * 128))
            self.assertAlmostEqual(low, 2.0, places=3)
            self.assertAlmostEqual(high, 2.0, places=3)
            self.assertEqual(occluder(0x7F7FFFFF)[3], 0)
            self.assertEqual(occluder(0, x=5.0)[3], 0)          # clipped away
            self.assertEqual(occluder(0, native=0)[0], 0)

    def test_float_helpers(self):
        # The inlined kernels of each tier against the SDK's integer reference.
        for tier, env, options in TIERS:
            with self.subTest(tier=tier), tempfile.TemporaryDirectory(prefix='haze-img40-') as name:
                exe = self.build_native(Path(name), FLOAT_HARNESS, options=options)
                run = subprocess.run([str(exe)], capture_output=True, text=True, env=tier_env(env))
                if run.returncode == 77:
                    self.skipTest('the CPU lacks this float tier')
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_face_test(self):
        for tier, env, _ in TIERS:
            with self.subTest(tier=tier):
                self.check_face_test(env)

    def check_face_test(self, env):
        with tempfile.TemporaryDirectory(prefix='haze-img40-') as name:
            temp = Path(name)
            exe = self.build_native(temp, FACE_HARNESS, KERNELS)

            def face(depth, x=0.0, native=1, slope=0.0):
                run = subprocess.run([str(exe), hex(depth), repr(x), str(native), repr(slope)],
                                     capture_output=True, text=True, env=tier_env(env))
                if run.returncode == 77:
                    self.skipTest('the CPU lacks this float tier')
                self.assertEqual(run.returncode, 0, run.stderr)
                return tuple(map(int, run.stdout.split()))

            # (ran, r3 lanes..., pc, link saved above r1)
            self.assertEqual(face(0), (1, 2, 2, 2, 2, 0x4CF0, 1))           # nearer than an empty buffer
            self.assertEqual(face(0x7F7FFFFF), (1, 0, 0, 0, 0, 0x4CF0, 1))  # behind every pixel
            self.assertEqual(face(0, x=5.0), (1, 0, 0, 0, 0, 0x4CF0, 1))    # clipped away (x > w)
            self.assertEqual(face(0, native=0)[0], 0)                       # declines without the kernels
            # Depth 1/z from 1.67 to 2.5 down the face: the interpolation must
            # stay below 2.6 and reach above 2.4.
            self.assertEqual(face(0x40266666, slope=0.2)[1], 0)              # 2.6
            self.assertEqual(face(0x4019999A, slope=0.2)[1], 2)              # 2.4


if __name__ == '__main__':
    unittest.main()
