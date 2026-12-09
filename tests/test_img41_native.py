"""Asset-free checks of the native image-41 key search and track sampler.

The game's validation build compares every call with the translation; this
covers each result path on a hand-built local store: the u16 and float key
formats, clamps at both ends, exact hits, brackets, the inactive-hook fallback
and the prologue/stack writes the translation leaves behind. The sampler is
checked against a host-float model of each value format, the blend, the
quaternion sign flip and the key cache.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_img40_native import AVX512_CHECK, TIERS, tier_env

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r'''
#include "haze_img41_native.h"
#include "spu_helpers.h"
#include <stdio.h>
#include <string.h>
''' + AVX512_CHECK + r'''
static uint8_t ls[SPU_LS_SIZE];
/* Every native call's registers and local store, so the AVX-512 build can be
 * compared bit for bit with the integer-reference build. */
static unsigned long long s_hash = 1469598103934665603ull;
static void mix(const spu_context* c) {
    const uint8_t* g = (const uint8_t*)c->gpr;
    for (size_t i = 0; i < sizeof c->gpr; ++i) s_hash = (s_hash ^ g[i]) * 1099511628211ull;
    for (size_t i = 0; i < SPU_LS_SIZE; ++i) s_hash = (s_hash ^ ls[i]) * 1099511628211ull;
}

SPU_THREAD_LOCAL void (*g_spu_trampoline_fn)(spu_context*);
int g_spu_ls_watch_n = 0;
void spu_indirect_branch(spu_context* ctx) { (void)ctx; }
void spu_ls_watch_slow(uint32_t a, int w, const uint8_t* p, uint32_t pc, uint32_t lr) {
    (void)a; (void)w; (void)p; (void)pc; (void)lr;
}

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

static uint32_t get16(uint32_t at) { return (uint32_t)ls[at] << 8 | ls[at + 1]; }
static float get_float(uint32_t at) { uint32_t b = get32(at); float f; memcpy(&f, &b, 4); return f; }

/* Track at 0x1000 with `count` components per key: header format << 11 |
 * count << 6 | stride. `fields` are raw key values: floats for format 0, u16
 * for formats 1-4, the packed quaternion word for formats 5-6. */
static void value_track_at(uint32_t track, uint32_t format, uint32_t count, const float* times, const uint32_t* fields,
                        uint32_t keys)
{
    static const uint32_t time_size[7] = { 4, 4, 2, 4, 2, 4, 2 };
    const uint32_t value_size = format == 0 ? 4 * count : format <= 4 ? 2 * count : 4;
    const uint32_t stride = time_size[format] + value_size;
    memset(ls + track, 0, 0x400);
    put16(track, keys); put16(track + 2, format << 11 | count << 6 | stride);
    for (uint32_t k = 0; k < keys; ++k) {
        const uint32_t key = track + stride * k, values = key + 4 + time_size[format];
        if (time_size[format] == 2) put16(key + 4, (uint32_t)(times[k] * 1024.0f));
        else { put16(key + 4, bits(times[k]) >> 16); put16(key + 6, bits(times[k]) & 0xFFFF); }
        for (uint32_t i = 0; i < (format <= 4 ? count : 1); ++i) {
            const uint32_t v = fields[k * 4 + i];
            if (format == 0) { put16(values + 4 * i, v >> 16); put16(values + 4 * i + 2, v & 0xFFFF); }
            else if (format <= 4) put16(values + 2 * i, v);
            else { put16(values, v >> 16); put16(values + 2, v & 0xFFFF); }
        }
    }
}

static void value_track(uint32_t format, uint32_t count, const float* times, const uint32_t* fields,
                        uint32_t keys)
{
    value_track_at(0x1000, format, count, times, fields, keys);
}

/* Animation at 0x800 with two tracks; track 1's position track is at 0x1000
 * and its rotation track at 0x1400. Bit 0 of byte 0 selects word offsets. */
static void animation(uint32_t words)
{
    memset(ls + 0x800, 0, 0x200);
    ls[0x800] = (uint8_t)words; put16(0x802, 2);
    if (words) { put32(0x81C, 0x40); put32(0x900 + 12 + 4, 0x200); put32(0x900 + 12 + 8, 0x300); }
    else { put16(0x81C, 0x40); put16(0x900 + 8 + 4, 0x200); put16(0x900 + 8 + 6, 0x300); }
}

static int pose(spu_context* ctx, float t, uint32_t index, uint32_t cache)
{
    ctx->gpr[0]._u32[0] = 0x2222; ctx->gpr[1]._u32[0] = 0x3F000; ctx->gpr[1]._u32[1] = 0x1000;
    ctx->gpr[3]._u32[0] = 0x2000; ctx->gpr[4]._u32[0] = 0x800; ctx->gpr[5]._u32[0] = bits(t);
    ctx->gpr[6]._u32[0] = index; ctx->gpr[7]._u32[0] = cache; ctx->gpr[8]._u32[0] = bits(2.0f);
    for (int r = 80; r <= 90; ++r) ctx->gpr[r]._u32[0] = 0x80000000u + (uint32_t)r;
    memset(ls + 0x2000, 0, 32);
    if (!haze_img41_track_pose(ctx)) return -1;
    mix(ctx);
    for (int r = 80; r <= 90; ++r) if (ctx->gpr[r]._u32[0] != 0x80000000u + (uint32_t)r) return -2;
    if (ctx->gpr[1]._u32[0] != 0x3F000 || ctx->gpr[1]._u32[1] != 0x1000 || ctx->pc != 0x2222) return -3;
    if (get32(0x3F010) != 0x2222 || get32(0x3F000 - 0x80) != 0x3F000) return -4;
    return 1;
}

static void print_pose(const char* name, spu_context* ctx, float t, uint32_t cache)
{
    printf("%s %d", name, pose(ctx, t, 1, cache));
    for (uint32_t i = 0; i < 7; ++i) printf(" %.6f", get_float(0x2000 + 4 * i));
    if (cache) printf(" cache %u %u %u %u", get16(cache), get16(cache + 2), get16(cache + 4), get16(cache + 6));
    printf("\n");
}

static int sample(spu_context* ctx, float t, uint32_t components, uint32_t cache)
{
    ctx->gpr[0]._u32[0] = 0x2222; ctx->gpr[1]._u32[0] = 0x3F000; ctx->gpr[1]._u32[1] = 0x1000;
    ctx->gpr[3]._u32[0] = 0x1000; ctx->gpr[4]._u32[0] = bits(t);
    ctx->gpr[5]._u32[0] = 0x2000; ctx->gpr[6]._u32[0] = components; ctx->gpr[7]._u32[0] = cache;
    for (int r = 80; r <= 90; ++r) ctx->gpr[r]._u32[0] = 0x80000000u + (uint32_t)r;
    memset(ls + 0x2000, 0, 16);
    if (!haze_img41_track_sample(ctx)) return -1;
    mix(ctx);
    for (int r = 80; r <= 90; ++r) if (ctx->gpr[r]._u32[0] != 0x80000000u + (uint32_t)r) return -2;
    if (ctx->gpr[1]._u32[0] != 0x3F000 || ctx->gpr[1]._u32[1] != 0x1000 || ctx->pc != 0x2222) return -3;
    if (get32(0x3F010) != 0x2222 || get32(0x3F000 - 0x110) != 0x3F000) return -4;
    return (int)ctx->gpr[3]._u32[0];
}

static void print_sample(const char* name, spu_context* ctx, float t, uint32_t components, uint32_t cache)
{
    const int blended = sample(ctx, t, components, cache);
    printf("%s %d", name, blended);
    for (uint32_t i = 0; i < 4; ++i) printf(" %.6f", get_float(0x2000 + 4 * i));
    if (cache) printf(" cache %u %u", get16(cache), get16(cache + 2));
    printf("\n");
}

static int search(spu_context* ctx, uint32_t at, float t, uint32_t hint, uint32_t* low, uint32_t* high) {
    ctx->gpr[0]._u32[0] = 0x2222; ctx->gpr[1]._u32[0] = 0x3F000; ctx->gpr[1]._u32[1] = 0x1000;
    ctx->gpr[3]._u32[0] = at; ctx->gpr[4]._u32[0] = bits(t);
    ctx->gpr[5]._u32[0] = 0x3F020; ctx->gpr[6]._u32[0] = 0x3F030;
    for (int r = 80; r <= 90; ++r) ctx->gpr[r]._u32[0] = 0x80000000u + (uint32_t)r;
    put32(0x3F020, hint); put32(0x3F030, 0xDEAD);
    if (!haze_img41_key_search(ctx)) return -1;
    mix(ctx);
    for (int r = 80; r <= 90; ++r) if (ctx->gpr[r]._u32[0] != 0x80000000u + (uint32_t)r) return -2;
    if (ctx->gpr[1]._u32[0] != 0x3F000 || ctx->pc != 0x2222 || get32(0x3F010) != 0x2222) return -3;
    if (get32(0x3F000 - 0xD0) != 0x3F000 || get32(0x3F000 - 0xA0) != 0x80000059u) return -4;
    *low = get32(0x3F020); *high = get32(0x3F030);
    return (int)ctx->gpr[3]._u32[0];
}

int main(void) {
    static spu_context ctx;
#ifdef SPU_FLOAT_NATIVE_RUNTIME
    g_spu_float_native = native_tier();
    if (!g_spu_float_native) return 77;
#endif
    ctx.ls = ls; ctx.image_id = 41; ctx.host_depth = 1;
    g_spu_ls_probe = 0; g_spu_smc_watch = 0;
    static const uint32_t table[7] = { 0x7528, 0x7528, 0x74D0, 0x7528, 0x74D0, 0x7528, 0x74D0 };
    static const uint32_t values[7] = { 0x8F48, 0x9324, 0x92A4, 0x9224, 0x91A8, 0x90D0, 0x8FB0 };
    static const uint32_t lanes[12] = { 1, 2, 3, 0, 2, 3, 0, 1, 3, 0, 1, 2 };
    for (int i = 0; i < 7; ++i) { put32(0x74B4 + 4 * i, table[i]); put32(0x8F2C + 4 * i, values[i]); }
    for (int i = 0; i < 12; ++i) put32(0xF1A0 + 4 * i, lanes[i]);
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
    put32(0x74B4, 0x7528);

    static const float vtimes[4] = { 0.0f, 1.0f, 2.0f, 4.0f };
    uint32_t fields[16];
    for (uint32_t k = 0; k < 4; ++k)
        for (uint32_t i = 0; i < 4; ++i) fields[4 * k + i] = bits(0.5f * (float)k - (float)i);
    value_track(0, 3, vtimes, fields, 4);
    print_sample("f0-mid", &ctx, 1.25f, 3, 0);
    print_sample("f0-key", &ctx, 2.0f, 3, 0);
    print_sample("f0-before", &ctx, -1.0f, 3, 0);
    print_sample("f0-after", &ctx, 9.0f, 3, 0);
    put32(0x3000, 0xFFFF0000u);
    print_sample("f0-cold", &ctx, 1.5f, 3, 0x3000);
    print_sample("f0-warm", &ctx, 1.75f, 3, 0x3000);
    print_sample("f0-next", &ctx, 3.0f, 3, 0x3000);
    print_sample("f0-back", &ctx, 0.5f, 3, 0x3000);
    for (uint32_t format = 1; format <= 4; ++format) {
        for (uint32_t k = 0; k < 4; ++k)
            for (uint32_t i = 0; i < 4; ++i) fields[4 * k + i] = 1000u + 15000u * k + 5000u * i;
        value_track(format, 3, vtimes, fields, 4);
        char name[8]; snprintf(name, sizeof name, "f%u-mid", format);
        print_sample(name, &ctx, 2.5f, 3, 0);
    }
    /* Quaternion keys: dropped lane, then three 10-bit fields at bits 2, 12, 22. */
    for (uint32_t format = 5; format <= 6; ++format) {
        const uint32_t q[4] = { 0u | 300u << 2 | 500u << 12 | 700u << 22, 1u | 600u << 2 | 400u << 12 | 450u << 22,
                                2u | 100u << 2 | 900u << 12 | 200u << 22, 3u | 512u << 2 | 512u << 12 | 512u << 22 };
        for (uint32_t k = 0; k < 4; ++k) fields[4 * k] = q[k];
        value_track(format, 4, vtimes, fields, 4);
        char name[8];
        snprintf(name, sizeof name, "f%u-a", format); print_sample(name, &ctx, 0.5f, 4, 0);
        snprintf(name, sizeof name, "f%u-b", format); print_sample(name, &ctx, 1.5f, 4, 0);
        snprintf(name, sizeof name, "f%u-c", format); print_sample(name, &ctx, 3.0f, 4, 0);
        snprintf(name, sizeof name, "f%u-k", format); print_sample(name, &ctx, 4.0f, 4, 0);
    }
    for (uint32_t k = 0; k < 4; ++k)
        for (uint32_t i = 0; i < 4; ++i) fields[4 * k + i] = bits(0.5f * (float)k - (float)i);
    value_track_at(0x1000, 0, 3, vtimes, fields, 4);
    {
        const uint32_t q[4] = { 0u | 300u << 2 | 500u << 12 | 700u << 22, 1u | 600u << 2 | 400u << 12 | 450u << 22,
                                2u | 100u << 2 | 900u << 12 | 200u << 22, 3u | 512u << 2 | 512u << 12 | 512u << 22 };
        for (uint32_t k = 0; k < 4; ++k) fields[4 * k] = q[k];
        value_track_at(0x1400, 6, 4, vtimes, fields, 4);
    }
    for (uint32_t words = 0; words <= 1; ++words) {
        animation(words);
        char name[16];
        snprintf(name, sizeof name, "pose%u-mid", words); print_pose(name, &ctx, 1.5f, 0);
        snprintf(name, sizeof name, "pose%u-key", words); print_pose(name, &ctx, 2.0f, 0);
        put32(0x3000, 0xFFFF0000u); put32(0x3004, 0xFFFF0000u);
        snprintf(name, sizeof name, "pose%u-cold", words); print_pose(name, &ctx, 0.5f, 0x3000);
        snprintf(name, sizeof name, "pose%u-warm", words); print_pose(name, &ctx, 0.75f, 0x3000);
    }
    printf("pose-range %d\n", pose(&ctx, 1.0f, 2, 0));
    g_spu_ls_watch_n = 1;
    printf("sample-hooked %d\n", sample(&ctx, 1.0f, 4, 0));
    g_spu_ls_watch_n = 0;
    put32(0x8F2C, 0);
    printf("sample-table %d\n", sample(&ctx, 1.0f, 4, 0));
    printf("hash %016llx\n", s_hash);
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


QUAT_LANES = [(1, 2, 3), (0, 2, 3), (0, 1, 3), (0, 1, 2)]
QUATS = [0 | 300 << 2 | 500 << 12 | 700 << 22, 1 | 600 << 2 | 400 << 12 | 450 << 22,
         2 | 100 << 2 | 900 << 12 | 200 << 22, 3 | 512 << 2 | 512 << 12 | 512 << 22]
TIMES = [0.0, 1.0, 2.0, 4.0]


def decode(fmt, k):
    """Host-float model of 0x8ED8 for the keys the harness writes."""
    if fmt == 0:
        return [0.5 * k - i for i in range(3)] + [0.0]
    if fmt <= 4:
        scale, bias = (2.0 / 65536, 1.0) if fmt <= 2 else (16.0 / 65536, 8.0)
        return [(1000 + 15000 * k + 5000 * i) * scale - bias for i in range(3)] + [0.0]
    packed = QUATS[k]
    q = [0.0] * 4
    for lane, shift in zip(QUAT_LANES[packed & 3], (2, 12, 22)):
        q[lane] = ((packed >> shift) & 1023) * (1.42 / 1023) - 0.71
    q[packed & 3] = max(0.0, 1.0 - sum(v * v for v in q)) ** 0.5
    return q


def model(fmt, t, components):
    if t <= TIMES[0]:
        return 0, decode(fmt, 0)
    if t >= TIMES[-1]:
        return 0, decode(fmt, len(TIMES) - 1)
    if t in TIMES:
        return 0, decode(fmt, TIMES.index(t))
    low = max(i for i, at in enumerate(TIMES) if at < t)
    a, b = decode(fmt, low), decode(fmt, low + 1)
    alpha = (t - TIMES[low]) / (TIMES[low + 1] - TIMES[low])
    weight = -alpha if components == 4 and sum(x * y for x, y in zip(a, b)) < 0 else alpha
    out = [(1 - alpha) * x + weight * y for x, y in zip(a, b)]
    return 1, out[:components] + [0.0] * (4 - components)


SAMPLES = [  # name, format, time, components, cache halfwords after
    ('f0-mid', 0, 1.25, 3, None), ('f0-key', 0, 2.0, 3, None), ('f0-before', 0, -1.0, 3, None),
    ('f0-after', 0, 9.0, 3, None), ('f0-cold', 0, 1.5, 3, (1, 2)), ('f0-warm', 0, 1.75, 3, (1, 2)),
    ('f0-next', 0, 3.0, 3, (2, 3)), ('f0-back', 0, 0.5, 3, (0, 1)),
] + [(f'f{f}-mid', f, 2.5, 3, None) for f in range(1, 5)] + [
    (f'f{f}-{n}', f, t, 4, None) for f in (5, 6) for n, t in (('a', 0.5), ('b', 1.5), ('c', 3.0), ('k', 4.0))]


def normalized(q):
    length = sum(v * v for v in q) ** 0.5
    return [v / length for v in q]


def pose_model(t):
    blended, position = model(0, t, 3)
    rotated, rotation = model(6, t, 4)
    return (normalized(rotation) if rotated else rotation) + [2 * v for v in position[:3]]


POSES = [  # name, time, cache halfwords after (position, rotation)
    (f'pose{w}-{n}', t, cache) for w in (0, 1)
    for n, t, cache in (('mid', 1.5, None), ('key', 2.0, None), ('cold', 0.5, (0, 1, 0, 1)),
                        ('warm', 0.75, (0, 1, 0, 1)))]


class Img41Native(unittest.TestCase):
    def test_key_search(self):
        compiler = clang_cl()
        sdk = ROOT / 'external' / 'ps3recomp' / 'runtime' / 'spu'
        if not compiler or not (sdk / 'spu_helpers.h').is_file():
            self.skipTest('clang-cl or the SDK checkout is unavailable')
        def build_and_run(temp, extra, env=None):
            (temp / 'harness.c').write_text(HARNESS)
            exe = temp / 'harness.exe'
            build = subprocess.run([compiler, '/nologo', '/TC', '/O2', '/W0', '-msse4.1', f'/I{sdk}', f'/I{ROOT / "port"}',
                                    str(temp / 'harness.c'), str(ROOT / 'port' / 'haze_img41_native.c'), *extra,
                                    f'/Fe{exe}', f'/Fo{temp}\\'], capture_output=True, text=True)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            return subprocess.run([str(exe)], capture_output=True, text=True, env=tier_env(env or {}))

        with tempfile.TemporaryDirectory(prefix='haze-img41-') as name:
            run = build_and_run(Path(name), [])
            self.assertEqual(run.returncode, 0, run.stderr)
        # Each native tier must leave exactly the same registers and local
        # store after every call (77: this CPU lacks the tier).
        for tier, env, _ in TIERS:
            with self.subTest(tier=tier), tempfile.TemporaryDirectory(prefix='haze-img41-native-') as name:
                native = build_and_run(Path(name), ['/DSPU_FLOAT_NATIVE_RUNTIME=1', str(sdk / 'spu_float_native.c'),
                                                    str(ROOT / 'port' / 'haze_img41_native_avx2.c')], env)
                if native.returncode != 77:
                    self.assertEqual(native.returncode, 0, native.stderr)
                    self.assertEqual(native.stdout, run.stdout)
        output = run.stdout.split('\n')
        self.assertTrue(output[-2].startswith('hash '))
        run.stdout = '\n'.join(output[:-2] + [''])
        expected = []
        for fmt in ('0', '2'):
            expected += [f'{fmt} {t} {f} {lo} {hi}' for t, f, lo, hi in EXPECTED_PER_FORMAT]
            expected.append(f'{fmt} hint4 1 6 7')
        expected += ['hooked -1', 'table -1']
        lines = run.stdout.split('\n')[:-1]
        self.assertEqual(lines[:len(expected)], expected)
        samples = lines[len(expected):]
        self.assertEqual(samples[-3:], ['pose-range -1', 'sample-hooked -1', 'sample-table -1'])
        poses = samples[len(SAMPLES):-3]
        self.assertEqual(len(poses), len(POSES))
        for line, (name, t, cache) in zip(poses, POSES):
            with self.subTest(name):
                fields = line.split()
                self.assertEqual(fields[:2], [name, '1'])
                for got, want in zip(map(float, fields[2:9]), pose_model(t)):
                    self.assertAlmostEqual(got, want, delta=2e-3)
                if cache:
                    self.assertEqual(fields[9:], ['cache'] + [str(c) for c in cache])
        for line, (name, fmt, t, components, cache) in zip(samples, SAMPLES):
            with self.subTest(name):
                fields = line.split()
                self.assertEqual(fields[0], name)
                blended, values = model(fmt, t, components)
                self.assertEqual(int(fields[1]), blended)
                for got, want in zip(map(float, fields[2:6]), values):
                    self.assertAlmostEqual(got, want, delta=2e-3)
                if cache:
                    self.assertEqual(fields[6:], ['cache', str(cache[0]), str(cache[1])])


if __name__ == '__main__':
    unittest.main()
