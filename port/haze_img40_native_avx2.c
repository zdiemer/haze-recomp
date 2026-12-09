// haze_img40_native.c built with the AVX2/FMA SPU float helpers, for CPUs
// without AVX-512 (see haze_spu_float.h).
#define HAZE_SPU_FLOAT_AVX2 1
#define haze_img40_edge_search haze_img40_edge_search_avx2
#define haze_img40_face_test haze_img40_face_test_avx2
#define haze_img40_occluder haze_img40_occluder_avx2
#include "haze_img40_native.c"
