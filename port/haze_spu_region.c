#include "haze_spu_region.h"

#ifdef HAZE_SPU_REGION_VALIDATE
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(_M_X64) || defined(__x86_64__)
#include <xmmintrin.h>
// The host floating-point status the translation's double conversions and
// arithmetic leave behind; some host stand-ins test it.
#define status_get() _mm_getcsr()
#define status_set(x) _mm_setcsr(x)
#else
#define status_get() 0u
#define status_set(x) ((void)(x))
#endif

static SPU_THREAD_LOCAL uint8_t* s_input_ls;
static SPU_THREAD_LOCAL uint8_t* s_output_ls;
static atomic_ulong s_calls;
static atomic_ulong s_mismatches;

static void report(spu_context* ctx, uint32_t pc, const char* what, size_t offset)
{
    const unsigned long n = atomic_fetch_add(&s_mismatches, 1) + 1;
    if (n <= 16)
        fprintf(stderr, "[spu-region] MISMATCH image=%d entry=0x%05X %s offset=0x%zX (mismatch %lu)\n",
                ctx->image_id, pc, what, offset, n);
}

static size_t first_difference(const void* a, const void* b, size_t size)
{
    const uint8_t* x = (const uint8_t*)a;
    const uint8_t* y = (const uint8_t*)b;
    for (size_t i = 0; i < size; ++i)
        if (x[i] != y[i]) return i;
    return size;
}

static void region_validate(spu_context* ctx, void (*translated)(spu_context*, unsigned),
                            void (*fused)(spu_context*, unsigned), unsigned entry, uint32_t pc,
                            const uint32_t* dead, uint32_t stack, int status)
{
    // Each check copies the 256 KB local store three times; check every
    // sixteenth entry so a validation session still plays at a usable rate.
    static SPU_THREAD_LOCAL unsigned s_skip;
    if (s_skip++ & 15u) {
        fused(ctx, entry);
        return;
    }
    if (!s_input_ls) {
        s_input_ls = (uint8_t*)malloc(SPU_LS_SIZE);
        s_output_ls = (uint8_t*)malloc(SPU_LS_SIZE);
        if (!s_input_ls || !s_output_ls) abort();
    }
    u128 input_gpr[128], output_gpr[128];
    void (*const trampoline)(spu_context*) = g_spu_trampoline_fn;
    const uint32_t input_pc = ctx->pc;
    const unsigned input_status = status_get();
    const uint32_t top = ctx->gpr[1]._u32[0] & SPU_LS_MASK;
    const uint32_t bottom = top > stack ? top - stack : 0;
    memcpy(input_gpr, ctx->gpr, sizeof input_gpr);
    memcpy(s_input_ls, ctx->ls, SPU_LS_SIZE);

    translated(ctx, entry);
    const uint32_t output_pc = ctx->pc;
    const unsigned output_status = status_get();
    void (*const output_trampoline)(spu_context*) = g_spu_trampoline_fn;
    memcpy(output_gpr, ctx->gpr, sizeof output_gpr);
    memcpy(s_output_ls, ctx->ls, SPU_LS_SIZE);

    memcpy(ctx->gpr, input_gpr, sizeof input_gpr);
    memcpy(ctx->ls, s_input_ls, SPU_LS_SIZE);
    ctx->pc = input_pc;
    g_spu_trampoline_fn = trampoline;
    status_set(input_status);
    fused(ctx, entry);
    const unsigned fused_status = status_get();

    if (dead)
        for (unsigned r = 0; r < 128; ++r)
            if (dead[r / 32] >> (r % 32) & 1) ctx->gpr[r] = output_gpr[r];
    size_t at;
    if ((at = first_difference(ctx->gpr, output_gpr, sizeof output_gpr)) != sizeof output_gpr)
        report(ctx, pc, "register byte", at);
    else if ((at = first_difference(ctx->ls, s_output_ls, bottom)) != bottom)
        report(ctx, pc, "local store", at);
    else if ((at = first_difference(ctx->ls + top, s_output_ls + top, SPU_LS_SIZE - top)) !=
             SPU_LS_SIZE - top)
        report(ctx, pc, "local store", top + at);
    else if (ctx->pc != output_pc || g_spu_trampoline_fn != output_trampoline)
        report(ctx, pc, "exit state", 0);
    else if (status && fused_status != output_status)
        report(ctx, pc, "floating-point status", fused_status ^ output_status);
    status_set(output_status);
    memcpy(ctx->gpr, output_gpr, sizeof output_gpr);
    memcpy(ctx->ls, s_output_ls, SPU_LS_SIZE);
    ctx->pc = output_pc;
    g_spu_trampoline_fn = output_trampoline;

    const unsigned long calls = atomic_fetch_add(&s_calls, 1) + 1;
    if ((calls & 0xFFFFu) == 0)
        fprintf(stderr, "[spu-region] validated %lu calls, %lu mismatches\n",
                calls, atomic_load(&s_mismatches));
}

void haze_spu_region_validate(spu_context* ctx, void (*translated)(spu_context*, unsigned),
                              void (*fused)(spu_context*, unsigned), unsigned entry, uint32_t pc,
                              const uint32_t* dead)
{
    region_validate(ctx, translated, fused, entry, pc, dead, 0, 0);
}

void haze_spu_loop_validate(spu_context* ctx, void (*translated)(spu_context*, unsigned),
                            void (*fused)(spu_context*, unsigned), unsigned entry, uint32_t pc,
                            const uint32_t* dead, uint32_t stack)
{
    region_validate(ctx, translated, fused, entry, pc, dead, stack, 1);
}

static int preserved(unsigned r) { return r == 0 || r == 1 || r == 3 || r >= 80; }

// Whether register r matches; with r3_word, only r3's preferred word counts.
static int same_register(const spu_context* ctx, const u128* output, unsigned r, int r3_word)
{
    if (r == 3 && r3_word) return ctx->gpr[3]._u32[0] == output[3]._u32[0];
    return !memcmp(&ctx->gpr[r], &output[r], sizeof(u128));
}

static void function_validate(spu_context* ctx, void (*translated)(spu_context*),
                              int (*native)(spu_context*), uint32_t pc, uint32_t stack, int r3_word)
{
    // Regions inside the translated function validate themselves with the
    // buffers above, so this keeps its own.
    static SPU_THREAD_LOCAL uint8_t* s_call_input;
    static SPU_THREAD_LOCAL uint8_t* s_call_output;
    static SPU_THREAD_LOCAL int s_validating;
    static SPU_THREAD_LOCAL unsigned s_skip;
    if (s_validating || (s_skip++ & 15u)) {
        if (!native(ctx)) translated(ctx);
        return;
    }
    if (!s_call_input) {
        s_call_input = (uint8_t*)malloc(SPU_LS_SIZE);
        s_call_output = (uint8_t*)malloc(SPU_LS_SIZE);
        if (!s_call_input || !s_call_output) abort();
    }
    u128 input_gpr[128], output_gpr[128];
    void (*const trampoline)(spu_context*) = g_spu_trampoline_fn;
    const uint32_t input_pc = ctx->pc, link = ctx->gpr[0]._u32[0];
    memcpy(input_gpr, ctx->gpr, sizeof input_gpr);
    memcpy(s_call_input, ctx->ls, SPU_LS_SIZE);

    // The caller drains to the link; do it here so each run completes.
    s_validating = 1;
    translated(ctx);
    spu_drain_call(ctx, link);
    const uint32_t output_pc = ctx->pc;
    void (*const output_trampoline)(spu_context*) = g_spu_trampoline_fn;
    memcpy(output_gpr, ctx->gpr, sizeof output_gpr);
    memcpy(s_call_output, ctx->ls, SPU_LS_SIZE);

    memcpy(ctx->gpr, input_gpr, sizeof input_gpr);
    memcpy(ctx->ls, s_call_input, SPU_LS_SIZE);
    ctx->pc = input_pc;
    g_spu_trampoline_fn = trampoline;
    const int ran = native(ctx);
    if (ran) spu_drain_call(ctx, link);
    s_validating = 0;

    if (ran) {
        const uint32_t top = input_gpr[1]._u32[0] & SPU_LS_MASK;
        const uint32_t bottom = top > stack ? top - stack : 0;
        unsigned r = 0;
        while (r < 128 && (!preserved(r) || same_register(ctx, output_gpr, r, r3_word))) ++r;
        size_t at;
        if (r < 128)
            report(ctx, pc, "register", r);
        else if ((at = first_difference(ctx->ls, s_call_output, bottom)) != bottom)
            report(ctx, pc, "local store", at);
        else if ((at = first_difference(ctx->ls + top, s_call_output + top, SPU_LS_SIZE - top)) !=
                 SPU_LS_SIZE - top)
            report(ctx, pc, "local store", top + at);
        else if (ctx->pc != output_pc || g_spu_trampoline_fn != output_trampoline)
            report(ctx, pc, "return state", 0);
    }
    memcpy(ctx->gpr, output_gpr, sizeof output_gpr);
    memcpy(ctx->ls, s_call_output, SPU_LS_SIZE);
    ctx->pc = output_pc;
    g_spu_trampoline_fn = output_trampoline;

    const unsigned long calls = atomic_fetch_add(&s_calls, 1) + 1;
    if ((calls & 0xFFFFu) == 0)
        fprintf(stderr, "[spu-region] validated %lu calls, %lu mismatches\n",
                calls, atomic_load(&s_mismatches));
}

void haze_spu_function_validate(spu_context* ctx, void (*translated)(spu_context*),
                                int (*native)(spu_context*), uint32_t pc, uint32_t stack)
{
    function_validate(ctx, translated, native, pc, stack, 0);
}

void haze_spu_function_validate_word(spu_context* ctx, void (*translated)(spu_context*),
                                     int (*native)(spu_context*), uint32_t pc, uint32_t stack)
{
    function_validate(ctx, translated, native, pc, stack, 1);
}
#else
// Translation units must not be empty.
typedef int haze_spu_region_unused;
#endif
