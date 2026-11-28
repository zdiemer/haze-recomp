#include "haze_img41_native.h"

#include "spu_helpers.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Image 41 0x8640 (track key search) and its key-time decoder 0x7450, as host
// code. Every local-store access mirrors the translation's quadword form:
// loads read the aligned quadword and rotate it by the instruction's byte
// count, word and halfword stores insert at the cwd/chd slot. That keeps the
// results identical for any track or output alignment, not only the usual one.

enum {
    KEY_TABLE = 0x74B4,        // 0x7450's jump table, one word per key format
    KEY_HALF_TIME = 0x74D0,    // u16 key time in 1/1024 units
    KEY_FLOAT_TIME = 0x7528,   // float key time
    KEY_FORMATS = 7,
};
static const uint32_t s_key_table[KEY_FORMATS] = {
    KEY_FLOAT_TIME, KEY_FLOAT_TIME, KEY_HALF_TIME, KEY_FLOAT_TIME,
    KEY_HALF_TIME, KEY_FLOAT_TIME, KEY_HALF_TIME,
};
static const uint32_t s_epsilon = 0x3727C5ACu;  // 1e-5
static const uint32_t s_time_unit = 0x3A800000u; // 2^-10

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

// 0x7450 called with the stack pointer quadword `stack`: returns the preferred
// word of the result quadword it leaves at stack-0x10.
static uint32_t key_time(spu_context* ctx, u128 stack, uint32_t track, uint32_t index)
{
    const uint32_t sp = stack._u32[0];
    store_quad(ctx, sp - 0x30, stack);                // back chain
    const uint32_t frame = sp - 48;
    const uint32_t result = frame + 0x20;
    const uint32_t header = load_rotated(ctx, track + 2, track + 16);
    store_word(ctx, result, frame, 0);
    const uint32_t format = (header & 0xFFFFu) >> 11;
    if (format < KEY_FORMATS) {
        const uint32_t key = track + (header & 63u) * index;
        if (s_key_table[format] == KEY_HALF_TIME) {
            const uint32_t units = load_rotated_half(ctx, key + 4, key + 18);
            store_word(ctx, result, frame, spu_float_mul(spu_float_pack(units, 0, 0), s_time_unit));
        } else if ((key + 4) & 2) {
            store_half(ctx, result, frame, load_rotated_half(ctx, key + 4, key + 18));
            store_half(ctx, result, frame + 2, load_rotated_half(ctx, key + 6, key + 20));
        } else {
            store_word(ctx, result, frame, load_rotated(ctx, key + 4, key + 4));
        }
    }
    return load_rotated(ctx, result, 0);
}

static inline uint32_t difference(uint32_t a, uint32_t b)
{
    return spu_float_add(a, b ^ 0x80000000u) & 0x7FFFFFFFu;
}

static int hooks_inactive(const spu_context* ctx)
{
    return g_spu_ls_probe == 0 && g_spu_smc_watch == 0 && g_spu_ls_watch_n == 0 &&
           ctx->image_id == 41 && !ctx->policy_mode;
}

int haze_img41_key_search(spu_context* ctx)
{
    if (!hooks_inactive(ctx)) return 0;
    for (uint32_t i = 0; i < KEY_FORMATS; ++i)
        if (load_rotated(ctx, KEY_TABLE + 4 * i, KEY_TABLE + 4 * i) != s_key_table[i]) return 0;

    u128* gpr = ctx->gpr;
    const u128 entry_sp = gpr[1];
    const uint32_t sp = entry_sp._u32[0];
    const uint32_t track = gpr[3]._u32[0];
    const uint32_t time = gpr[4]._u32[0];
    const uint32_t low_out = gpr[5]._u32[0];
    const uint32_t high_out = gpr[6]._u32[0];
    const uint32_t hint = load_rotated(ctx, low_out, low_out);

    // Prologue saves, in the translation's order.
    store_quad(ctx, sp - 0xA0, gpr[89]);
    store_quad(ctx, sp - 0x40, gpr[83]);
    store_quad(ctx, sp + 0x10, gpr[0]);
    store_quad(ctx, sp - 0x10, gpr[80]);
    store_quad(ctx, sp - 0x20, gpr[81]);
    store_quad(ctx, sp - 0x30, gpr[82]);
    store_quad(ctx, sp - 0x50, gpr[84]);
    store_quad(ctx, sp - 0x60, gpr[85]);
    store_quad(ctx, sp - 0x80, gpr[87]);
    store_quad(ctx, sp - 0x70, gpr[86]);
    store_quad(ctx, sp - 0x90, gpr[88]);
    store_quad(ctx, sp - 0xB0, gpr[90]);
    store_quad(ctx, sp - 0xD0, entry_sp);
    const u128 stack = add_lanes(entry_sp, (uint32_t)-208);

    uint32_t found = 1, low, high;
    const uint32_t hint_time = key_time(ctx, stack, track, hint);
    const uint32_t count = load_rotated(ctx, track, track + 14) & 0xFFFFu;
    const uint32_t last_time = key_time(ctx, stack, track, count - 1);
    if (!spu_float_gt(time, hint_time)) {
        low = high = 0;
    } else if (!spu_float_gt(last_time, time)) {
        low = high = (load_rotated(ctx, track, track + 14) & 0xFFFFu) - 1;
    } else {
        uint32_t lower = load_rotated(ctx, low_out, low_out);
        uint32_t upper = (load_rotated(ctx, track, track + 14) & 0xFFFFu) - 1;
        uint32_t i = (upper - lower) >> 1;
        for (;;) {
            const uint32_t at = key_time(ctx, stack, track, i);
            const uint32_t next = key_time(ctx, stack, track, i + 1);
            if (spu_float_gt(s_epsilon, difference(time, at))) { low = high = i; break; }
            if (spu_float_gt(s_epsilon, difference(time, next))) { low = high = i + 1; break; }
            const int after_next = spu_float_gt(time, next);
            if (!after_next && spu_float_gt(time, at)) { low = i; high = i + 1; break; }
            if (!spu_float_gt(at, time)) {
                if (!after_next) { low = high = 0; found = 0; break; }
                const uint32_t step = (upper - i) >> 1;
                lower = i;
                i += step;
            } else {
                upper = i;
                i = lower + ((i - lower) >> 1);
            }
        }
    }
    // The translation writes the high output first, except for a bracket.
    if (low != high) {
        store_word(ctx, low_out, low_out, low);
        store_word(ctx, high_out, high_out, high);
    } else {
        store_word(ctx, high_out, high_out, high);
        store_word(ctx, low_out, low_out, low);
    }

    gpr[0] = load_quad(ctx, sp + 0x10);
    gpr[80] = load_quad(ctx, sp - 0x10);
    gpr[81] = load_quad(ctx, sp - 0x20);
    gpr[82] = load_quad(ctx, sp - 0x30);
    gpr[83] = load_quad(ctx, sp - 0x40);
    gpr[84] = load_quad(ctx, sp - 0x50);
    gpr[85] = load_quad(ctx, sp - 0x60);
    gpr[86] = load_quad(ctx, sp - 0x70);
    gpr[87] = load_quad(ctx, sp - 0x80);
    gpr[88] = load_quad(ctx, sp - 0x90);
    gpr[89] = load_quad(ctx, sp - 0xA0);
    gpr[90] = load_quad(ctx, sp - 0xB0);
    gpr[1] = entry_sp;
    for (int i = 0; i < 4; ++i) gpr[3]._u32[i] = found;
    ctx->pc = gpr[0]._u32[0];
    if (ctx->host_depth == 0) g_spu_trampoline_fn = spu_indirect_branch;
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
