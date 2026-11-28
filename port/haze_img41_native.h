#ifndef HAZE_IMG41_NATIVE_H
#define HAZE_IMG41_NATIVE_H

// Native replacements for hot functions of SPU image 41, the animation job
// the simulation forks twelve ways each frame (scripts/patches/patch_img41_native.py).

#include "spu_context.h"

#ifdef __cplusplus
extern "C" {
#endif

// 0x8640: find the keys bracketing a time in one animation track. Returns
// 0 without side effects when a diagnostic local-store hook is active or the
// image's key-format table differs; the caller then runs the translation.
// Otherwise it leaves the local store, r0, r1, r3, r80-r127 and the return
// state exactly as the translation does. Other volatile registers keep their
// entry values; the only caller reads none of them before writing them.
int haze_img41_key_search(spu_context* ctx);

#ifdef HAZE_IMG41_NATIVE_VALIDATE
// Diagnostic builds (-SpuNativeValidate) run every call through the
// translation first and the native function from the same state, compare the
// state above and keep the translation's result.
void haze_img41_validate(spu_context* ctx, void (*original)(spu_context*),
                         void (*native)(spu_context*), uint32_t root);
#endif

#ifdef __cplusplus
}
#endif

#endif
