// haze_img32_particles.c built with the AVX2/FMA SPU float helpers, for CPUs
// without AVX-512 (see haze_spu_float.h).
#define HAZE_SPU_FLOAT_AVX2 1
#define haze_img32_particles haze_img32_particles_avx2
#define haze_img32_dead haze_img32_dead_avx2
#include "haze_img32_particles.c"
