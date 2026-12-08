#ifndef HAZE_IMG42_NATIVE_H
#define HAZE_IMG42_NATIVE_H

#include "spu_helpers.h"

#ifdef __cplusplus
extern "C" {
#endif

// Image 42's segment-box overlap test (0x4E08) as host code, from entry to
// return. r3 points to a segment (origin x, y, z, direction x, y, z, then a
// length that scales the direction) and r4 to a box (minimum x, y, z, then
// maximum x, y, z). It runs the separating-axis test against the box's three
// axes and the three cross products with a 1e-6 epsilon, and returns 1 in
// the preferred word of r3 when they overlap, else 0. Every caller tests only
// that word (ceqbi/xsbh on the halfword) and then overwrites r3 (a
// context-sensitive liveness pass over the image), so the other lanes of r3,
// the volatile registers and the translation's scratch frame below r1 are
// left as they were. The arithmetic is the SPU's (haze_spu_float.h), which
// needs AVX-512F; returns 0 without running when that or the region
// conditions are unavailable.
int haze_img42_segment_box(spu_context* ctx);

// The translated 0x4E08 uses this much stack below r1: its frame.
#define HAZE_IMG42_SEGMENT_BOX_STACK 0x70u

// Image 42's segment transform into an object's frame (0x4CE8) as host code,
// from entry to return. r3 is the result, r4 a segment (origin, direction,
// length as above) and r5 the object's 4x4 matrix (rotation rows, then the
// position). The result is the origin minus the position and both vectors
// multiplied by the rotation's transpose (0x74A8, then 0x6F08 twice), and the
// length. Callers read only r1 and r80 up afterwards; r3 is left as the
// translation leaves it (the last quadword stored), the link is saved in the
// caller's frame as the prologue does, and the transposed copy in the frame
// below r1 is not written. Same conditions as the segment-box test; also
// declines when the object or the result overlaps that frame.
int haze_img42_to_local(spu_context* ctx);

// 0x4CE8's frame (its callees use none).
#define HAZE_IMG42_TO_LOCAL_STACK 0xA0u

// Image 42's record cache lookup (0x38D8) as host code when the record is
// cached. r3 is the cache, r4 the result and r5 the record's main-memory
// address. The slot is the address divided by 52, modulo 512; when the
// slot's tag (a word at cache + HAZE_IMG42_RECORD_TAGS) is that address, the
// hit counter at cache + HAZE_IMG42_RECORD_HITS is incremented and the
// slot's 13-word record (cache + 52 * slot) is copied to the result (0x3D90).
// The caller reads only r1 and r80 up afterwards; r3 is left as the
// translation leaves it. On a miss it returns 0 without changing anything,
// and the translation fetches the record.
int haze_img42_record_hit(spu_context* ctx);

// The AVX2/FMA build of the float kernels (haze_img42_native_avx2.c).
int haze_img42_segment_box_avx2(spu_context* ctx);
int haze_img42_to_local_avx2(spu_context* ctx);

#define HAZE_IMG42_RECORD_TAGS 0x6800u
#define HAZE_IMG42_RECORD_HITS 0x7000u
// The lookup has no frame.
#define HAZE_IMG42_RECORD_HIT_STACK 0u

#ifdef __cplusplus
}
#endif

#endif
