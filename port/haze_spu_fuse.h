#ifndef HAZE_SPU_FUSE_H
#define HAZE_SPU_FUSE_H

// Support for lifted SPU subtrees fused into one host function by
// scripts/patches/spu_fuse.py.

#include "spu_context.h"

#ifdef __cplusplus
extern "C" {
#endif

// A fused subtree reached a return to an unexpected link, an unlisted
// jump-table target or its continuation depth limit. Registers are written
// back; the SPU halts as it would on a failed guest assertion.
void haze_spu_fused_fault(spu_context* ctx, uint32_t root, uint32_t pc, uint32_t link, unsigned depth);

#ifdef HAZE_SPU_FUSE_VALIDATE
// Diagnostic builds (-DHAZE_SPU_FUSE_VALIDATE=ON) run every call of a fused
// root twice, original first, and compare all registers, the local store and
// the return state. The game keeps the original result.
void haze_spu_fused_validate(spu_context* ctx, void (*original)(spu_context*),
                             void (*fused)(spu_context*), uint32_t root);
#endif

#ifdef __cplusplus
}
#endif

#endif
