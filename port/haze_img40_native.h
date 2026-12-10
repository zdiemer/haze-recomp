#ifndef HAZE_IMG40_NATIVE_H
#define HAZE_IMG40_NATIVE_H

#include "spu_helpers.h"

#ifdef __cplusplus
extern "C" {
#endif

// Image 40's shared-edge search (the 0x64D8 region; see
// scripts/patches/patch_img40_native.py) as host code. For each edge of each
// remaining polygon it finds an earlier polygon with the same two vertices
// and records the pair, up to 50 pairs. Every branch and address in the
// region uses only preferred-slot words, so it runs on scalars: the same
// loads (quadword plus byte rotate), the same word inserts, and r18 advanced
// in every lane as `ai` would. Registers 2-26 other than r18 and 53-79 are
// left as they were: no path from either exit reads them before writing.
// Returns the exit taken (HAZE_IMG40_EDGES_*).
enum { HAZE_IMG40_EDGES_DONE = 1, HAZE_IMG40_EDGES_FULL = 2 };
int haze_img40_edge_search(spu_context* ctx);

// The registers the edge search leaves stale, bit n of word n/32 for
// register n: r2-r26 except r18, and r53-r79.
#define HAZE_IMG40_EDGES_DEAD { 0x07FBFFFCu, 0xFFE00000u, 0x0000FFFFu, 0u }

// Image 40's occludee face test (0x49F0) as host code, from entry to
// return. It transforms one face of an object's bounds, clips it to the view
// volume, rasterizes it as a triangle fan and returns 2 in r3 when a pixel is
// nearer than the depth buffer, else 0. Its callers read only r1, r3 and r80
// up afterwards (a context-sensitive liveness pass over the image), so the
// volatile registers and its scratch below r1 are left as they were. The
// arithmetic is the SPU's (haze_spu_float.h), which needs AVX-512F; returns 0
// without running when that or the region conditions are unavailable.
int haze_img40_face_test(spu_context* ctx);

// The translated 0x49F0 uses this much stack below r1: its frame and
// 0x39A0's.
#define HAZE_IMG40_FACE_STACK 0x940u

// Image 40's occluder polygon (0x5830) as host code: the same transform,
// clip and projection as the face test, then 0x51A8's scan conversion into
// the depth buffer at 0x8000 (0x8080 on 01.36), keeping the larger depth
// per pixel. Its caller reads only r1 and r84 up afterwards; the host code
// leaves r3 as the epilogue does. Same conditions as the face test.
int haze_img40_occluder(spu_context* ctx);

// 0x5830's frame and 0x39A0's.
#define HAZE_IMG40_OCCLUDER_STACK 0x900u

// The AVX2/FMA build of the float kernels (haze_img40_native_avx2.c).
int haze_img40_face_test_avx2(spu_context* ctx);
int haze_img40_occluder_avx2(spu_context* ctx);

#ifdef __cplusplus
}
#endif

#endif
