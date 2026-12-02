#ifndef HAZE_SPU_REGION_H
#define HAZE_SPU_REGION_H

// Support for lifted SPU loop regions fused into one host function by
// scripts/patches/spu_region.py.

#include "spu_helpers.h"

#ifdef __cplusplus
extern "C" {
#endif

// A fused region skips the drain loop between its members, which is where
// interrupts are taken and diagnostic hooks observe each hop. Run it only
// when none of those can act; otherwise the member's original body runs.
static inline int haze_spu_region_ready(const spu_context* ctx)
{
    return !ctx->int_enable && !ctx->policy_mode && ctx->ls == ctx->ls_store &&
           g_spu_ls_probe == 0 && g_spu_smc_watch == 0 && g_spu_ls_watch_n == 0 &&
           g_yz_lockstep_on == 0;
}

#ifdef HAZE_SPU_REGION_VALIDATE
// Diagnostic builds (-DHAZE_SPU_NATIVE_VALIDATE=ON) run every sixteenth
// region entry twice, translated member by member first, and compare all
// registers, the local store and the exit state. The game keeps the
// translated result. Host code standing in for a region may leave the
// registers in dead (bit n of word n/32 for register n, or NULL for none)
// stale; they are not compared.
void haze_spu_region_validate(spu_context* ctx, void (*translated)(spu_context*, unsigned),
                              void (*fused)(spu_context*, unsigned), unsigned entry, uint32_t pc,
                              const uint32_t* dead);

// The same for a loop whose host code calls the image's own functions: their
// frames, the `stack` bytes below r1, are not compared; the host
// floating-point status (MXCSR), from the same start, is.
void haze_spu_loop_validate(spu_context* ctx, void (*translated)(spu_context*, unsigned),
                            void (*fused)(spu_context*, unsigned), unsigned entry, uint32_t pc,
                            const uint32_t* dead, uint32_t stack);

// The same for host code standing in for a whole function (entry to
// return): runs the translation to the link, then `native`, and compares
// r0, r1, r3 and r80 up, the local store outside the `stack` bytes below r1,
// and the return state. `native` returns 0 when it declined to run.
void haze_spu_function_validate(spu_context* ctx, void (*translated)(spu_context*),
                                int (*native)(spu_context*), uint32_t pc, uint32_t stack);

// The same for a function whose callers read only the preferred word of r3:
// the other lanes of r3 are not compared.
void haze_spu_function_validate_word(spu_context* ctx, void (*translated)(spu_context*),
                                     int (*native)(spu_context*), uint32_t pc, uint32_t stack);
#endif

#ifdef __cplusplus
}
#endif

#endif
