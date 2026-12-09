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

// 0x93A8: sample one track (key search, 0x8ED8 value decode, linear or
// shorter-way quaternion blend, key cache update), the caller of 0x8640.
// Same contract; its three callers read no volatile register but r3.
int haze_img41_track_sample(spu_context* ctx);

// 0x96A8: pose one track (0x7748 track lookup, weighted position and
// normalized rotation through 0x93A8). Same contract; its callers read no
// volatile register. Returns 0 for a track index past the animation's count.
int haze_img41_track_pose(spu_context* ctx);

// The AVX2/FMA build of the kernels (haze_img41_native_avx2.c).
int haze_img41_key_search_avx2(spu_context* ctx);
int haze_img41_track_sample_avx2(spu_context* ctx);
int haze_img41_track_pose_avx2(spu_context* ctx);

#ifdef HAZE_IMG41_NATIVE_VALIDATE
// Diagnostic builds (-SpuNativeValidate) run every call through the
// translation first and the native function from the same state, compare the
// state above and keep the translation's result. Calls nested inside a
// validated call run the translation only.
void haze_img41_validate(spu_context* ctx, void (*original)(spu_context*),
                         void (*native)(spu_context*), uint32_t root);
#endif

#ifdef __cplusplus
}
#endif

#endif
