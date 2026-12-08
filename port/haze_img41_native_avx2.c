// haze_img41_native.c built with the AVX2/FMA SPU float helpers, for CPUs
// without AVX-512 (see haze_spu_float.h).
#define HAZE_SPU_FLOAT_AVX2 1
#define haze_img41_key_search haze_img41_key_search_avx2
#define haze_img41_track_sample haze_img41_track_sample_avx2
#define haze_img41_track_pose haze_img41_track_pose_avx2
#define haze_img41_validate haze_img41_validate_avx2
#include "haze_img41_native.c"
