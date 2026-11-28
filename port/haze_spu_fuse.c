#include "haze_spu_fuse.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void spu_halt(spu_context* ctx);

void haze_spu_fused_fault(spu_context* ctx, uint32_t root, uint32_t pc, uint32_t link, unsigned depth)
{
    fprintf(stderr, "[spu-fuse] image=%d root=0x%05X left its subtree: target=0x%05X link=0x%05X depth=%u"
                    " -- halting the SPU\n", ctx->image_id, root, pc, link, depth);
    fflush(stderr);
    ctx->status = SPU_STATUS_STOPPED_BY_HALT;
    spu_halt(ctx);
}

#ifdef HAZE_SPU_FUSE_VALIDATE
#include <stdatomic.h>

static SPU_THREAD_LOCAL uint8_t* s_input_ls;
static SPU_THREAD_LOCAL uint8_t* s_output_ls;
static atomic_ulong s_calls;
static atomic_ulong s_mismatches;

static void report(spu_context* ctx, uint32_t root, const char* what, size_t offset)
{
    const unsigned long n = atomic_fetch_add(&s_mismatches, 1) + 1;
    if (n <= 16)
        fprintf(stderr, "[spu-fuse] MISMATCH image=%d root=0x%05X %s offset=0x%zX (mismatch %lu)\n",
                ctx->image_id, root, what, offset, n);
}

static size_t first_difference(const void* a, const void* b, size_t size)
{
    const uint8_t* x = (const uint8_t*)a;
    const uint8_t* y = (const uint8_t*)b;
    for (size_t i = 0; i < size; ++i)
        if (x[i] != y[i]) return i;
    return size;
}

void haze_spu_fused_validate(spu_context* ctx, void (*original)(spu_context*),
                             void (*fused)(spu_context*), uint32_t root)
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

    // The caller drains the root's trampolines to its link; do it here so the
    // original finishes before the fused run starts from the same state.
    original(ctx);
    spu_drain_call(ctx, link);
    const uint32_t output_pc = ctx->pc;
    void (*const output_trampoline)(spu_context*) = g_spu_trampoline_fn;
    memcpy(output_gpr, ctx->gpr, sizeof output_gpr);
    memcpy(s_output_ls, ctx->ls, SPU_LS_SIZE);

    memcpy(ctx->gpr, input_gpr, sizeof input_gpr);
    memcpy(ctx->ls, s_input_ls, SPU_LS_SIZE);
    g_spu_trampoline_fn = trampoline;
    fused(ctx);

    size_t at;
    if ((at = first_difference(ctx->gpr, output_gpr, sizeof output_gpr)) != sizeof output_gpr)
        report(ctx, root, "register byte", at);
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
        fprintf(stderr, "[spu-fuse] validated %lu calls, %lu mismatches\n",
                calls, atomic_load(&s_mismatches));
}
#endif
