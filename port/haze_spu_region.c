#include "haze_spu_region.h"

#ifdef HAZE_SPU_REGION_VALIDATE
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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

void haze_spu_region_validate(spu_context* ctx, void (*translated)(spu_context*, unsigned),
                              void (*fused)(spu_context*, unsigned), unsigned entry, uint32_t pc,
                              const uint32_t* dead)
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
    memcpy(input_gpr, ctx->gpr, sizeof input_gpr);
    memcpy(s_input_ls, ctx->ls, SPU_LS_SIZE);

    translated(ctx, entry);
    const uint32_t output_pc = ctx->pc;
    void (*const output_trampoline)(spu_context*) = g_spu_trampoline_fn;
    memcpy(output_gpr, ctx->gpr, sizeof output_gpr);
    memcpy(s_output_ls, ctx->ls, SPU_LS_SIZE);

    memcpy(ctx->gpr, input_gpr, sizeof input_gpr);
    memcpy(ctx->ls, s_input_ls, SPU_LS_SIZE);
    ctx->pc = input_pc;
    g_spu_trampoline_fn = trampoline;
    fused(ctx, entry);

    if (dead)
        for (unsigned r = 0; r < 128; ++r)
            if (dead[r / 32] >> (r % 32) & 1) ctx->gpr[r] = output_gpr[r];
    size_t at;
    if ((at = first_difference(ctx->gpr, output_gpr, sizeof output_gpr)) != sizeof output_gpr)
        report(ctx, pc, "register byte", at);
    else if ((at = first_difference(ctx->ls, s_output_ls, SPU_LS_SIZE)) != SPU_LS_SIZE)
        report(ctx, pc, "local store", at);
    else if (ctx->pc != output_pc || g_spu_trampoline_fn != output_trampoline)
        report(ctx, pc, "exit state", 0);
    memcpy(ctx->gpr, output_gpr, sizeof output_gpr);
    memcpy(ctx->ls, s_output_ls, SPU_LS_SIZE);
    ctx->pc = output_pc;
    g_spu_trampoline_fn = output_trampoline;

    const unsigned long calls = atomic_fetch_add(&s_calls, 1) + 1;
    if ((calls & 0xFFFFu) == 0)
        fprintf(stderr, "[spu-region] validated %lu calls, %lu mismatches\n",
                calls, atomic_load(&s_mismatches));
}
#else
// Translation units must not be empty.
typedef int haze_spu_region_unused;
#endif
