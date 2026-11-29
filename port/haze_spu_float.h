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
// SPU_FLOAT_NATIVE_HOST is defined. Callers check spu_float_native_active()
// (which implies AVX-512F) before running and carry HAZE_SPU_FLOAT_TARGET.

#include "spu_helpers.h"

#ifdef SPU_FLOAT_NATIVE_HOST
#include <immintrin.h>

#define HAZE_SPU_FLOAT_TARGET __attribute__((target("avx512f")))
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

static inline uint32_t haze_spu_exponent(uint32_t bits) { return bits >> 23 & 0xFFu; }

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fa(uint32_t a, uint32_t b)
{
    const uint32_t x = spu_float_canonical(a), y = spu_float_canonical(b);
    if (__builtin_expect((x & 0x7F800000u) > 0x7E800000u || (y & 0x7F800000u) > 0x7E800000u, 0))
        return spu_float_add(a, b);
    return spu_float_canonical(haze_spu_bits(
        _mm_add_round_ss(haze_spu_scalar(x), haze_spu_scalar(y), HAZE_SPU_FLOAT_ROUND)));
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fm(uint32_t a, uint32_t b)
{
    const uint32_t x = spu_float_canonical(a), y = spu_float_canonical(b);
    const uint32_t ex = haze_spu_exponent(x), ey = haze_spu_exponent(y);
    if (__builtin_expect(ex == 255 || ey == 255 || ex + ey > 379, 0)) return spu_float_mul(a, b);
    return spu_float_canonical(haze_spu_bits(
        _mm_mul_round_ss(haze_spu_scalar(x), haze_spu_scalar(y), HAZE_SPU_FLOAT_ROUND)));
}

// fma a*b+c with one rounding.
static inline HAZE_SPU_FLOAT_TARGET uint32_t haze_spu_fma(uint32_t a, uint32_t b, uint32_t c)
{
    const uint32_t x = spu_float_canonical(a), y = spu_float_canonical(b), z = spu_float_canonical(c);
    const uint32_t ex = haze_spu_exponent(x), ey = haze_spu_exponent(y);
    if (__builtin_expect(ex == 255 || ey == 255 || haze_spu_exponent(z) > 253 || ex + ey > 379, 0))
        return spu_float_madd(a, b, c);
    return spu_float_canonical(haze_spu_bits(_mm_fmadd_round_ss(
        haze_spu_scalar(x), haze_spu_scalar(y), haze_spu_scalar(z), HAZE_SPU_FLOAT_ROUND)));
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
    return haze_spu_bits(_mm_cvt_roundsi32_ss(_mm_setzero_ps(), (int)a, HAZE_SPU_FLOAT_ROUND));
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
    const __m512 r = _mm512_maskz_add_round_ps(15, _mm512_castps128_ps512(_mm_castsi128_ps(x)),
        _mm512_castps128_ps512(_mm_castsi128_ps(y)), HAZE_SPU_FLOAT_ROUND);
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm512_castps512_ps128(r)));
    if (__builtin_expect(!slow, 1)) return fast;
    return haze_spu_vreference(fast, a, b, b, slow, 0);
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
    const __m512 r = _mm512_maskz_mul_round_ps(15, _mm512_castps128_ps512(_mm_castsi128_ps(x)),
        _mm512_castps128_ps512(_mm_castsi128_ps(y)), HAZE_SPU_FLOAT_ROUND);
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm512_castps512_ps128(r)));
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
    const __m512 r = _mm512_maskz_fmadd_round_ps(15, _mm512_castps128_ps512(_mm_castsi128_ps(x)),
        _mm512_castps128_ps512(_mm_castsi128_ps(y)), _mm512_castps128_ps512(_mm_castsi128_ps(z)),
        HAZE_SPU_FLOAT_ROUND);
    const __m128i fast = haze_spu_vcanonical(_mm_castps_si128(_mm512_castps512_ps128(r)));
    if (__builtin_expect(!slow, 1)) return fast;
    return haze_spu_vreference(fast, a, b, c, slow, 2);
}

#endif

#endif
