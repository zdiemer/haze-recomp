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
#include "haze_app_version.h"
#include "haze_spu_float.h"
#include "haze_spu_region.h"
#include <stdatomic.h>
#include <stdio.h>

// 0x39A0's clip buffers hold 50 vertices; a pass can at most double them.
#define CLIP_CAPACITY 50
#define FACE_POINTS (2 * CLIP_CAPACITY)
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
// pass's output only decides whether anything is left. Returns -1 when a pass
// would overrun the translation's buffers, whose overlap is not modelled.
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
    if (n > CLIP_CAPACITY) return -1;
    if (n <= 2) return 0;
    n = clip(b, n, a, 0, MINUS_ONE);
    if (n > CLIP_CAPACITY) return -1;
    if (n <= 2) return 0;
    n = clip(a, n, b, 1, ONE);
    if (n > CLIP_CAPACITY) return -1;
    if (n <= 2) return 0;
    n = clip(b, n, a, 1, MINUS_ONE);
    if (n > CLIP_CAPACITY) return -1;
    if (n <= 2) return 0;
    const int remaining = clip(a, n, NULL, 2, ONE);
    if (remaining > CLIP_CAPACITY) return -1;
    if (remaining <= 2) return 0;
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

// The SPU compiler's floor and ceiling: through an integer below 2^23, the
// value itself above.
static inline HAZE_SPU_FLOAT_TARGET uint32_t floor_or_ceil(uint32_t v, int ceiling)
{
    const uint32_t t = haze_spu_cflts(v);
    const int small = haze_spu_fcmgt(0x4B000000u, v);
    const uint32_t whole = small ? haze_spu_csflt(t) : v;
    if (ceiling) return spu_float_gt(v, whole) ? (small ? haze_spu_csflt(t + 1) : v) : whole;
    return spu_float_gt(whole, v) ? (small ? haze_spu_csflt(t - 1) : v) : whole;
}

// 0x4268: an edge from a to b. The first row is floor(a.y), or ceil(a.y)
// when `ceiling`; the row count runs to ceil(b.y).
static HAZE_SPU_FLOAT_TARGET face_edge edge(const face_point* a, const face_point* b, int ceiling,
                                            uint32_t dzdx, uint32_t dzdy)
{
    face_edge e;
    const uint32_t ya = a->y, yb = b->y;
    e.y = (int32_t)haze_spu_cflts(floor_or_ceil(ya, ceiling));
    const uint32_t dy = haze_spu_fs(yb, ya);
    const uint32_t prestep = haze_spu_fs(haze_spu_csflt((uint32_t)e.y), ya);
    e.rows = (int32_t)(haze_spu_cflts(floor_or_ceil(yb, 1)) - (uint32_t)e.y);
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

// The prologue's link save in the caller's frame, these functions' one store
// above r1.
static void save_link(spu_context* ctx)
{
    uint8_t* link = (uint8_t*)quad(ctx, ctx->gpr[1]._u32[0] + 0x10);
    for (int i = 0; i < 4; ++i) {
        const uint32_t word = ctx->gpr[0]._u32[i];
        link[4 * i] = (uint8_t)(word >> 24); link[4 * i + 1] = (uint8_t)(word >> 16);
        link[4 * i + 2] = (uint8_t)(word >> 8); link[4 * i + 3] = (uint8_t)word;
    }
}

static inline void finish_return(spu_context* ctx)
{
    ctx->pc = ctx->gpr[0]._u32[0];
    if (ctx->host_depth == 0) g_spu_trampoline_fn = spu_indirect_branch;
}

static inline int native_ready(const spu_context* ctx, int32_t count)
{
    return haze_spu_float_ready() && haze_spu_region_ready(ctx) && count <= CLIP_CAPACITY;
}

int haze_img40_face_test(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img40_face_test_avx2(ctx));
    const u128* gpr = ctx->gpr;
    if (!native_ready(ctx, (int32_t)gpr[8]._u32[0])) return 0;
    face_point points[FACE_POINTS];
    const int n = face_points(ctx, gpr[5]._u32[0], gpr[6]._u32[0], gpr[7]._u32[0], (int32_t)gpr[8]._u32[0],
                              points);
    if (n < 0) return 0;
    save_link(ctx);
    uint32_t result = 0;
    for (int k = 2; k < n && !result; ++k)
        if (triangle(ctx, points, 0, (uint32_t)k - 1, (uint32_t)k, gpr[9]._u32[0], gpr[10]._u32[0],
                     gpr[11]._u32[0], gpr[12]._u32[0]) == 1)
            result = 2;
    for (int i = 0; i < 4; ++i) ctx->gpr[3]._u32[i] = result;
    // Diagnostics treat the first culling pass as the start of gameplay.
    static atomic_int s_reported;
    if (!atomic_load_explicit(&s_reported, memory_order_relaxed) && !atomic_exchange(&s_reported, 1))
    {
        // Scripted runs wait for this one-time line to detect gameplay.
        fprintf(stderr, "[haze-img40-face] host face test running\n");
        fflush(stderr);
    }
    finish_return(ctx);
    return 1;
}

// 0x51A8's chain edge (0x3118): from vertex i towards j, one step per row
// down: x and depth deltas, start, and the row count trunc(y_i - y_j).
typedef struct { uint32_t dx, dz, x, z, y; int32_t rows; } occluder_edge;

static HAZE_SPU_FLOAT_TARGET occluder_edge chain_edge(const face_point* p, int32_t i, int32_t j)
{
    occluder_edge e;
    e.x = p[i].x;
    e.y = p[i].y;
    e.z = p[i].z;
    e.rows = (int32_t)haze_spu_cflts(haze_spu_fs(p[i].y, p[j].y));
    e.dx = e.dz = 0;
    if (e.rows > 0) {
        const uint32_t rows = haze_spu_csflt((uint32_t)e.rows);
        e.dx = haze_spu_divide(haze_spu_fs(p[j].x, e.x), rows);
        e.dz = haze_spu_divide(haze_spu_fs(p[j].z, e.z), rows);
    }
    return e;
}

static inline HAZE_SPU_FLOAT_TARGET void step_edge(occluder_edge* e)
{
    e->y = haze_spu_fs(e->y, ONE);
    e->rows -= 1;
    e->x = haze_spu_fa(e->x, e->dx);
    e->z = haze_spu_fa(e->z, e->dz);
}

// 0x3270 and 0x32C0: the neighbouring vertex, wrapping.
static inline int32_t before(int32_t i, int32_t n) { return i - 1 > -1 ? i - 1 : n - 1; }
static inline int32_t after(int32_t i, int32_t n) { return n > i + 1 ? i + 1 : 0; }

static inline int level(uint32_t a, uint32_t b) { return spu_float_canonical(a) == spu_float_canonical(b); }

// 256 floats per row; 01.36 moved the image's data up 0x80 bytes.
#define OCCLUSION_DEPTH HAZE_APP_ADDRESS(0x8000u, 0x8080u)
#define ROW_WIDTH 0x43800000u       // 256.0

// 0x56C0: one row from ceil(left.x) to floor(right.x), clamped to the row,
// keeping the larger of the buffer and the depth stepped across the span.
// The start depth is left.z even when the start is clamped.
static HAZE_SPU_FLOAT_TARGET void fill_row(spu_context* ctx, const occluder_edge* left,
                                           const occluder_edge* right, uint32_t row)
{
    const uint32_t start = floor_or_ceil(left->x, 1);
    int32_t count = (int32_t)haze_spu_cflts(haze_spu_fs(floor_or_ceil(right->x, 0), start)) + 1;
    const uint32_t span = haze_spu_csflt((uint32_t)count);
    const uint32_t step = haze_spu_divide(haze_spu_fs(right->z, left->z), span);
    if (!spu_float_gt(ROW_WIDTH, start) || count <= 0) return;
    const uint32_t first = spu_float_gt(0, start) ? 0 : start;
    if (spu_float_gt(haze_spu_fa(first, span), ROW_WIDTH))
        count = (int32_t)haze_spu_cflts(haze_spu_fs(ROW_WIDTH, first));
    if (!count) return;
    const uint32_t offset = haze_spu_fm(haze_spu_csflt(row), 0x43000000u);
    uint32_t at = OCCLUSION_DEPTH + (haze_spu_cflts(haze_spu_fa(offset, offset)) << 2) +
                  (haze_spu_cflts(first) << 2);
    uint32_t z = left->z;
    uint32_t remaining = (uint32_t)count;
    do {
        const uint32_t depth = load_rotated(ctx, at, at);
        store_word(ctx, at, at, spu_float_gt(depth, z) ? depth : z);
        z = haze_spu_fa(z, step);
        at += 4;
    } while (--remaining);
}

// 0x51A8: rasterize the projected occluder polygon into the depth buffer,
// rows from the highest y down. Each chain starts at the end of the run of
// vertices level with the peak, the left one walking backwards.
static HAZE_SPU_FLOAT_TARGET void occluder_fill(spu_context* ctx, face_point* p, int32_t n, uint32_t top,
                                                uint32_t height)
{
    if (n <= 2) return;
    for (int32_t i = 0; i < n; ++i) {
        p[i].x = snap(p[i].x, 0x43000000u);
        p[i].y = snap(p[i].y, 0x43000000u);
    }
    int32_t high = 0, low = 0;
    for (int32_t i = 1; i < n; ++i) {
        const uint32_t y = p[i].y;
        const int higher = spu_float_gt(y, p[high].y), lower = spu_float_gt(p[low].y, y);
        if (higher) high = i;
        if (lower) low = i;
    }
    const uint32_t peak = p[high].y;
    int32_t left = high, right = high;
    int32_t at = before(high, n);
    if (at == high) return;
    if (level(p[at].y, peak))
        for (;;) {
            const int32_t next = before(at, n);
            if (next == high) return;
            if (!level(p[next].y, peak)) { left = at; break; }
            at = next;
        }
    at = after(high, n);
    if (at == high) return;
    if (level(p[at].y, peak))
        for (;;) {
            const int32_t next = after(at, n);
            if (next == high) return;
            if (!level(p[next].y, peak)) { right = at; break; }
            at = next;
        }
    const int32_t rows = (int32_t)haze_spu_cflts(haze_spu_fs(floor_or_ceil(peak, 0), floor_or_ceil(p[low].y, 1)));
    if (rows <= 0) return;
    int32_t left_next = before(left, n), right_next = after(right, n);
    occluder_edge a = chain_edge(p, left, left_next), b = chain_edge(p, right, right_next);
    const int32_t bottom = (int32_t)(top + height);
    for (int32_t row = 0;; ++row) {
        const int32_t y = (int32_t)haze_spu_cflts(a.y);
        if (!((int32_t)top > y) && bottom > y) fill_row(ctx, &a, &b, (uint32_t)y - top);
        if (rows + 1 == row) return;
        if (a.rows) {
            step_edge(&a);
        } else {
            const int32_t to = before(left_next, n);
            a = chain_edge(p, left_next, to);
            left_next = to;
        }
        if (b.rows) {
            step_edge(&b);
        } else {
            const int32_t to = after(right_next, n);
            b = chain_edge(p, right_next, to);
            right_next = to;
        }
    }
}

int haze_img40_occluder(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img40_occluder_avx2(ctx));
    const u128* gpr = ctx->gpr;
    if (!native_ready(ctx, (int32_t)gpr[6]._u32[0])) return 0;
    face_point points[FACE_POINTS];
    const int n = face_points(ctx, gpr[3]._u32[0], gpr[4]._u32[0], gpr[5]._u32[0], (int32_t)gpr[6]._u32[0],
                              points);
    if (n < 0) return 0;
    save_link(ctx);
    if (n) occluder_fill(ctx, points, n, gpr[7]._u32[0], gpr[8]._u32[0]);
    // The epilogue leaves its frame size in r3.
    for (int i = 0; i < 4; ++i) ctx->gpr[3]._u32[i] = 672;
    finish_return(ctx);
    return 1;
}
#else
int haze_img40_face_test(spu_context* ctx)
{
    (void)ctx;
    return 0;
}

int haze_img40_occluder(spu_context* ctx)
{
    (void)ctx;
    return 0;
}
#endif
