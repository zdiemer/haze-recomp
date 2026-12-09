// haze_img42_native.c built with the AVX2/FMA SPU float helpers, for CPUs
// without AVX-512 (see haze_spu_float.h).
#define HAZE_SPU_FLOAT_AVX2 1
#define haze_img42_segment_box haze_img42_segment_box_avx2
#define haze_img42_to_local haze_img42_to_local_avx2
#define haze_img42_record_hit haze_img42_record_hit_avx2
#include "haze_img42_native.c"
