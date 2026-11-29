#include "haze_img40_native.h"

// See haze_img40_native.h. The labels follow the translated functions of
// the region; each statement is the preferred-slot word of the lifted one.

static inline const uint8_t* quad(const spu_context* ctx, uint32_t address)
{
    return ctx->ls + (address & (SPU_LS_MASK & ~0xFu));
}

// Preferred word of rotqby(lqd(address), rotate).
static inline uint32_t load_rotated(const spu_context* ctx, uint32_t address, uint32_t rotate)
{
    const uint8_t* q = quad(ctx, address);
    rotate &= 15;
    return (uint32_t)q[rotate] << 24 | (uint32_t)q[(rotate + 1) & 15] << 16 |
           (uint32_t)q[(rotate + 2) & 15] << 8 | q[(rotate + 3) & 15];
}

// stqd(shufb(value, lqd(address), cwd(slot, 0)), address).
static inline void store_word(spu_context* ctx, uint32_t address, uint32_t slot, uint32_t value)
{
    uint8_t* p = (uint8_t*)quad(ctx, address) + (slot & 0xC);
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);  p[3] = (uint8_t)value;
}

int haze_img40_edge_search(spu_context* ctx)
{
    const uint32_t r19 = ctx->gpr[19]._u32[0], r20 = ctx->gpr[20]._u32[0], r30 = ctx->gpr[30]._u32[0];
    uint32_t r21 = ctx->gpr[21]._u32[0], r22 = ctx->gpr[22]._u32[0], r25 = ctx->gpr[25]._u32[0];
    uint32_t r15 = ctx->gpr[15]._u32[0], r18 = ctx->gpr[18]._u32[0];
    uint32_t r4, r5, r6, r7, r9, r10, r11, r12, r13, r14, r16, r17, r23, r24, r26;
    uint32_t found = 0;

L_64D8:
    r26 = r22 + 4;
    r24 = load_rotated(ctx, r22, r22);
    r16 = r24 << 2;
    if (load_rotated(ctx, r25, r25) != 0) goto L_669C;
    r11 = load_rotated(ctx, r26 + r16 - 4, r26 + r16 - 4);
    if (!((int32_t)r24 > 0)) goto L_669C;
    r23 = 1;
L_6528:
    r17 = r18;
    r6 = r30;
    r13 = 0;
    r10 = load_rotated(ctx, (r23 << 2) + r22, (r23 << 2) + r22);
L_6548:
    r12 = load_rotated(ctx, r6, r6);
    r7 = r6 + 4;
    if (r13 == r21) goto L_66B4;
    if (load_rotated(ctx, (r13 << 2) + r19, (r13 << 2) + r19) == 0) goto L_66B4;
    r14 = r16 + r7;
    {
        const uint32_t last = load_rotated(ctx, r14 - 4, r14 - 4);
        if (!((int32_t)r12 > 0)) goto L_6670;
        r5 = load_rotated(ctx, r6 + 4, r7);
        if (last == r11 && r5 == r10) goto L_66C8;
        r4 = r6;
        r9 = 0;
        if (!(r10 == last && r5 == r11)) goto L_664C;
        goto L_66C8;
    }
L_664C:
    r9 += 1;
    {
        const uint32_t was_first = r5 == r10, was_second = r5 == r11;
        r6 = r4 + 8;
        if (r12 == r9) goto L_6670;
        r5 = load_rotated(ctx, r4 + 8, r6);
        r4 += 4;
        if (r5 == r10 && was_second) goto L_66C8;
        if (was_first && r5 == r11) goto L_66C8;
        goto L_664C;
    }
L_6670:
    if (r17 != r18) goto L_6688;
    r6 = r14;
L_667C:
    r13 += 1;
    if (r20 != r13) goto L_6548;
L_6688:
    r23 += 1;
    r11 = r10;
    r17 = r24 + 1;
    if (r17 != r23) goto L_6528;
L_669C:
    r21 += 1;
    r25 += 4;
    if (r20 == r21) goto done;
    r22 = r26 + r16;
    goto L_64D8;
L_66B4:
    if (r17 != r18) goto L_6688;
    r6 = r7 + r16;
    goto L_667C;
L_66C8:
    r6 = r18 + 1;
    if (r6 > 50u) {
        // clgti leaves a lane mask in r18 (no longer read on this exit).
        for (int i = 0; i < 4; ++i)
            ctx->gpr[18]._u32[i] = ctx->gpr[18]._u32[i] + found + 1 > 50u ? 0xFFFFFFFFu : 0u;
        return HAZE_IMG40_EDGES_FULL;
    }
    r18 = r6;
    ++found;
    store_word(ctx, r15 + 0x2D0, r15, r11);
    store_word(ctx, r15 + 0x2D4, r15 + 4, r10);
    r15 += 8;
    goto L_6670;

done:
    // r18 is the only register the exit reads; each recorded pair added 1 to
    // every lane.
    for (int i = 0; i < 4; ++i) ctx->gpr[18]._u32[i] += found;
    return HAZE_IMG40_EDGES_DONE;
}

#ifdef SPU_FLOAT_NATIVE_HOST
#include "haze_spu_float.h"
#include "haze_spu_region.h"
#include <stdatomic.h>
#include <stdio.h>

#define FACE_POINTS 48
#define ONE 0x3F800000u
#define MINUS_ONE 0xBF800000u
#define EPSILON 0x3727C5ACu       // 1e-5
#define MINUS_EPSILON 0xB727C5ACu
#define FAR_DEPTH 0x7F7FFF8Bu

typedef struct { uint32_t x, y, z; } face_point;
// 0x4268's edge record: x, dx/dy, first row, rows, depth, depth step.
typedef struct { uint32_t x, dxdy; int32_t y, rows; uint32_t z, dz; } face_edge;

static inline HAZE_SPU_FLOAT_TARGET __m128i load_quad(const spu_context* ctx, uint32_t address)
{
    const __m128i swap = _mm_setr_epi8(3, 2, 1, 0, 7, 6, 5, 4, 11, 10, 9, 8, 15, 14, 13, 12);
    return _mm_shuffle_epi8(_mm_loadu_si128((const __m128i*)quad(ctx, address)), swap);
}

static inline HAZE_SPU_FLOAT_TARGET uint32_t lane(__m128i v, int i)
{
    switch (i) {
    case 0: return (uint32_t)_mm_cvtsi128_si32(v);
    case 1: return (uint32_t)_mm_extract_epi32(v, 1);
    case 2: return (uint32_t)_mm_extract_epi32(v, 2);
    default: return (uint32_t)_mm_extract_epi32(v, 3);
    }
}

// The clip loops classify a vertex by lane `axis` times the plane's sign
// (fm, then fcgt against w).
static inline HAZE_SPU_FLOAT_TARGET int outside(__m128i v, int axis, uint32_t sign)
{
    return spu_float_gt(haze_spu_fm(lane(v, axis), sign), lane(v, 3));
}

// One Sutherland-Hodgman pass (0x3AB8, 0x3C18, 0x3D78, 0x3EE8, 0x4050):
// walk the edges from the last vertex, emitting the crossing point when the
// two ends classify differently and then the vertex itself when inside.
// With out NULL it only counts.
static HAZE_SPU_FLOAT_TARGET int clip(const __m128i* in, int count, __m128i* out, int axis, uint32_t sign)
{
    int emitted = 0;
    __m128i previous = in[count - 1];
    int previous_out = outside(previous, axis, sign);
    for (int i = 0; i < count; ++i) {
        const __m128i current = in[i];
        const int current_out = outside(current, axis, sign);
        if (current_out != previous_out) {
            if (out) {
                const __m128i d = haze_spu_vfs(current, previous);
                const uint32_t denominator = haze_spu_fnms(lane(d, 3), sign, lane(d, axis));
                uint32_t t = 0;
                if (spu_float_gt(MINUS_EPSILON, denominator) || spu_float_gt(denominator, EPSILON))
                    t = haze_spu_divide(haze_spu_fms(lane(previous, 3), sign, lane(previous, axis)),
                                        denominator);
                out[emitted] = haze_spu_vfma(d, _mm_set1_epi32((int)t), previous);
            }
            ++emitted;
        }
        if (!current_out) {
            if (out) out[emitted] = current;
            ++emitted;
        }
        previous = current;
        previous_out = current_out;
    }
    return emitted;
}

// 0x39A0: transform the face's vertices by the matrix (implicit w of 1),
// clip against x <= w, -x <= w, y <= w, -y <= w and z <= w, then project.
// The translation projects and returns the fourth pass's polygon: the fifth
// pass's output only decides whether anything is left.
static HAZE_SPU_FLOAT_TARGET int face_points(const spu_context* ctx, uint32_t matrix, uint32_t vertices,
                                            uint32_t indices, int32_t count, face_point* points)
{
    if (count <= 2) return 0;
    __m128i a[FACE_POINTS], b[FACE_POINTS];
    const __m128i m0 = load_quad(ctx, matrix), m1 = load_quad(ctx, matrix + 0x10);
    const __m128i m2 = load_quad(ctx, matrix + 0x20), m3 = load_quad(ctx, matrix + 0x30);
    for (int32_t i = 0; i < count; ++i) {
        const uint32_t at = indices + 4 * (uint32_t)i;
        const __m128i v = load_quad(ctx, (load_rotated(ctx, at, at) << 4) + vertices);
        const __m128i x = haze_spu_vfm(m0, _mm_shuffle_epi32(v, 0x00));
        a[i] = haze_spu_vfa(haze_spu_vfma(m2, _mm_shuffle_epi32(v, 0xAA), x),
                            haze_spu_vfma(m1, _mm_shuffle_epi32(v, 0x55), m3));
    }
    int n = clip(a, count, b, 0, ONE);
    if (n <= 2) return 0;
    n = clip(b, n, a, 0, MINUS_ONE);
    if (n <= 2) return 0;
    n = clip(a, n, b, 1, ONE);
    if (n <= 2) return 0;
    n = clip(b, n, a, 1, MINUS_ONE);
    if (n <= 2 || clip(a, n, NULL, 2, ONE) <= 2) return 0;
    // 0x41B0: x/w and -y/w (0 when w is within 1e-5 of 0), and w/z for depth.
    for (int i = 0; i < n; ++i) {
        const uint32_t x = lane(a[i], 0), y = lane(a[i], 1), z = lane(a[i], 2), w = lane(a[i], 3);
        uint32_t inverse = 0;
        if (spu_float_gt(w, EPSILON) || spu_float_gt(MINUS_EPSILON, w)) inverse = haze_spu_divide(ONE, w);
        points[i].x = haze_spu_fm(inverse, x);
        points[i].y = haze_spu_fm(inverse, y ^ HAZE_SPU_SIGN);
        points[i].z = spu_float_gt(EPSILON, z) ? FAR_DEPTH : haze_spu_divide(w, z);
    }
    return n;
}

// 0x4518's pixel snap: scale [-1, 1] by half the buffer width, round toward
// zero at 1/16 pixel.
static inline HAZE_SPU_FLOAT_TARGET uint32_t snap(uint32_t c, uint32_t half)
{
    const uint32_t fixed = haze_spu_cflts(haze_spu_fm(haze_spu_fma(half, c, half), 0x41800000u));
    return haze_spu_fm(haze_spu_csflt(fixed), 0x3D800000u);
}

// 0x4268: an edge from a to b. The first row is floor(a.y), or ceil(a.y)
// when `ceiling`; the row count runs to ceil(b.y).
static HAZE_SPU_FLOAT_TARGET face_edge edge(const face_point* a, const face_point* b, int ceiling,
                                            uint32_t dzdx, uint32_t dzdy)
{
    face_edge e;
    const uint32_t ya = a->y, ta = haze_spu_cflts(ya);
    const int small_a = haze_spu_fcmgt(0x4B000000u, ya);
    const uint32_t whole = small_a ? haze_spu_csflt(ta) : ya;
    uint32_t start;
    if (ceiling) {
        const uint32_t next = small_a ? haze_spu_csflt(ta + 1) : ya;
        start = spu_float_gt(ya, whole) ? next : whole;
    } else {
        const uint32_t next = small_a ? haze_spu_csflt(ta - 1) : ya;
        start = spu_float_gt(whole, ya) ? next : whole;
    }
    e.y = (int32_t)haze_spu_cflts(start);
    const uint32_t yb = b->y, tb = haze_spu_cflts(yb);
    const int small_b = haze_spu_fcmgt(0x4B000000u, yb);
    const uint32_t dy = haze_spu_fs(yb, ya);
    const uint32_t prestep = haze_spu_fs(haze_spu_csflt((uint32_t)e.y), ya);
    const uint32_t whole_b = small_b ? haze_spu_csflt(tb) : yb;
    const uint32_t end = spu_float_gt(yb, whole_b) ? (small_b ? haze_spu_csflt(tb + 1) : yb) : whole_b;
    e.rows = (int32_t)(haze_spu_cflts(end) - (uint32_t)e.y);
    const uint32_t dx = haze_spu_fs(b->x, a->x);
    if (spu_float_gt(dy, 0x34000000u)) {
        e.x = haze_spu_fa(a->x, haze_spu_divide(haze_spu_fm(prestep, dx), dy));
        e.dxdy = haze_spu_divide(dx, dy);
    } else {
        // 0x44D8: a flat edge has no rows.
        e.x = a->x;
        e.dxdy = haze_spu_fm(dx, 0x447A0000u);
        e.rows = 0;
    }
    // 0x43F0.
    e.z = haze_spu_fma(haze_spu_fs(e.x, a->x), dzdx, haze_spu_fma(prestep, dzdy, a->z));
    e.dz = haze_spu_fma(dzdx, e.dxdy, dzdy);
    return e;
}

// 0x3450.
static inline HAZE_SPU_FLOAT_TARGET void advance(face_edge* e)
{
    e->x = haze_spu_fa(e->x, e->dxdy);
    e->y += 1;
    e->rows -= 1;
    e->z = haze_spu_fa(e->z, e->dz);
}

// 0x34F0: is any pixel of the row between the two edges nearer than the
// depth buffer? Columns floor(left.x) to floor(right.x + 1.5), clamped.
static HAZE_SPU_FLOAT_TARGET int span(const spu_context* ctx, uint32_t dzdx, const face_edge* left,
                                      const face_edge* right, uint32_t row, uint32_t width)
{
    const uint32_t first = haze_spu_cflts(left->x);
    const uint32_t last = haze_spu_cflts(haze_spu_fa(right->x, 0x3FC00000u));
    if ((int32_t)first > (int32_t)width || last >> 31) return 0;
    const uint32_t begin = (int32_t)first > -1 ? first : 0;
    const uint32_t end = (int32_t)last > (int32_t)width ? width : last;
    int32_t remaining = (int32_t)(end - begin);
    if (remaining <= 0) return 0;
    uint32_t at = (begin << 2) + row;
    uint32_t z = haze_spu_fma(haze_spu_fs(haze_spu_csflt(begin), left->x), dzdx, left->z);
    if (spu_float_gt(z, load_rotated(ctx, at, at))) return 1;
    while (--remaining) {
        at += 4;
        z = haze_spu_fa(z, dzdx);
        if (spu_float_gt(z, load_rotated(ctx, at, at))) return 1;
    }
    return 0;
}

// 0x4518: rasterize triangle (i0, i1, i2) of the projected polygon and test
// its rows against the depth buffer. 1 when a pixel is nearer, 2 when no row
// fell inside [top, top + height), 0 otherwise.
static HAZE_SPU_FLOAT_TARGET int triangle(const spu_context* ctx, const face_point* points, uint32_t i0,
                                          uint32_t i1, uint32_t i2, uint32_t depth, uint32_t width,
                                          uint32_t top, uint32_t height)
{
    const uint32_t half = haze_spu_fm(haze_spu_csflt(width), 0x3F000000u);
    face_point v[3];
    const uint32_t corner[3] = {i0, i1, i2};
    for (int i = 0; i < 3; ++i) {
        const face_point* p = &points[corner[i]];
        v[i].x = snap(p->x, half);
        v[i].y = snap(p->y, half);
        v[i].z = p->z;
    }
    // Sort the corners by y: the long edge runs from first to last.
    uint32_t first, middle, last;
    if (spu_float_gt(v[1].y, v[0].y)) {
        const int a = !spu_float_gt(v[2].y, v[1].y), b = !spu_float_gt(v[0].y, v[2].y);
        last = b ? (a ? 1 : 2) : 1;
        middle = b ? (a ? 2 : 1) : 0;
        first = b ? 0 : 2;
    } else {
        const int a = !spu_float_gt(v[2].y, v[0].y), b = !spu_float_gt(v[1].y, v[2].y);
        last = b ? (a ? 0 : 2) : 0;
        middle = b ? (a ? 2 : 0) : 1;
        first = b ? 1 : 2;
    }
    // 0x3308: depth gradients over the screen.
    const uint32_t y12 = haze_spu_fs(v[1].y, v[2].y), x02 = haze_spu_fs(v[0].x, v[2].x);
    const uint32_t y02 = haze_spu_fs(v[0].y, v[2].y), x12 = haze_spu_fs(v[1].x, v[2].x);
    const uint32_t area = haze_spu_fms(x12, y02, haze_spu_fm(x02, y12));
    const uint32_t inverse = haze_spu_divide(ONE, area);
    const uint32_t z02 = haze_spu_fs(v[0].z, v[2].z), z12 = haze_spu_fs(v[1].z, v[2].z);
    const uint32_t dzdx = haze_spu_fm(inverse, haze_spu_fms(y02, z12, haze_spu_fm(y12, z02)));
    const uint32_t dzdy = haze_spu_fm(inverse ^ HAZE_SPU_SIGN, haze_spu_fms(x02, z12, haze_spu_fm(x12, z02)));

    face_edge full = edge(&v[first], &v[last], 0, dzdx, dzdy);
    face_edge upper = edge(&v[first], &v[middle], 0, dzdx, dzdy);
    face_edge lower = edge(&v[middle], &v[last], 1, dzdx, dzdy);
    const int full_left = !spu_float_gt(full.dxdy, upper.dxdy);
    // The loops count the rows each edge started with.
    const int32_t upper_rows = upper.rows, lower_rows = lower.rows;
    if ((uint32_t)upper_rows + (uint32_t)lower_rows == 0) return 0;
    const uint32_t bottom = top + height;
    int result = 2;
    if (upper_rows) {
        const face_edge* left = full_left ? &full : &upper;
        const face_edge* right = full_left ? &upper : &full;
        for (int32_t row = 0; row != upper_rows; ) {
            ++row;
            const int32_t y = left->y;
            if (!((int32_t)top > y) && (int32_t)bottom > y) {
                if (span(ctx, dzdx, left, right, depth + (((uint32_t)y - top) * width << 2), width)) return 1;
                result = 0;
            }
            advance(&upper);
            advance(&full);
        }
    }
    if (!lower_rows) return result;
    const face_edge* left = full_left ? &full : &lower;
    const face_edge* right = full_left ? &lower : &full;
    for (int32_t row = 0; row != lower_rows; ) {
        ++row;
        const int32_t y = left->y;
        if (!((int32_t)top > y) && (int32_t)bottom > y) {
            if (span(ctx, dzdx, left, right, depth + (((uint32_t)y - top) * width << 2), width)) return 1;
            result = 0;
        }
        advance(&lower);
        advance(&full);
    }
    return result;
}

static HAZE_SPU_FLOAT_TARGET uint32_t face_test(const spu_context* ctx)
{
    const u128* gpr = ctx->gpr;
    face_point points[FACE_POINTS];
    const int n = face_points(ctx, gpr[5]._u32[0], gpr[6]._u32[0], gpr[7]._u32[0], (int32_t)gpr[8]._u32[0],
                              points);
    for (int k = 2; k < n; ++k)
        if (triangle(ctx, points, 0, (uint32_t)k - 1, (uint32_t)k, gpr[9]._u32[0], gpr[10]._u32[0],
                     gpr[11]._u32[0], gpr[12]._u32[0]) == 1)
            return 2;
    return 0;
}

int haze_img40_face_test(spu_context* ctx)
{
    // Each clip pass adds at most one vertex to the face.
    if (!spu_float_native_active() || !haze_spu_region_ready(ctx) ||
        (int32_t)ctx->gpr[8]._u32[0] > FACE_POINTS - 8)
        return 0;
    // The link save in the caller's frame is the function's one store above r1.
    uint8_t* link = (uint8_t*)quad(ctx, ctx->gpr[1]._u32[0] + 0x10);
    for (int i = 0; i < 4; ++i) {
        const uint32_t word = ctx->gpr[0]._u32[i];
        link[4 * i] = (uint8_t)(word >> 24); link[4 * i + 1] = (uint8_t)(word >> 16);
        link[4 * i + 2] = (uint8_t)(word >> 8); link[4 * i + 3] = (uint8_t)word;
    }
    const uint32_t result = face_test(ctx);
    for (int i = 0; i < 4; ++i) ctx->gpr[3]._u32[i] = result;
    // Diagnostics treat the first culling pass as the start of gameplay.
    static atomic_int s_reported;
    if (!atomic_load_explicit(&s_reported, memory_order_relaxed) && !atomic_exchange(&s_reported, 1))
        fprintf(stderr, "[haze-img40-face] host face test running\n");
    ctx->pc = ctx->gpr[0]._u32[0];
    if (ctx->host_depth == 0) g_spu_trampoline_fn = spu_indirect_branch;
    return 1;
}
#else
int haze_img40_face_test(spu_context* ctx)
{
    (void)ctx;
    return 0;
}
#endif
