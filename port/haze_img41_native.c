#include "haze_img41_native.h"

#include "haze_app_version.h"
#include "haze_spu_float.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Image 41's track sampler 0x93A8 with the key search 0x8640, the key-time
// decoder 0x7450 and the value decoder 0x8ED8 it calls, as host code. Every
// local-store access mirrors the translation's quadword form: loads read the
// aligned quadword and rotate it by the instruction's byte count, word and
// halfword stores insert at the cwd/chd slot. That keeps the results identical
// for any track or output alignment, not only the usual one. Float arithmetic
// gives the SPU's exact results (see haze_img41_track.inc).

// In application 01.36's image 41 the functions these kernels replace and
// reach are the same code 8 bytes later (scripts/patches/patch_img41_native.py);
// its data is where it was. Code addresses are 01.00's plus IMG41_CODE.
#define IMG41_CODE HAZE_APP_ADDRESS(0u, 8u)
enum {
    KEY_TABLE = 0x74B4 + IMG41_CODE,       // 0x7450's jump table, one word per key format
    KEY_HALF_TIME = 0x74D0 + IMG41_CODE,   // u16 key time in 1/1024 units
    KEY_FLOAT_TIME = 0x7528 + IMG41_CODE,  // float key time
    KEY_FORMATS = 7,
    VALUE_TABLE = 0x8F2C + IMG41_CODE,     // 0x8ED8's jump table, one word per key format
    QUAT_LANES = 0xF1A0,                   // the three stored lanes for each dropped lane
};
static const uint32_t s_key_table[KEY_FORMATS] = {
    KEY_FLOAT_TIME, KEY_FLOAT_TIME, KEY_HALF_TIME, KEY_FLOAT_TIME,
    KEY_HALF_TIME, KEY_FLOAT_TIME, KEY_HALF_TIME,
};
// Formats 0-6: floats, u16 in [-1, 1] after a float or u16 time, u16 in
// [-8, 8] after either, and smallest-three quaternions after either.
static const uint32_t s_value_table[KEY_FORMATS] = {
    0x8F48 + IMG41_CODE, 0x9324 + IMG41_CODE, 0x92A4 + IMG41_CODE, 0x9224 + IMG41_CODE,
    0x91A8 + IMG41_CODE, 0x90D0 + IMG41_CODE, 0x8FB0 + IMG41_CODE,
};
static const uint32_t s_epsilon = 0x3727C5ACu;  // 1e-5
static const uint32_t s_time_unit = 0x3A800000u; // 2^-10
static const uint32_t s_one = 0x3F800000u;
static const uint32_t s_sign = 0x80000000u;

static inline uint8_t* quad(spu_context* ctx, uint32_t address)
{
    return ctx->ls + (address & (SPU_LS_MASK & ~0xFu));
}

// Preferred word of rotqby(lqd(address), rotate).
static inline uint32_t load_rotated(spu_context* ctx, uint32_t address, uint32_t rotate)
{
    const uint8_t* q = quad(ctx, address);
    rotate &= 15;
    return (uint32_t)q[rotate] << 24 | (uint32_t)q[(rotate + 1) & 15] << 16 |
           (uint32_t)q[(rotate + 2) & 15] << 8 | q[(rotate + 3) & 15];
}

// Preferred halfword (bytes 2-3 of the preferred word) of the same.
static inline uint32_t load_rotated_half(spu_context* ctx, uint32_t address, uint32_t rotate)
{
    const uint8_t* q = quad(ctx, address);
    rotate &= 15;
    return (uint32_t)q[(rotate + 2) & 15] << 8 | q[(rotate + 3) & 15];
}

// Store of shufb(value, lqd(address), cwd(slot, 0)).
static inline void store_word(spu_context* ctx, uint32_t address, uint32_t slot, uint32_t value)
{
    uint8_t* p = quad(ctx, address) + (slot & 0xC);
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);  p[3] = (uint8_t)value;
}

// Store of shufb(value, lqd(address), chd(slot, 0)).
static inline void store_half(spu_context* ctx, uint32_t address, uint32_t slot, uint32_t value)
{
    uint8_t* p = quad(ctx, address) + (slot & 0xE);
    p[0] = (uint8_t)(value >> 8); p[1] = (uint8_t)value;
}

static inline void store_quad(spu_context* ctx, uint32_t address, u128 value)
{
    uint8_t* p = quad(ctx, address);
    for (int i = 0; i < 4; ++i) {
        const uint32_t w = value._u32[i];
        p[4 * i] = (uint8_t)(w >> 24); p[4 * i + 1] = (uint8_t)(w >> 16);
        p[4 * i + 2] = (uint8_t)(w >> 8); p[4 * i + 3] = (uint8_t)w;
    }
}

static inline u128 load_quad(spu_context* ctx, uint32_t address)
{
    const uint8_t* p = quad(ctx, address);
    u128 value;
    for (int i = 0; i < 4; ++i)
        value._u32[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 |
                        (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
    return value;
}

static inline u128 add_lanes(u128 value, uint32_t addend)
{
    for (int i = 0; i < 4; ++i) value._u32[i] += addend;
    return value;
}

static inline u128 splat(uint32_t value)
{
    u128 quad;
    for (int i = 0; i < 4; ++i) quad._u32[i] = value;
    return quad;
}

// 0x7748: store the position and rotation track addresses of track `index`
// of animation `anim` at `position_out` and `rotation_out` (when nonzero).
// Bit 0 of the animation's first byte selects word or halfword offsets.
static void track_pair(spu_context* ctx, uint32_t anim, uint32_t index, uint32_t position_out,
                       uint32_t rotation_out)
{
    uint32_t position, rotation;
    if (load_rotated(ctx, anim, anim + 13) & 1u) {
        const uint32_t base = (load_rotated(ctx, anim + 28, anim + 28) << 2) + anim + 12 * index;
        position = load_rotated(ctx, base + 4, base + 4);
        rotation = load_rotated(ctx, base + 8, base + 8);
    } else {
        const uint32_t base = ((load_rotated(ctx, anim + 28, anim + 42) & 0xFFFFu) << 2) + anim + (index << 3);
        rotation = load_rotated(ctx, base + 6, base + 20) & 0xFFFFu;
        position = load_rotated(ctx, base + 4, base + 18) & 0xFFFFu;
    }
    if (position_out) store_word(ctx, position_out, position_out, (position << 2) + anim);
    if (rotation_out) store_word(ctx, rotation_out, rotation_out, (rotation << 2) + anim);
}

static inline uint32_t lane(u128 (*op)(u128), uint32_t value)
{
    return op(splat(value))._u32[0];
}

// The float-using functions, compiled twice: with the SDK's integer SPU float
// reference, and where the AVX-512 kernels can run, with those. Both give the
// translation's bits; the kernels take integer paths only for extended-range
// operands, so ordinary animation data stays in hardware arithmetic.
#define IMG41_NAME(name) name##_reference
#define IMG41_TARGET
#define f32_add spu_float_add
#define f32_mul spu_float_mul
#define f32_madd spu_float_madd
#include "haze_img41_track.inc"
#undef IMG41_NAME
#undef IMG41_TARGET
#undef f32_add
#undef f32_mul
#undef f32_madd

#ifdef SPU_FLOAT_NATIVE_HOST
#define IMG41_NAME(name) name##_native
#define IMG41_TARGET HAZE_SPU_FLOAT_TARGET
#define f32_add haze_spu_fa
#define f32_mul haze_spu_fm
#define f32_madd haze_spu_fma
#include "haze_img41_track.inc"
#undef IMG41_NAME
#undef IMG41_TARGET
#undef f32_add
#undef f32_mul
#undef f32_madd
#else
#define key_search_native key_search_reference
#define track_sample_native track_sample_reference
#define track_pose_native track_pose_reference
#endif

static int hooks_inactive(const spu_context* ctx)
{
    return g_spu_ls_probe == 0 && g_spu_smc_watch == 0 && g_spu_ls_watch_n == 0 &&
           ctx->image_id == 41 && !ctx->policy_mode;
}

static int tables_match(spu_context* ctx)
{
    for (uint32_t i = 0; i < KEY_FORMATS; ++i)
        if (load_rotated(ctx, KEY_TABLE + 4 * i, KEY_TABLE + 4 * i) != s_key_table[i] ||
            load_rotated(ctx, VALUE_TABLE + 4 * i, VALUE_TABLE + 4 * i) != s_value_table[i])
            return 0;
    return 1;
}

static inline void finish_return(spu_context* ctx)
{
    ctx->pc = ctx->gpr[0]._u32[0];
    if (ctx->host_depth == 0) g_spu_trampoline_fn = spu_indirect_branch;
}

int haze_img41_key_search(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img41_key_search_avx2(ctx));
    if (!hooks_inactive(ctx) || !tables_match(ctx)) return 0;
    if (haze_spu_float_ready()) key_search_native(ctx);
    else key_search_reference(ctx);
    finish_return(ctx);
    return 1;
}

int haze_img41_track_sample(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img41_track_sample_avx2(ctx));
    if (!hooks_inactive(ctx) || !tables_match(ctx)) return 0;
    if (haze_spu_float_ready()) track_sample_native(ctx);
    else track_sample_reference(ctx);
    finish_return(ctx);
    return 1;
}

int haze_img41_track_pose(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img41_track_pose_avx2(ctx));
    if (!hooks_inactive(ctx) || !tables_match(ctx)) return 0;
    if (!(haze_spu_float_ready() ? track_pose_native(ctx) : track_pose_reference(ctx))) return 0;
    finish_return(ctx);
    return 1;
}

#ifdef HAZE_IMG41_NATIVE_VALIDATE
#include <stdatomic.h>

static SPU_THREAD_LOCAL uint8_t* s_input_ls;
static SPU_THREAD_LOCAL uint8_t* s_output_ls;
static atomic_ulong s_calls;
static atomic_ulong s_mismatches;

static void report(spu_context* ctx, uint32_t root, const char* what, size_t offset)
{
    const unsigned long n = atomic_fetch_add(&s_mismatches, 1) + 1;
    if (n <= 16)
        fprintf(stderr, "[img41-native] MISMATCH root=0x%05X %s offset=0x%zX lr=0x%05X (mismatch %lu)\n",
                root, what, offset, ctx->gpr[0]._u32[0], n);
}

static size_t first_difference(const void* a, const void* b, size_t size)
{
    const uint8_t* x = (const uint8_t*)a;
    const uint8_t* y = (const uint8_t*)b;
    for (size_t i = 0; i < size; ++i)
        if (x[i] != y[i]) return i;
    return size;
}

static int preserved(int r) { return r == 0 || r == 1 || r == 3 || r >= 80; }

void haze_img41_validate(spu_context* ctx, void (*original)(spu_context*),
                         void (*native)(spu_context*), uint32_t root)
{
    static SPU_THREAD_LOCAL int s_validating;
    if (s_validating) {
        original(ctx);
        return;
    }
    if (!s_input_ls) {
        s_input_ls = (uint8_t*)malloc(SPU_LS_SIZE);
        s_output_ls = (uint8_t*)malloc(SPU_LS_SIZE);
        if (!s_input_ls || !s_output_ls) abort();
    }
    u128 input_gpr[128], output_gpr[128];
    void (*const trampoline)(spu_context*) = g_spu_trampoline_fn;
    const uint32_t link = ctx->gpr[0]._u32[0];
    memcpy(input_gpr, ctx->gpr, sizeof input_gpr);
    memcpy(s_input_ls, ctx->ls, SPU_LS_SIZE);

    // The caller drains to the link; do it here so each run completes.
    s_validating = 1;
    original(ctx);
    spu_drain_call(ctx, link);
    const uint32_t output_pc = ctx->pc;
    void (*const output_trampoline)(spu_context*) = g_spu_trampoline_fn;
    memcpy(output_gpr, ctx->gpr, sizeof output_gpr);
    memcpy(s_output_ls, ctx->ls, SPU_LS_SIZE);

    memcpy(ctx->gpr, input_gpr, sizeof input_gpr);
    memcpy(ctx->ls, s_input_ls, SPU_LS_SIZE);
    g_spu_trampoline_fn = trampoline;
    native(ctx);
    spu_drain_call(ctx, link);
    s_validating = 0;

    size_t at;
    int r = 0;
    while (r < 128 && (!preserved(r) || !memcmp(&ctx->gpr[r], &output_gpr[r], sizeof(u128)))) ++r;
    if (r < 128)
        report(ctx, root, "register", (size_t)r);
    else if ((at = first_difference(ctx->ls, s_output_ls, SPU_LS_SIZE)) != SPU_LS_SIZE)
        report(ctx, root, "local store", at);
    else if (ctx->pc != output_pc || g_spu_trampoline_fn != output_trampoline)
        report(ctx, root, "return state", 0);
    memcpy(ctx->gpr, output_gpr, sizeof output_gpr);
    memcpy(ctx->ls, s_output_ls, SPU_LS_SIZE);
    ctx->pc = output_pc;
    g_spu_trampoline_fn = output_trampoline;

    const unsigned long calls = atomic_fetch_add(&s_calls, 1) + 1;
    if ((calls & 0xFFFFu) == 0)
        fprintf(stderr, "[img41-native] validated %lu calls, %lu mismatches\n",
                calls, atomic_load(&s_mismatches));
}
#endif
