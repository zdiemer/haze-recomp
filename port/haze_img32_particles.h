#ifndef HAZE_IMG32_PARTICLES_H
#define HAZE_IMG32_PARTICLES_H

#include "spu_helpers.h"

#ifdef __cplusplus
extern "C" {
#endif

// Image 32's (the effects batch's) particle update loop as host code: the
// loop from 0x9A00 to its exit at 0x9BC4, for one emitter, from the particle
// in r89's preferred word to the count at r1 + 0x15C0. Per particle it ages
// and retires (0x3370), integrates, applies gravity, spin, drag (the image's
// square root, 0xDA08), the turbulence field, the emitter's forces and a
// collision test (0x3418), then grows the emitter's bounds by the particle's
// size curve. The calls run the image's own functions; the rest is the
// SPU's arithmetic (haze_spu_float.h, AVX-512F). Returns 1 after the last
// particle (the caller continues at 0x9BC4), or 0 without changing anything
// when the float kernels, the register shuffle patterns or the local store
// constants it decodes are not the expected ones.
//
// The code after the loop reads only r1, r80 up and, for the next emitter's
// bounds step, r96-r103 (rebuilt from the emitter's curves, as the last
// bounds step leaves them). The loop's other registers (haze_img32_dead) are
// left as they were.
//
// On application 01.36 the loop runs from 0x9230 to its exit at 0x93E0, from
// the particle in r88 to the count in r111; the kernel also sets the
// registers the exit block 0x93C8 does, the counter and last retired
// particle (r88, r113) and, as the last bounds step leaves them, r90-r97.
int haze_img32_particles(spu_context* ctx);

// Registers the host loop leaves stale (bit n of word n / 32 for register n):
// r0, r2-r90 and r123; on 01.36 r0, r2-r87, r89 and r110.
extern const uint32_t haze_img32_dead[4];

// The AVX2/FMA build of the kernel (haze_img32_particles_avx2.c).
int haze_img32_particles_avx2(spu_context* ctx);

// Stack the loop's callees use below r1.
#define HAZE_IMG32_PARTICLES_STACK 0x400u

#ifdef __cplusplus
}
#endif

#endif
