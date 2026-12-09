#ifndef HAZE_SPU_FLOAT_H
#define HAZE_SPU_FLOAT_H

// SPU single-precision arithmetic for host code that stands in for lifted SPU
// functions. These are the SDK's native float kernels
// (runtime/spu/spu_float_native.c) made inlinable: ordinary operands use
// hardware round-toward-zero and flush zero-exponent values; operands with
// extended-range or overflow-risk exponents take the SDK's integer reference
// for that lane. The results are the bits the translated code computes.
//
// Only for Windows x64 Clang builds with SPU_FLOAT_NATIVE_RUNTIME, where
// SPU_FLOAT_NATIVE_HOST is defined. Callers check haze_spu_float_ready() before
// running and carry HAZE_SPU_FLOAT_TARGET.
//
// Two tiers, as in the SDK. A kernel source compiles once as written, with
// AVX-512 helpers, and once more with HAZE_SPU_FLOAT_AVX2 defined and its
// exported names suffixed _avx2 (the haze_*_avx2.c wrappers), with AVX2/FMA
// helpers that produce the same bits for CPUs without AVX-512. Each entry
// point starts with HAZE_SPU_FLOAT_DELEGATE(<its _avx2 twin>), which hands the
// call to the AVX2 build while the SDK runs its AVX2 tier.

#include "spu_helpers.h"

#if defined(SPU_FLOAT_NATIVE_HOST) && defined(HAZE_SPU_FLOAT_AVX2)
#define haze_spu_float_ready() spu_float_native_tier2()
#define HAZE_SPU_FLOAT_DELEGATE(call) ((void)0)
#elif defined(SPU_FLOAT_NATIVE_HOST)
#define haze_spu_float_ready() spu_float_native_active()
#define HAZE_SPU_FLOAT_DELEGATE(call) \
    do { if (spu_float_native_tier2()) return call; } while (0)
#else
#define haze_spu_float_ready() 0
#define HAZE_SPU_FLOAT_DELEGATE(call) ((void)0)
#endif

#ifdef SPU_FLOAT_NATIVE_HOST
#include <immintrin.h>

#ifdef HAZE_SPU_FLOAT_AVX2
#define HAZE_SPU_FLOAT_TARGET __attribute__((target("avx2,fma")))
#else
#define HAZE_SPU_FLOAT_TARGET __attribute__((target("avx512f")))
#endif
#define HAZE_SPU_FLOAT_ROUND (_MM_FROUND_TO_ZERO | _MM_FROUND_NO_EXC)
#define HAZE_SPU_SIGN 0x80000000u

static inline HAZE_SPU_FLOAT_TARGET __m128 haze_spu_scalar(uint32_t bits)
{
    return _mm_castsi128_ps(_mm_cvtsi32_si128((int)bits));
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_bits(__m128 value)
{
    return (uint32_t)_mm_cvtsi128_si32(_mm_castps_si128(value));
}

#ifdef HAZE_SPU_FLOAT_AVX2
// The SDK's AVX2/FMA method (runtime/spu/spu_float_native.c): add and madd
// take round-to-nearest plus the exact TwoSum error and step toward zero when
// that error points the other way; products are exact in double precision and
// truncate to float by clearing the low 29 mantissa bits. add and madd need
// round-to-nearest without FTZ/DAZ; other MXCSR modes take the reference.
static inline int haze_spu_nearest(void) { return (_mm_getcsr() & 0xE040u) == 0; }

static inline HAZE_SPU_FLOAT_TARGET __m128i haze_spu_toward_zero(__m128i s, __m128i e)
{
    const __m128i opposite = _mm_srai_epi32(_mm_xor_si128(s, e), 31);
    const __m128i nonzero = _mm_xor_si128(
        _mm_cmpeq_epi32(_mm_slli_epi32(e, 1), _mm_setzero_si128()), _mm_set1_epi32(-1));
    return _mm_add_epi32(s, _mm_and_si128(opposite, nonzero));
}

// An exact double truncated toward zero to float; below the normal range, 0.
static inline HAZE_SPU_FLOAT_TARGET __m256d haze_spu_truncate(__m256d x)
{
    const __m256d low = _mm256_castsi256_pd(_mm256_set1_epi64x(~0x1FFFFFFFll));
    const __m256d magnitude = _mm256_castsi256_pd(_mm256_set1_epi64x(0x7FFFFFFFFFFFFFFFll));
    const __m256d tiny = _mm256_cmp_pd(_mm256_and_pd(x, magnitude), _mm256_set1_pd(0x1p-126), _CMP_LT_OQ);
    return _mm256_andnot_pd(tiny, _mm256_and_pd(x, low));
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_truncate1(__m128d x)
{
    uint64_t bits = (uint64_t)_mm_cvtsi128_si64(_mm_castpd_si128(x));
    if ((bits & 0x7FF0000000000000ull) < (uint64_t)(1023 - 126) << 52) return 0;
    bits &= ~0x1FFFFFFFull;
    return haze_spu_bits(_mm_cvtsd_ss(_mm_setzero_ps(), _mm_castsi128_pd(_mm_cvtsi64_si128((long long)bits))));
}

static inline HAZE_SPU_FLOAT_TARGET __m128d haze_spu_double(uint32_t bits)
{
    return _mm_cvtss_sd(_mm_setzero_pd(), haze_spu_scalar(bits));
}

static inline __m128i haze_spu_lanes(int bits)
{
    const __m128i select = _mm_setr_epi32(1, 2, 4, 8);
    return _mm_cmpeq_epi32(_mm_and_si128(_mm_set1_epi32(bits), select), select);
}
#endif

static inline uint32_t haze_spu_exponent(uint32_t bits) { return bits >> 23 & 0xFFu; }

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fa(uint32_t a, uint32_t b)
{
    const uint32_t x = spu_float_canonical(a), y = spu_float_canonical(b);
    if (__builtin_expect((x & 0x7F800000u) > 0x7E800000u || (y & 0x7F800000u) > 0x7E800000u, 0))
        return spu_float_add(a, b);
#ifdef HAZE_SPU_FLOAT_AVX2
    if (__builtin_expect(!haze_spu_nearest(), 0)) return spu_float_add(a, b);
    const __m128 p = haze_spu_scalar(x), q = haze_spu_scalar(y);
    const __m128 s = _mm_add_ss(p, q), r = _mm_sub_ss(s, p);
    const __m128 e = _mm_add_ss(_mm_sub_ss(p, _mm_sub_ss(s, r)), _mm_sub_ss(q, r));
    return spu_float_canonical((uint32_t)_mm_cvtsi128_si32(
        haze_spu_toward_zero(_mm_castps_si128(s), _mm_castps_si128(e))));
#else
    return spu_float_canonical(haze_spu_bits(
        _mm_add_round_ss(haze_spu_scalar(x), haze_spu_scalar(y), HAZE_SPU_FLOAT_ROUND)));
#endif
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fm(uint32_t a, uint32_t b)
{
    const uint32_t x = spu_float_canonical(a), y = spu_float_canonical(b);
    const uint32_t ex = haze_spu_exponent(x), ey = haze_spu_exponent(y);
    if (__builtin_expect(ex == 255 || ey == 255 || ex + ey > 379, 0)) return spu_float_mul(a, b);
#ifdef HAZE_SPU_FLOAT_AVX2
    return spu_float_canonical(haze_spu_truncate1(_mm_mul_sd(haze_spu_double(x), haze_spu_double(y))));
#else
    return spu_float_canonical(haze_spu_bits(
        _mm_mul_round_ss(haze_spu_scalar(x), haze_spu_scalar(y), HAZE_SPU_FLOAT_ROUND)));
#endif
}

// fma a*b+c with one rounding.
static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fma(uint32_t a, uint32_t b, uint32_t c)
{
    const uint32_t x = spu_float_canonical(a), y = spu_float_canonical(b), z = spu_float_canonical(c);
    const uint32_t ex = haze_spu_exponent(x), ey = haze_spu_exponent(y);
    if (__builtin_expect(ex == 255 || ey == 255 || haze_spu_exponent(z) > 253 || ex + ey > 379, 0))
        return spu_float_madd(a, b, c);
#ifdef HAZE_SPU_FLOAT_AVX2
    if (__builtin_expect(!haze_spu_nearest(), 0)) return spu_float_madd(a, b, c);
    const __m128d p = _mm_mul_sd(haze_spu_double(x), haze_spu_double(y)), q = haze_spu_double(z);
    const __m128d s = _mm_add_sd(p, q), r = _mm_sub_sd(s, p);
    const __m128d e = _mm_add_sd(_mm_sub_sd(p, _mm_sub_sd(s, r)), _mm_sub_sd(q, r));
    uint32_t bits = haze_spu_truncate1(s);
    // The sum is already a float: an error of the other sign puts the exact
    // value just below it in magnitude.
    const uint64_t sb = (uint64_t)_mm_cvtsi128_si64(_mm_castpd_si128(s));
    const uint64_t eb = (uint64_t)_mm_cvtsi128_si64(_mm_castpd_si128(e));
    if (bits && !(sb & 0x1FFFFFFFull) && (eb << 1) && ((sb ^ eb) >> 63)) --bits;
    return spu_float_canonical(bits);
#else
    return spu_float_canonical(haze_spu_bits(_mm_fmadd_round_ss(
        haze_spu_scalar(x), haze_spu_scalar(y), haze_spu_scalar(z), HAZE_SPU_FLOAT_ROUND)));
#endif
}

// The other forms flip a sign bit first, as the lifted helpers do.
static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fs(uint32_t a, uint32_t b)
{
    return haze_spu_fa(a, b ^ HAZE_SPU_SIGN);
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fms(uint32_t a, uint32_t b, uint32_t c)
{
    return haze_spu_fma(a, b, c ^ HAZE_SPU_SIGN);
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fnms(uint32_t a, uint32_t b, uint32_t c)
{
    return haze_spu_fma(a ^ HAZE_SPU_SIGN, b, c);
}

static inline uint32_t haze_spu_frest(uint32_t a)
{
    u128 v;
    v._u32[0] = a;
    v._u32[1] = v._u32[2] = v._u32[3] = 0;
    return spu_frest(v)._u32[0];
}

// The quotient sequence the SPU compiler emits: frest, fi, then one
// correction step.
static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_divide(uint32_t n, uint32_t d)
{
    const uint32_t y = spu_fi_lane(d, haze_spu_frest(d));
    const uint32_t q = haze_spu_fm(n, y);
    return haze_spu_fma(haze_spu_fnms(q, d, n), y, q);
}

// csflt and cflts with the identity scale.
static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_csflt(uint32_t a)
{
#ifdef HAZE_SPU_FLOAT_AVX2
    return haze_spu_truncate1(_mm_cvtsi32_sd(_mm_setzero_pd(), (int)a));
#else
    return haze_spu_bits(_mm_cvt_roundsi32_ss(_mm_setzero_ps(), (int)a, HAZE_SPU_FLOAT_ROUND));
#endif
}

static inline uint32_t haze_spu_cflts(uint32_t a) { return spu_float_to_int(a, 0, 1); }

// fcmgt: magnitude comparison.
static inline int haze_spu_fcmgt(uint32_t a, uint32_t b)
{
    return (spu_float_canonical(a) & 0x7FFFFFFFu) > (spu_float_canonical(b) & 0x7FFFFFFFu);
}

// Four-lane forms.
static inline HAZE_SPU_FLOAT_TARGET __m128i haze_spu_vcanonical(__m128i x)
{
    const __m128i exponent = _mm_and_si128(x, _mm_set1_epi32(0x7F800000));
    return _mm_andnot_si128(_mm_cmpeq_epi32(exponent, _mm_setzero_si128()), x);
}

// Lanes the hardware cannot take go through the integer reference.
static __attribute__((noinline, cold)) HAZE_SPU_FLOAT_TARGET __m128i
haze_spu_vreference(__m128i fast, __m128i a, __m128i b, __m128i c, int slow, int op)
{
    uint32_t r[4], x[4], y[4], z[4];
    _mm_storeu_si128((__m128i*)r, fast);
    _mm_storeu_si128((__m128i*)x, a);
    _mm_storeu_si128((__m128i*)y, b);
    _mm_storeu_si128((__m128i*)z, c);
    for (int i = 0; i < 4; ++i)
        if (slow >> i & 1)
            r[i] = op == 0 ? spu_float_add(x[i], y[i])
                 : op == 1 ? spu_float_mul(x[i], y[i]) : spu_float_madd(x[i], y[i], z[i]);
    return _mm_loadu_si128((const __m128i*)r);
}

static inline HAZE_SPU_FLOAT_TARGET __m128i haze_spu_vfa(__m128i a, __m128i b)
{
    const __m128i x = haze_spu_vcanonical(a), y = haze_spu_vcanonical(b);
    const __m128i exponent = _mm_set1_epi32(0x7F800000), limit = _mm_set1_epi32(0x7E800000);
    const int slow = _mm_movemask_ps(_mm_castsi128_ps(_mm_or_si128(
        _mm_cmpgt_epi32(_mm_and_si128(x, exponent), limit),
        _mm_cmpgt_epi32(_mm_and_si128(y, exponent), limit))));
#ifdef HAZE_SPU_FLOAT_AVX2
    const int unordinary = haze_spu_nearest() ? slow : 15;
    const __m128 p = _mm_castsi128_ps(x), q = _mm_castsi128_ps(y);
    const __m128 s = _mm_add_ps(p, q), r = _mm_sub_ps(s, p);
    const __m128 e = _mm_add_ps(_mm_sub_ps(p, _mm_sub_ps(s, r)), _mm_sub_ps(q, r));
    const __m128i fast = haze_spu_vcanonical(haze_spu_toward_zero(_mm_castps_si128(s), _mm_castps_si128(e)));
    if (__builtin_expect(!unordinary, 1)) return fast;
    return haze_spu_vreference(fast, a, b, b, unordinary, 0);
#else
    const __m512 r = _mm512_maskz_add_round_ps(15, _mm512_castps128_ps512(_mm_castsi128_ps(x)),
        _mm512_castps128_ps512(_mm_castsi128_ps(y)), HAZE_SPU_FLOAT_ROUND);
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm512_castps512_ps128(r)));
    if (__builtin_expect(!slow, 1)) return fast;
    return haze_spu_vreference(fast, a, b, b, slow, 0);
#endif
}

static inline HAZE_SPU_FLOAT_TARGET __m128i haze_spu_vfs(__m128i a, __m128i b)
{
    return haze_spu_vfa(a, _mm_xor_si128(b, _mm_set1_epi32((int)HAZE_SPU_SIGN)));
}

static inline HAZE_SPU_FLOAT_TARGET __m128i haze_spu_vfm(__m128i a, __m128i b)
{
    const __m128i x = haze_spu_vcanonical(a), y = haze_spu_vcanonical(b);
    const __m128i mask = _mm_set1_epi32(0xFF);
    const __m128i ex = _mm_and_si128(_mm_srli_epi32(x, 23), mask);
    const __m128i ey = _mm_and_si128(_mm_srli_epi32(y, 23), mask);
    __m128i unsafe = _mm_or_si128(_mm_cmpeq_epi32(ex, mask), _mm_cmpeq_epi32(ey, mask));
    unsafe = _mm_or_si128(unsafe, _mm_cmpgt_epi32(_mm_add_epi32(ex, ey), _mm_set1_epi32(379)));
    const int slow = _mm_movemask_ps(_mm_castsi128_ps(unsafe));
#ifdef HAZE_SPU_FLOAT_AVX2
    const __m256d p = _mm256_mul_pd(_mm256_cvtps_pd(_mm_castsi128_ps(x)), _mm256_cvtps_pd(_mm_castsi128_ps(y)));
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm256_cvtpd_ps(haze_spu_truncate(p))));
#else
    const __m512 r = _mm512_maskz_mul_round_ps(15, _mm512_castps128_ps512(_mm_castsi128_ps(x)),
        _mm512_castps128_ps512(_mm_castsi128_ps(y)), HAZE_SPU_FLOAT_ROUND);
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm512_castps512_ps128(r)));
#endif
    if (__builtin_expect(!slow, 1)) return fast;
    return haze_spu_vreference(fast, a, b, b, slow, 1);
}

static inline HAZE_SPU_FLOAT_TARGET __m128i haze_spu_vfma(__m128i a, __m128i b, __m128i c)
{
    const __m128i x = haze_spu_vcanonical(a), y = haze_spu_vcanonical(b), z = haze_spu_vcanonical(c);
    const __m128i mask = _mm_set1_epi32(0xFF);
    const __m128i ex = _mm_and_si128(_mm_srli_epi32(x, 23), mask);
    const __m128i ey = _mm_and_si128(_mm_srli_epi32(y, 23), mask);
    const __m128i ez = _mm_and_si128(_mm_srli_epi32(z, 23), mask);
    __m128i unsafe = _mm_or_si128(_mm_cmpeq_epi32(ex, mask), _mm_cmpeq_epi32(ey, mask));
    unsafe = _mm_or_si128(unsafe, _mm_cmpgt_epi32(ez, _mm_set1_epi32(253)));
    unsafe = _mm_or_si128(unsafe, _mm_cmpgt_epi32(_mm_add_epi32(ex, ey), _mm_set1_epi32(379)));
    const int slow = _mm_movemask_ps(_mm_castsi128_ps(unsafe));
#ifdef HAZE_SPU_FLOAT_AVX2
    const int unordinary = haze_spu_nearest() ? slow : 15;
    const __m256d p = _mm256_mul_pd(_mm256_cvtps_pd(_mm_castsi128_ps(x)), _mm256_cvtps_pd(_mm_castsi128_ps(y)));
    const __m256d q = _mm256_cvtps_pd(_mm_castsi128_ps(z));
    const __m256d s = _mm256_add_pd(p, q), r = _mm256_sub_pd(s, p);
    const __m256d e = _mm256_add_pd(_mm256_sub_pd(p, _mm256_sub_pd(s, r)), _mm256_sub_pd(q, r));
    const __m256d t = haze_spu_truncate(s);
    const int step = _mm256_movemask_pd(_mm256_cmp_pd(t, s, _CMP_EQ_OQ)) &
        _mm256_movemask_pd(_mm256_cmp_pd(e, _mm256_setzero_pd(), _CMP_NEQ_OQ)) &
        _mm256_movemask_pd(_mm256_xor_pd(s, e));
    __m128i bits = _mm_castps_si128(_mm256_cvtpd_ps(t));
    if (__builtin_expect(step, 0)) bits = _mm_add_epi32(bits, haze_spu_lanes(step));
    const __m128i fast = haze_spu_vcanonical(bits);
    if (__builtin_expect(!unordinary, 1)) return fast;
    return haze_spu_vreference(fast, a, b, c, unordinary, 2);
#else
    const __m512 r = _mm512_maskz_fmadd_round_ps(15, _mm512_castps128_ps512(_mm_castsi128_ps(x)),
        _mm512_castps128_ps512(_mm_castsi128_ps(y)), _mm512_castps128_ps512(_mm_castsi128_ps(z)),
        HAZE_SPU_FLOAT_ROUND);
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm512_castps512_ps128(r)));
    if (__builtin_expect(!slow, 1)) return fast;
    return haze_spu_vreference(fast, a, b, c, slow, 2);
#endif
}

#endif

#endif
