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

#ifdef __cplusplus
}
#endif

#endif
