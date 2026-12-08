#include "haze_img32_particles.h"

// See haze_img32_particles.h. Each statement is the preferred-slot word of the
// lifted one; the comments name the lifted blocks and registers.

// r0, r2-r90 and r123.
const uint32_t haze_img32_dead[4] = { 0xFFFFFFFDu, 0xFFFFFFFFu, 0x07FFFFFFu, 0x08000000u };

#ifdef SPU_FLOAT_NATIVE_HOST
#include <string.h>

#include "haze_spu_float.h"

void spu_0031_at_00ECEC00_spu_func_00003370(spu_context* ctx);
void spu_0031_at_00ECEC00_spu_func_00003418(spu_context* ctx);
void spu_0031_at_00ECEC00_spu_func_0000DA08(spu_context* ctx);

#define ONE 0x3F800000u
#define ONE_ULP 0x3F800001u   // the Newton steps' 1.0, one ulp up
#define HALF 0x3F000000u
#define TWO 0x40000000u
#define MINUS_TWO 0xC0000000u
#define FOUR 0x40800000u
#define QUARTER 0x3E800000u
#define TWO_PI 0x40C90FDAu
#define BYTE_SCALE 0x3C010204u   // 1/255
#define SIGN 0x80000000u
#define EPSILON5 0x3727C5ACu   // 1e-5
#define EPSILON6 0x358637BDu   // 1e-6
// The exponential (0xC440): 2^k times a rational approximation.
#define LOG2_E 0x3FB8AA3Bu
#define LN2_HIGH 0xBF317216u
#define LN2_LOW 0xB3FBE8E7u
#define EXP_P1 0x3DCCBF9Eu
#define EXP_P2 0x3C085412u
#define EXP_P3 0x3EFFFFFFu
// Drag jitter: 0.8 plus up to about +-0.2 by a particle's random byte.
#define JITTER_SCALE 0x3ACE699Fu
#define JITTER_BASE 0x3F4CCCCCu

// Image constants and object fields (absolute in the translation).
#define DT 0x108B0u             // the frame's time step
#define SIZE_KEYS 0x108C4u      // base size curve: five (time, value) keys
#define SIZE_SPREAD_KEYS 0x108F0u
#define TURBULENCE 0x10BB0u     // per-axis turbulence strength
#define SPECIAL_DURATION 0x10BD0u
#define SPECIAL_BLEND 0x10BE0u
#define DURATION 0x10BE4u
#define FADE_AGE 0x10BFCu
#define BLEND 0x10C00u
#define MODE 0x10C08u           // bit 2: ease-out sizing; bit 64: spin by speed
#define PAIRING 0x10C0Cu        // 3: particles come in pairs
#define SPECIAL_COUNT 0x10CE0u
#define COLLIDE 0x10CF8u        // bit 8: collision test
#define PARTICLES 0x10D00u

typedef struct
{
    uint32_t scale, half, sign, high, low;
    uint32_t cosine[3], sine[3];
} wave_constants;

#define T HAZE_SPU_FLOAT_TARGET
static inline T uint32_t fa(uint32_t a, uint32_t b) { return haze_spu_fa(a, b); }
static inline T uint32_t fs(uint32_t a, uint32_t b) { return haze_spu_fs(a, b); }
static inline T uint32_t fm(uint32_t a, uint32_t b) { return haze_spu_fm(a, b); }
static inline T uint32_t fma_(uint32_t a, uint32_t b, uint32_t c) { return haze_spu_fma(a, b, c); }
static inline T uint32_t fms(uint32_t a, uint32_t b, uint32_t c) { return haze_spu_fms(a, b, c); }
static inline T uint32_t fnms(uint32_t a, uint32_t b, uint32_t c) { return haze_spu_fnms(a, b, c); }
#undef T
static inline int gt(uint32_t a, uint32_t b) { return spu_float_gt(a, b); }
static inline int eq(uint32_t a, uint32_t b) { return spu_float_canonical(a) == spu_float_canonical(b); }
static inline HAZE_SPU_FLOAT_TARGET uint32_t fi(uint32_t a, uint32_t estimate) { return spu_fi_lane(a, estimate); }

static inline uint32_t frsqest(uint32_t a)
{
    u128 v = spu_splat_u32(0);
    v._u32[0] = a;
    return spu_frsqest(v)._u32[0];
}

// Preferred word of rotqby(lqd(address), address): the word at address. The
// gate in haze_img32_particles keeps every address the loop uses aligned.
static inline uint32_t word(const spu_context* ctx, uint32_t address)
{
    const uint8_t* p = ctx->ls + (address & (SPU_LS_MASK & ~3u));
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
}

static inline void set_word(spu_context* ctx, uint32_t address, uint32_t value)
{
    uint8_t* p = ctx->ls + (address & (SPU_LS_MASK & ~3u));
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);  p[3] = (uint8_t)value;
}

static inline uint32_t byte(const spu_context* ctx, uint32_t address)
{
    return ctx->ls[address & SPU_LS_MASK];
}

static inline void set_byte(spu_context* ctx, uint32_t address, uint32_t value)
{
    ctx->ls[address & SPU_LS_MASK] = (uint8_t)value;
}

// csflt(xshw(xsbh(word))): a particle's signed random byte as a float.
static inline HAZE_SPU_FLOAT_TARGET uint32_t random_float(const spu_context* ctx, uint32_t address)
{
    return haze_spu_csflt((uint32_t)(int32_t)(int8_t)byte(ctx, address));
}

// fi(frsqest(x)) and one Newton step, times x: the square root.
static inline HAZE_SPU_FLOAT_TARGET uint32_t root(uint32_t x)
{
    const uint32_t y = fi(x, frsqest(x));
    const uint32_t t = fm(y, x);
    return fma_(fnms(y, t, ONE_ULP), fm(t, HALF), t);
}

// e^x for x <= 0 (0xC440, 0xC548, 0xC010): x = k ln 2 + r, a rational
// approximation of e^r, then k added to its exponent; zero below the range.
static HAZE_SPU_FLOAT_TARGET uint32_t decay(uint32_t x)
{
    const uint32_t k = haze_spu_cflts(fma_(x, LOG2_E, gt(0, x) ? (HALF | SIGN) : HALF));
    const uint32_t kf = haze_spu_csflt(k);
    const uint32_t r = fma_(kf, LN2_LOW, fma_(kf, LN2_HIGH, x));
    const uint32_t r2 = fm(r, r);
    const uint32_t even = fm(r2, EXP_P1), odd = fm(r, fma_(r2, EXP_P2, EXP_P3));
    const uint32_t d = fa(fs(even, odd), ONE);
    const uint32_t y = fi(d, haze_spu_frest(d));
    const uint32_t s = fma_(fa(even, odd), y, y);
    const uint32_t m = fma_(fnms(d, y, ONE_ULP), s, s);
    const uint32_t e = (m >> 23 & 0xFFu) + k;
    const int under = (int32_t)k < -255 || eq(m, 0) || (int32_t)e < 0;
    const int over = (int32_t)k > 255 || (int32_t)e > 255;
    const uint32_t v = under ? 0 : (m & ~0x7F800000u) | (e << 23 & 0x7F800000u);
    return over ? v | 0x7FFFFFFFu : v;
}

// sin(angle) by quadrant (0xA620, 0xC010): angle * 2/pi rounded to k, the
// remainder in two parts, then the k-th of sin, cos, -sin, -cos.
static HAZE_SPU_FLOAT_TARGET uint32_t wave(uint32_t angle, const wave_constants* c)
{
    const uint32_t scaled = fm(angle, c->scale);
    const uint32_t half = (scaled & c->sign) | (c->half & ~c->sign);
    const uint32_t k = haze_spu_cflts(fa(scaled, half));
    const uint32_t kf = haze_spu_csflt(k);
    const uint32_t x = fnms(kf, c->low, fnms(kf, c->high, angle));
    const uint32_t x2 = fm(x, x);
    const uint32_t cosine = fma_(fma_(fma_(x2, c->cosine[0], c->cosine[1]), x2, c->cosine[2]), x2, ONE);
    const uint32_t sine = fma_(fma_(fma_(x2, c->sine[0], c->sine[1]), x2, c->sine[2]), fm(x2, x), x);
    const uint32_t v = (k & 1) ? cosine : sine;
    return (k & 2) ? v ^ c->sign : v;
}

// One of the emitter's size curves at u (0x96D0): five (time, value) keys, a
// line through each neighbouring pair and the key range u falls in. Key i is
// lane i of the translation's vectors.
static HAZE_SPU_FLOAT_TARGET uint32_t curve(const spu_context* ctx, uint32_t keys, uint32_t u)
{
    uint32_t t[5], v[5], line[4], w[4];
    for (uint32_t i = 0; i < 5; ++i) {
        t[i] = word(ctx, keys + 8 * i);
        v[i] = word(ctx, keys + 8 * i + 4);
    }
    for (uint32_t i = 0; i < 4; ++i) {
        const uint32_t span = fs(t[i + 1], t[i]);
        line[i] = fma_(fm(fs(u, t[i]), fi(span, haze_spu_frest(span))), fs(v[i + 1], v[i]), v[i]);
    }
    const int a[4] = { gt(MINUS_TWO, u), gt(t[0], u), gt(t[1], u), gt(t[2], u) };
    const int b[3] = { gt(t[3], u), gt(t[4], u), gt(TWO, u) };
    const int left[4] = { a[0], a[1] && !a[0], a[2] && !a[1], a[3] && !a[2] };
    const int right[3] = { b[0] && !a[3], b[1] && !b[0], b[2] && !b[1] };
    const uint32_t left_value[4] = { v[0], v[0], line[0], line[1] };
    const uint32_t right_value[3] = { line[2], line[3], v[4] };
    for (uint32_t i = 0; i < 4; ++i)
        w[i] = fa(left[i] ? left_value[i] : 0, i < 3 && right[i] ? right_value[i] : 0);
    return fa(fa(w[0], w[2]), fa(w[3], w[1]));
}

// The lifted call sequence: link, call, drain to the link.
static void call(spu_context* ctx, void (*function)(spu_context*), uint32_t link)
{
    ctx->gpr[0] = spu_link(link);
    const int32_t image = (int32_t)ctx->image_id;
    ctx->host_depth++;
    function(ctx);
    spu_drain_call(ctx, link);
    ctx->host_depth--;
    spu_img_restore(ctx, image);
}

// r80 as 0x9A00 computes it, all four lanes: the particle's address.
static u128 particle_register(const spu_context* ctx, u128 counter)
{
    const u128 capacity_at = ctx->gpr[107];
    const u128 capacity = spu_rotqby(spu_ls_read128(ctx, capacity_at._u32[0]), capacity_at);
    const u128 index = spu_a(spu_ls_read128(ctx, ctx->gpr[1]._u32[0] + 0x15D0), counter);
    const u128 wrapped = spu_selb(spu_sf(capacity, index), index, spu_clgt(capacity, index));
    return spu_a(spu_a(spu_shli(wrapped, 3), spu_shli(wrapped, 5)), spu_ila(0x10D00));
}

// 0x3370: retire the oldest particle (advance the cursor, count down).
static void retire(spu_context* ctx, u128 counter, uint32_t link)
{
    ctx->gpr[3] = particle_register(ctx, counter);
    call(ctx, spu_0031_at_00ECEC00_spu_func_00003370, link);
}

// 0xDA08 on fesd(square), back to single precision. The translation squares
// the vector (x, y, z, 0), whose lane 2 is x^2 + z^2; fesd and frds convert
// that lane and 0xDA08's second double too, and those host conversions are
// part of the thread's floating-point status (MXCSR), which the replay
// fixtures compare.
static HAZE_SPU_FLOAT_TARGET uint32_t square_root(spu_context* ctx, uint32_t square, uint32_t x, uint32_t z,
                                                  uint32_t link)
{
    u128 v = spu_splat_u32(0);
    v._u32[0] = square;
    v._u32[2] = fma_(x, x, fma_(0, 0, fm(z, z)));
    ctx->gpr[3] = spu_fesd(v);
    call(ctx, spu_0031_at_00ECEC00_spu_func_0000DA08, link);
    // r3 holds the converted pair, as in the translation (it is dead after
    // the loop); storing it keeps both conversions and their status.
    ctx->gpr[3] = spu_frds(ctx->gpr[3]);
    return ctx->gpr[3]._u32[0];
}

static void store_quad(spu_context* ctx, uint32_t address, const u128* value)
{
    for (uint32_t i = 0; i < 4; ++i) set_word(ctx, address + 4 * i, value->_u32[i]);
}

// 0xBC40-0xC914: the emitter's forces, accumulated into a (r32, r33, r34).
static HAZE_SPU_FLOAT_TARGET void forces(spu_context* ctx, uint32_t p, uint32_t x, uint32_t y, uint32_t z,
                                         uint32_t a[3])
{
    static const wave_constants field = {
        0x3F22F983u, HALF, SIGN, 0x3FC90FD9u, 0x33A22168u,
        { 0xBAB24992u, 0x3D2AA035u, 0xBEFFFFDFu }, { 0xB94C8C6Du, 0x3C088342u, 0xBE2AAAA1u },
    };
    const uint32_t sp = ctx->gpr[1]._u32[0];
    // r70-r72, r75, r77, r78.
    const uint32_t px = word(ctx, p), py = word(ctx, p + 4), pz = word(ctx, p + 8);
    uint32_t n = 0, list = sp + 240;
    do {
        ++n;
        const uint32_t f = word(ctx, list);
        list += 4;
        const uint32_t type = byte(ctx, f + 0xC1);
        if (type == 4) {
            // 0xBE78: around an axis through a point, fading with distance
            // from the axis.
            const uint32_t dy = fs(y, word(ctx, f + 0x40)), dx = fs(x, word(ctx, f + 0x3C));
            const uint32_t dz = fs(z, word(ctx, f + 0x44));
            const uint32_t distance = root(fma_(dz, dz, fma_(dx, dx, fm(dy, dy))));
            if (gt(EPSILON5, distance)) goto constant;
            // 0xC2E8
            const uint32_t inverse = haze_spu_divide(ONE, distance);
            const uint32_t a24 = word(ctx, f + 0x24), a28 = word(ctx, f + 0x28), a2c = word(ctx, f + 0x2C);
            const uint32_t ny = fm(dy, inverse), nx = fm(dx, inverse), nz = fm(dz, inverse);
            const uint32_t along = fma_(nz, a2c, fma_(nx, a24, fm(ny, a28)));
            if (gt(EPSILON5, along & ~SIGN)) goto constant;
            uint32_t cx = fms(nz, a28, fm(ny, a2c));   // r12
            uint32_t cy = fms(nx, a2c, fm(nz, a24));   // r13
            uint32_t cz = fms(ny, a24, fm(nx, a28));   // r14
            const uint32_t length = root(fma_(cz, cz, fma_(cx, cx, fm(cy, cy))));
            if (gt(length, EPSILON6)) {
                const uint32_t s = haze_spu_divide(ONE, length);
                cz = fm(cz, s); cx = fm(cx, s); cy = fm(cy, s);
            }
            // 0xC3D8
            const uint32_t k85 = fms(cz, a24, fm(cx, a2c));
            const uint32_t k24 = fms(cy, a2c, fm(cz, a28));
            const uint32_t k11 = fms(cx, a28, fm(cy, a24));
            const uint32_t off = fma_(k11, fs(z, word(ctx, f + 0x44)),
                                      fma_(k24, dx, fm(k85, fs(y, word(ctx, f + 0x40)))));
            const uint32_t limit = word(ctx, f + 12);
            const uint32_t falloff = gt(limit, ONE) ? ONE : gt(0, limit) ? 0 : limit;
            // 0xC440
            const uint32_t weight = fma_(falloff, fs(decay((off & ~SIGN) ^ SIGN), ONE), ONE);
            a[2] = fma_(cz, fm(weight, word(ctx, f + 8)), a[2]);
            a[0] = fma_(cx, fm(weight, word(ctx, f)), a[0]);
            a[1] = fma_(cy, fm(weight, word(ctx, f + 4)), a[1]);
            continue;
        constant:
            // 0xBF38
            a[0] = fma_(fm(word(ctx, f), ONE), 0, a[0]);
            a[1] = fma_(fm(word(ctx, f + 4), ONE), ONE, a[1]);
            a[2] = fma_(fm(word(ctx, f + 8), ONE), 0, a[2]);
        } else if (type == 5) {
            // 0xBF80: a wave field, fading with distance from a point.
            const uint32_t dy = fs(py, word(ctx, f + 0x40)), dx = fs(px, word(ctx, f + 0x3C));
            const uint32_t dz = fs(pz, word(ctx, f + 0x44));
            const uint32_t limit = word(ctx, f + 12);
            const uint32_t distance = root(fma_(dz, dz, fma_(dx, dx, fm(dy, dy)))) & ~SIGN;
            const uint32_t falloff = gt(limit, ONE) ? ONE : gt(0, limit) ? 0 : limit;
            // 0xC010
            const uint32_t e = decay(distance ^ SIGN);
            const uint32_t wy = wave(fm(fm(word(ctx, f + 0x14), TWO_PI),
                                        fma_(random_float(ctx, p + 0x21), BYTE_SCALE, y)), &field);
            const uint32_t wx = wave(fm(fm(word(ctx, f + 0x10), TWO_PI),
                                        fma_(random_float(ctx, p + 0x20), BYTE_SCALE, x)), &field);
            const uint32_t wz = wave(fm(fm(word(ctx, f + 0x18), TWO_PI),
                                        fma_(random_float(ctx, p + 0x22), BYTE_SCALE, z)), &field);
            const uint32_t magnitude = root(fma_(wz, wz, fma_(wx, wx, fm(wy, wy))));
            const uint32_t weight = fma_(falloff, fs(e, ONE), ONE);
            uint32_t ux = wx, uy = wy, uz = wz;
            if (gt(magnitude, EPSILON6)) {
                const uint32_t s = haze_spu_divide(ONE, magnitude);
                uz = fm(wz, s); ux = fm(wx, s); uy = fm(wy, s);
            }
            // 0xC2A0
            a[0] = fma_(ux, fm(weight, word(ctx, f)), a[0]);
            a[1] = fma_(uy, fm(weight, word(ctx, f + 4)), a[1]);
            a[2] = fma_(uz, fm(weight, word(ctx, f + 8)), a[2]);
        } else if (type == 1) {
            // 0xBD80: towards a point, fading with distance.
            uint32_t dy = fs(word(ctx, f + 0x40), y), dx = fs(word(ctx, f + 0x3C), x);
            uint32_t dz = fs(word(ctx, f + 0x44), z);
            const uint32_t distance = root(fma_(dz, dz, fma_(dx, dx, fm(dy, dy))));
            uint32_t pull;   // r7
            if (gt(EPSILON5, distance)) {
                pull = ONE; dx = 0; dy = ONE; dz = 0;
            } else {
                // 0xC528, 0xC548
                const uint32_t limit = word(ctx, f + 12);
                const uint32_t falloff = gt(limit, ONE) ? ONE : gt(0, limit) ? 0 : limit;
                pull = haze_spu_divide(fma_(falloff, fs(decay(distance ^ SIGN), ONE), ONE), distance);
            }
            // 0xBE28
            a[0] = fma_(dx, fm(pull, word(ctx, f)), a[0]);
            a[1] = fma_(dy, fm(pull, word(ctx, f + 4)), a[1]);
            a[2] = fma_(dz, fm(pull, word(ctx, f + 8)), a[2]);
        }
        // 0xBE6C
    } while (word(ctx, sp + 0x1610) > n);
}

// r96-r103 as the last bounds step (0x96D0) leaves them: the size curves'
// keys gathered by lane, with the shuffle patterns the gate checked.
static void curve_registers(spu_context* ctx)
{
    u128* r = ctx->gpr;
    const u128 m91 = r[91], m92 = r[92], m93 = r[93], m106 = r[106];
    const u128 a47 = spu_ls_read128(ctx, 0x108F0), a37 = spu_ls_read128(ctx, 0x108C0);
    const u128 a44 = spu_ls_read128(ctx, 0x10900), a85 = spu_ls_read128(ctx, 0x108D0);
    const u128 a52 = spu_ls_read128(ctx, 0x10910), a64 = spu_ls_read128(ctx, 0x108E0);
    const u128 a50 = spu_shufb(a47, r[97], m91);
    const u128 a30 = spu_rotqbyi(a47, 8);
    const u128 a46 = spu_rotqbyi(a37, 4);
    const u128 a79 = spu_rotqbyi(a37, 12);
    const u128 a81 = spu_rotqbyi(a44, 8);
    const u128 a27 = spu_shufb(a30, a50, m92);
    const u128 a82 = spu_rotqbyi(a85, 4);
    const u128 a21 = spu_shufb(a46, r[101], m91);
    u128 n97 = spu_shufb(a44, a27, m93);
    const u128 a49 = spu_rotqbyi(a47, 4);
    const u128 a88 = spu_rotqbyi(a85, 12);
    const u128 a84 = spu_shufb(a79, a21, m92);
    n97 = spu_shufb(a81, n97, m106);
    const u128 a123 = spu_rotqbyi(a64, 4);
    const u128 a86 = spu_shufb(a49, r[96], m91);
    u128 n101 = spu_shufb(a82, a84, m93);
    const u128 a14 = spu_rotqbyi(a47, 12);
    n101 = spu_shufb(a88, n101, m106);
    const u128 a48 = spu_rotqbyi(a37, 8);
    const u128 a19 = spu_shufb(a14, a86, m92);
    const u128 a29 = spu_rotqbyi(a44, 4);
    const u128 a36 = spu_shufb(a48, r[100], m91);
    const u128 a12 = spu_rotqbyi(a44, 12);
    u128 n96 = spu_shufb(a29, a19, m93);
    const u128 a74 = spu_shufb(a85, a36, m92);
    const u128 a57 = spu_rotqbyi(a85, 8);
    const u128 a72 = spu_shufb(a81, r[99], m91);
    n96 = spu_shufb(a12, n96, m106);
    const u128 a69 = spu_ilhu(0xC000);
    const u128 a77 = spu_shufb(a69, r[98], m91);
    u128 n100 = spu_shufb(a57, a74, m93);
    const u128 a45 = spu_shufb(a47, a77, m92);
    const u128 a65 = spu_shufb(a52, a72, m92);
    n100 = spu_shufb(a64, n100, m106);
    const u128 a61 = spu_shufb(a69, r[102], m91);
    const u128 a59 = spu_shufb(a88, r[103], m91);
    const u128 a32 = spu_ilhu(0x4000);
    u128 n98 = spu_shufb(a30, a45, m93);
    u128 n99 = spu_shufb(a32, a65, m93);
    const u128 a34 = spu_shufb(a46, a61, m92);
    const u128 a33 = spu_shufb(a123, a59, m92);
    n98 = spu_shufb(a44, n98, m106);
    n99 = spu_shufb(a32, n99, m106);
    u128 n102 = spu_shufb(a79, a34, m93);
    u128 n103 = spu_shufb(a32, a33, m93);
    n102 = spu_shufb(a82, n102, m106);
    n103 = spu_shufb(a32, n103, m106);
    r[96] = n96; r[97] = n97; r[98] = n98; r[99] = n99;
    r[100] = n100; r[101] = n101; r[102] = n102; r[103] = n103;
}

static int same(u128 a, u128 b) { return !memcmp(&a, &b, sizeof a); }

static u128 words(uint32_t a, uint32_t b, uint32_t c, uint32_t d)
{
    u128 v;
    v._u32[0] = a; v._u32[1] = b; v._u32[2] = c; v._u32[3] = d;
    return v;
}

// The shuffle patterns the decode above assumes: cwd(r1, 0/4/8/12) in
// r91-r93/r106, the word splat in r105, "next key" in r117, zero in r118,
// and the selection patterns 0x96D0 loads from 0xF300-0xF330.
static int supported(const spu_context* ctx)
{
    const uint32_t sp = ctx->gpr[1]._u32[0];
    if (ctx->image_id != 32 || (sp & 15) || sp < HAZE_IMG32_PARTICLES_STACK || sp > SPU_LS_SIZE - 0x1670)
        return 0;
    const u128* r = ctx->gpr;
    if (!same(r[91], spu_cwd(r[1], 0)) || !same(r[92], spu_cwd(r[1], 4)) ||
        !same(r[93], spu_cwd(r[1], 8)) || !same(r[106], spu_cwd(r[1], 12)) ||
        !same(r[105], spu_ila(0x10203)) || !same(r[118], spu_splat_u32(0)) ||
        !same(r[117], words(0x04050607u, 0x08090A0Bu, 0x0C0D0E0Fu, 0x10111213u)))
        return 0;
    static const uint32_t patterns[16] = {
        0x80808080u, 0x00010203u, 0x04050607u, 0x08090A0Bu,
        0x0C0D0E0Fu, 0x10111213u, 0x14151617u, 0xC0C0C0C0u,
        0x08090A0Bu, 0x0C0D0E0Fu, 0x10111213u, 0x80808080u,
        0x00010203u, 0x04050607u, 0x10111213u, 0x14151617u,
    };
    for (uint32_t i = 0; i < 16; ++i)
        if (word(ctx, 0xF300 + 4 * i) != patterns[i]) return 0;
    // The object pointers (bounds, lifetimes, capacity, turbulence, motion).
    if ((r[83]._u32[0] | r[104]._u32[0] | r[107]._u32[0] | r[109]._u32[0] | r[116]._u32[0]) & 3) return 0;
    if (r[89]._u32[0] >= word(ctx, sp + 0x15C0)) return 0;
    const uint32_t count = word(ctx, sp + 0x1610);
    if (count > 256) return 0;
    for (uint32_t i = 0; i < count; ++i)
        if (word(ctx, sp + 240 + 4 * i) & 3) return 0;
    return 1;
}

static HAZE_SPU_FLOAT_TARGET int particles(spu_context* ctx)
{
    const uint32_t sp = ctx->gpr[1]._u32[0];
    const uint32_t scale = ctx->gpr[108]._u32[0], retire_age = ctx->gpr[114]._u32[0];
    const uint32_t bounds = ctx->gpr[83]._u32[0], lifetime = ctx->gpr[104]._u32[0];
    const uint32_t turbulence = ctx->gpr[109]._u32[0], motion = ctx->gpr[116]._u32[0];
    const wave_constants field = {
        ctx->gpr[124]._u32[0], ctx->gpr[125]._u32[0], ctx->gpr[126]._u32[0], ctx->gpr[127]._u32[0],
        word(ctx, sp + 0x1550),
        { word(ctx, sp + 0x1560), word(ctx, sp + 0x1570), word(ctx, sp + 0x15A0) },
        { word(ctx, sp + 0x1580), word(ctx, sp + 0x1590), word(ctx, sp + 0x15B0) },
    };
    u128 counter = ctx->gpr[89];
    int sized = 0;
    for (;;) {
        // 0x9A00
        const uint32_t i = counter._u32[0];
        const uint32_t capacity = word(ctx, ctx->gpr[107]._u32[0]);
        uint32_t index = word(ctx, sp + 0x15D0) + i;
        if (!(capacity > index)) index -= capacity;
        const uint32_t p = PARTICLES + index * 40;
        int update = 1, age_on_skip = 1;   // r7, r9
        uint32_t x, y, z;                  // r43, r41, r42
        const uint32_t age = word(ctx, p + 0x1C);
        if (gt(age, 0)) {
            const uint32_t next = fa(age, word(ctx, DT));
            const uint32_t flags = byte(ctx, p + 0x24);
            const uint32_t special = flags & 4;
            const uint32_t spread = random_float(ctx, p + 0x20);
            const uint32_t life = special
                ? fma_(fm(word(ctx, lifetime - 256), scale), spread, word(ctx, lifetime - 260))
                : fma_(fm(word(ctx, lifetime - 236), scale), spread, word(ctx, lifetime - 240));
            // 0x9AB8: past its lifetime, stop updating; mark it once.
            if (gt(next, life)) {
                update = 0;
                if (!(flags & 1)) {
                    uint32_t kept = flags;
                    if (special) {
                        kept = flags & ~4u;
                        set_byte(ctx, p + 0x24, kept);
                        set_word(ctx, SPECIAL_COUNT, word(ctx, SPECIAL_COUNT) - 1);
                    }
                    set_byte(ctx, p + 0x24, kept | 1);
                }
            }
            // 0x9B2C: past the emitter's last lifetime, retire it.
            if (gt(next, retire_age)) {
                retire(ctx, counter, 0x9F20);
                update = 0;
                age_on_skip = 0;
                store_quad(ctx, sp + 0x15E0, &counter);
            }
        }
        // 0x9B38: the second of a pair follows the first.
        if (word(ctx, PAIRING) == 3 && (i & 1)) {
            if (i - 1 == word(ctx, sp + 0x15E0)) {
                retire(ctx, counter, 0xAC38);
                store_quad(ctx, sp + 0x15E0, &counter);
                age_on_skip = 0;
                goto age;
            }
            if (gt(word(ctx, FADE_AGE), word(ctx, p + 0x1C))) {
                const uint32_t flags = byte(ctx, p + 0x24);
                if (flags & 8) {
                    set_byte(ctx, p + 0x24, flags & ~8u);
                    age_on_skip = 0;
                }
                goto age;
            }
        }
        if (!update) goto age;
        {
            // 0x9598: a newborn particle (flag 8) is only sized this frame.
            const uint32_t flags = byte(ctx, p + 0x24);
            if (flags & 8) {
                set_byte(ctx, p + 0x24, flags & ~8u);
                x = word(ctx, p); y = word(ctx, p + 4); z = word(ctx, p + 8);
                goto size;
            }
            // 0x9F30-0xA380: the blend between gravity and the forces.
            const uint32_t blend_at = (flags & 4) ? SPECIAL_BLEND : BLEND;
            uint32_t blend = word(ctx, blend_at);
            if (gt(ONE, blend) && gt(0, blend)) blend = 0;
            else if (!gt(ONE, blend)) blend = ONE;
            uint32_t spin = TWO_PI;   // r82
            if (word(ctx, MODE) & 64) {
                // 0xA3E0: slow particles spin less.
                const uint32_t vx = word(ctx, p + 12), vy = word(ctx, p + 16), vz = word(ctx, p + 20);
                const uint32_t square = fma_(vz, vz, fma_(vy, vy, fm(vx, vx)));
                if (gt(QUARTER, square)) {
                    const uint32_t speed = square_root(ctx, square, vx, vz, 0xA450);
                    spin = 0;
                    if (!gt(QUARTER, speed)) spin = fm(fm(fs(speed, QUARTER), FOUR), word(ctx, sp + 0x1660));
                }
            }
            const uint32_t dt = word(ctx, DT);
            uint32_t vx, vy, vz;   // r30, r35, r31
            if (word(ctx, COLLIDE) & 8) {
                // 0xA490: move through 0x3418's collision test.
                set_word(ctx, sp + 0xD0, fma_(dt, word(ctx, p + 12), word(ctx, p)));
                set_word(ctx, sp + 0xD4, fma_(dt, word(ctx, p + 16), word(ctx, p + 4)));
                set_word(ctx, sp + 0xD8, fma_(dt, word(ctx, p + 20), word(ctx, p + 8)));
                const u128 collide = spu_splat_u32(COLLIDE);
                ctx->gpr[3] = spu_ai(ctx->gpr[1], 208);
                ctx->gpr[4] = particle_register(ctx, counter);
                ctx->gpr[5] = spu_ai(collide, -136);
                ctx->gpr[6] = spu_rotqby(spu_ls_read128(ctx, COLLIDE - 124), spu_ai(collide, -124));
                ctx->gpr[7] = spu_ai(ctx->gpr[1], 224);
                ctx->gpr[8] = spu_il(0);
                ctx->gpr[9] = spu_il(0);
                call(ctx, spu_0031_at_00ECEC00_spu_func_00003418, 0xA544);
                if (!(ctx->gpr[3]._u32[0] & 0xFF)) {
                    // 0xABB4: no hit, take the moved position.
                    set_word(ctx, p, word(ctx, sp + 0xD0));
                    set_word(ctx, p + 4, word(ctx, sp + 0xD4));
                    set_word(ctx, p + 8, word(ctx, sp + 0xD8));
                    vy = word(ctx, p + 16);
                } else {
                    // A hit: stop at the contact point.
                    set_word(ctx, p, word(ctx, sp + 0xE0));
                    set_word(ctx, p + 4, word(ctx, sp + 0xE4));
                    set_word(ctx, p + 8, word(ctx, sp + 0xE8));
                    set_word(ctx, p + 20, 0);
                    set_word(ctx, p + 16, 0);
                    set_word(ctx, p + 12, 0);
                    vy = 0;
                }
            } else {
                // 0x9FD0: move.
                vx = word(ctx, p + 12); vy = word(ctx, p + 16); vz = word(ctx, p + 20);
                set_word(ctx, p, fma_(dt, vx, word(ctx, p)));
                set_word(ctx, p + 4, fma_(dt, vy, word(ctx, p + 4)));
                set_word(ctx, p + 8, fma_(dt, vz, word(ctx, p + 8)));
            }
            // 0xA058: gravity, spin and drag.
            vy = fnms(blend, fm(dt, word(ctx, motion)), vy);
            set_word(ctx, p + 16, vy);
            const uint32_t rate = fma_(fm(word(ctx, motion + 0x30), scale), random_float(ctx, p + 0x21),
                                       word(ctx, motion + 0x2C));
            set_word(ctx, p + 24, fma_(fm(spin, dt), rate, word(ctx, p + 24)));
            const uint32_t drag = word(ctx, motion + 4);
            vx = word(ctx, p + 12);
            vz = word(ctx, p + 20);
            if (gt(drag, 0)) {
                const uint32_t square = fma_(vz, vz, fma_(vy, vy, fm(vx, vx)));
                if (gt(square, 0)) {
                    const uint32_t jitter = fma_(random_float(ctx, p + 0x22), JITTER_SCALE, JITTER_BASE);
                    const uint32_t speed = square_root(ctx, square, vx, vz, 0xA180);
                    uint32_t kept = fnms(fm(fm(dt, drag), jitter), fm(speed, speed), speed);
                    if (gt(0, kept)) kept = 0;
                    const uint32_t s = haze_spu_divide(kept, speed);
                    vx = fm(word(ctx, p + 12), s);
                    set_word(ctx, p + 12, vx);
                    vy = fm(word(ctx, p + 16), s);
                    set_word(ctx, p + 16, vy);
                    vz = fm(word(ctx, p + 20), s);
                    set_word(ctx, p + 20, vz);
                }
            }
            // 0xA228: turbulence.
            x = word(ctx, p); y = word(ctx, p + 4); z = word(ctx, p + 8);
            if (!eq(word(ctx, TURBULENCE), 0) || !eq(word(ctx, TURBULENCE + 4), 0) ||
                !eq(word(ctx, TURBULENCE + 8), 0)) {
                // 0xA620: a wave field over position, normalized, scaled
                // per axis.
                const uint32_t tau = word(ctx, sp + 0x1660);
                const uint32_t wx = wave(fm(fm(word(ctx, turbulence), tau),
                                            fma_(random_float(ctx, p + 0x20), scale, x)), &field);
                const uint32_t wy = wave(fm(fm(word(ctx, turbulence + 4), tau),
                                            fma_(random_float(ctx, p + 0x21), scale, y)), &field);
                const uint32_t wz = wave(fm(fm(word(ctx, turbulence + 8), tau),
                                            fma_(random_float(ctx, p + 0x22), scale, z)), &field);
                const uint32_t square = fma_(wz, wz, fma_(wy, wy, fm(wx, wx)));
                const uint32_t e = fi(square, frsqest(square));
                const uint32_t inverse = fma_(fnms(e, fm(e, square), ONE_ULP), fm(e, field.half), e);
                vx = fma_(fm(wx, inverse), fm(dt, word(ctx, turbulence - 12)), vx);
                vy = fma_(fm(wy, inverse), fm(dt, word(ctx, turbulence - 8)), vy);
                vz = fma_(fm(wz, inverse), fm(dt, word(ctx, turbulence - 4)), vz);
                set_word(ctx, p + 12, vx);
                set_word(ctx, p + 16, vy);
                set_word(ctx, p + 20, vz);
            }
            // 0xA2B8
            uint32_t a[3] = { ctx->gpr[111]._u32[0], ctx->gpr[112]._u32[0], ctx->gpr[113]._u32[0] };
            if (word(ctx, sp + 0x1610)) forces(ctx, p, x, y, z, a);
            // 0xA2D0: the forces' share of the step, then age.
            const uint32_t share = fm(fs(ONE, blend), dt);
            set_word(ctx, p + 12, fma_(a[0], share, vx));
            set_word(ctx, p + 16, fma_(a[1], share, vy));
            set_word(ctx, p + 20, fma_(a[2], share, vz));
            set_word(ctx, p + 0x1C, fa(word(ctx, p + 0x1C), dt));
        }
    size: {
            // 0x9630: life fraction u, eased out when MODE bit 2 is set.
            const uint32_t at = (byte(ctx, p + 0x24) & 4) ? SPECIAL_DURATION : DURATION;
            const uint32_t spread = random_float(ctx, p + 0x20);
            const uint32_t duration = fma_(fm(word(ctx, at + 4), scale), spread, word(ctx, at));
            uint32_t u = 0;
            if (gt(duration, 0)) {
                u = haze_spu_divide(word(ctx, p + 0x1C), duration);
                if (!gt(ONE, u)) u = ONE;
                else if (gt(0, u)) { u = 0; goto bounds; }
                else if (!gt(u, 0)) goto bounds;
                if (word(ctx, MODE) & 2) {
                    const uint32_t v = fs(ONE, u);
                    u = fnms(v, fm(v, v), ONE);
                }
            }
        bounds:;
            // 0x96D0: grow the emitter's bounds by the particle's size.
            const uint32_t size = fma_(fm(curve(ctx, SIZE_SPREAD_KEYS, u), scale), spread,
                                       curve(ctx, SIZE_KEYS, u));
            const uint32_t low[3] = { fs(x, size), fs(y, size), fs(z, size) };
            const uint32_t high[3] = { fa(size, x), fa(size, y), fa(size, z) };
            for (uint32_t k = 0; k < 3; ++k) {
                const uint32_t m = word(ctx, bounds + 4 * k);
                set_word(ctx, bounds + 4 * k, gt(m, low[k]) ? low[k] : m);
            }
            for (uint32_t k = 0; k < 3; ++k) {
                const uint32_t m = word(ctx, bounds + 12 + 4 * k);
                set_word(ctx, bounds + 12 + 4 * k, gt(high[k], m) ? high[k] : m);
            }
            sized = 1;
            goto next;
        }
    age:
        // 0x9B80
        if (age_on_skip) set_word(ctx, p + 0x1C, fa(word(ctx, p + 0x1C), word(ctx, DT)));
    next:
        // 0x99F0
        for (uint32_t k = 0; k < 4; ++k) counter._u32[k] += 1;
        if (counter._u32[0] == word(ctx, sp + 0x15C0)) break;
    }
    if (sized) curve_registers(ctx);
    return 1;
}

int haze_img32_particles(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img32_particles_avx2(ctx));
    if (!haze_spu_float_ready() || !supported(ctx)) return 0;
    return particles(ctx);
}
#else
int haze_img32_particles(spu_context* ctx)
{
    (void)ctx;
    return 0;
}
#endif
