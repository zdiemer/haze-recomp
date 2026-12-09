#include "haze_img42_native.h"

// See haze_img42_native.h. Each statement is the preferred-slot word of the
// lifted one; the comments name the lifted registers.

#ifdef SPU_FLOAT_NATIVE_HOST
#include "haze_spu_float.h"
#include "haze_spu_region.h"

#define HALF 0x3F000000u
#define EPSILON 0x358637BDu   // 1e-6
#define MAGNITUDE 0x7FFFFFFFu

static inline const uint8_t* quad(const spu_context* ctx, uint32_t address)
{
    return ctx->ls + (address & (SPU_LS_MASK & ~0xFu));
}

// Preferred word of rotqby(lqd(address), address): the word at address.
static inline uint32_t word(const spu_context* ctx, uint32_t address)
{
    const uint8_t* q = quad(ctx, address);
    const uint32_t r = address & 15;
    return (uint32_t)q[r] << 24 | (uint32_t)q[(r + 1) & 15] << 16 |
           (uint32_t)q[(r + 2) & 15] << 8 | q[(r + 3) & 15];
}

// Word `index` of the quadword at address (lqd, then rotqbyi by 4 * index).
static inline uint32_t lane(const spu_context* ctx, uint32_t address, uint32_t index)
{
    return word(ctx, (address & ~0xFu) + 4 * index);
}

// stqd(shufb(value, lqd(address), cwd(slot, 0)), address).
static inline void store_word(spu_context* ctx, uint32_t address, uint32_t slot, uint32_t value)
{
    uint8_t* p = (uint8_t*)quad(ctx, address) + (slot & 0xC);
    p[0] = (uint8_t)(value >> 24); p[1] = (uint8_t)(value >> 16);
    p[2] = (uint8_t)(value >> 8);  p[3] = (uint8_t)value;
}

static inline void store_quad(spu_context* ctx, uint32_t address, const u128* value)
{
    for (uint32_t i = 0; i < 4; ++i) store_word(ctx, address, 4 * i, value->_u32[i]);
}

static inline void load_quad(const spu_context* ctx, uint32_t address, u128* value)
{
    for (uint32_t i = 0; i < 4; ++i) value->_u32[i] = lane(ctx, address, i);
}

// Whether [a, a + na) and [b, b + nb) share a byte of the local store.
static inline int overlaps(uint32_t a, uint32_t na, uint32_t b, uint32_t nb)
{
    a &= SPU_LS_MASK;
    b &= SPU_LS_MASK;
    return a < b + nb && b < a + na;
}

static inline void finish_return(spu_context* ctx)
{
    ctx->pc = ctx->gpr[0]._u32[0];
    if (ctx->host_depth == 0) g_spu_trampoline_fn = spu_indirect_branch;
}

static HAZE_SPU_FLOAT_TARGET uint32_t segment_box(const spu_context* ctx, uint32_t segment, uint32_t box)
{
    const uint32_t length = word(ctx, segment + 24);
    // Segment end (r12, r14, r11), midpoint (r8, r10, r9) and half-vector.
    uint32_t px = haze_spu_fma(length, word(ctx, segment + 12), word(ctx, segment));
    uint32_t py = haze_spu_fma(length, word(ctx, segment + 16), word(ctx, segment + 4));
    uint32_t pz = haze_spu_fma(length, word(ctx, segment + 20), word(ctx, segment + 8));
    uint32_t mx = haze_spu_fm(haze_spu_fa(word(ctx, segment), px), HALF);
    uint32_t my = haze_spu_fm(haze_spu_fa(word(ctx, segment + 4), py), HALF);
    uint32_t mz = haze_spu_fm(haze_spu_fa(word(ctx, segment + 8), pz), HALF);
    // Box centre (r42, r6, r30) and extents (r19, r20, r13).
    const uint32_t hx = word(ctx, box + 12), hy = word(ctx, box + 16), hz = word(ctx, box + 20);
    const uint32_t cx = haze_spu_fm(haze_spu_fa(hx, word(ctx, box)), HALF);
    const uint32_t cy = haze_spu_fm(haze_spu_fa(hy, word(ctx, box + 4)), HALF);
    const uint32_t cz = haze_spu_fm(haze_spu_fa(hz, word(ctx, box + 8)), HALF);
    const uint32_t ex = haze_spu_fs(hx, cx), ey = haze_spu_fs(hy, cy), ez = haze_spu_fs(hz, cz);
    const uint32_t dx = haze_spu_fs(px, mx), dy = haze_spu_fs(py, my), dz = haze_spu_fs(pz, mz);
    mx = haze_spu_fs(mx, cx);
    my = haze_spu_fs(my, cy);
    mz = haze_spu_fs(mz, cz);
    uint32_t adx = dx & MAGNITUDE, ady = dy & MAGNITUDE, adz = dz & MAGNITUDE;
    // Box axes.
    if (spu_float_gt(mx & MAGNITUDE, haze_spu_fa(adx, ex))) return 0;
    if (spu_float_gt(my & MAGNITUDE, haze_spu_fa(ady, ey))) return 0;
    if (spu_float_gt(mz & MAGNITUDE, haze_spu_fa(ez, adz))) return 0;
    // Cross products of the segment with the box axes.
    ady = haze_spu_fa(ady, EPSILON);
    adz = haze_spu_fa(adz, EPSILON);
    if (spu_float_gt(haze_spu_fms(dz, my, haze_spu_fm(mz, dy)) & MAGNITUDE,
                     haze_spu_fma(adz, ey, haze_spu_fm(ez, ady))))
        return 0;
    adx = haze_spu_fa(adx, EPSILON);
    if (spu_float_gt(haze_spu_fms(mz, dx, haze_spu_fm(dz, mx)) & MAGNITUDE,
                     haze_spu_fma(ex, adz, haze_spu_fm(ez, adx))))
        return 0;
    return spu_float_gt(haze_spu_fms(dy, mx, haze_spu_fm(dx, my)) & MAGNITUDE,
                        haze_spu_fma(ex, ady, haze_spu_fm(adx, ey))) ? 0 : 1;
}

// 0x6F08: out = rows of the transposed matrix (the object's rows k) dotted
// with the vector at `vector`, written x, y, z in turn.
static HAZE_SPU_FLOAT_TARGET void rotate(spu_context* ctx, uint32_t out, const uint32_t rows[3][3],
                                         uint32_t vector)
{
    const uint32_t v0 = word(ctx, vector), v1 = word(ctx, vector + 4), v2 = word(ctx, vector + 8);
    for (uint32_t k = 0; k < 3; ++k)
        store_word(ctx, out + 4 * k, out + 4 * k,
                   haze_spu_fma(v2, rows[k][2], haze_spu_fma(v0, rows[k][0], haze_spu_fm(v1, rows[k][1]))));
}

static HAZE_SPU_FLOAT_TARGET void to_local(spu_context* ctx, uint32_t out, uint32_t segment, uint32_t object)
{
    // 0x74A8's transpose into the frame: row k of the result is the object's
    // column k, so 0x6F08 reads the object's row k, lanes 0 to 2.
    uint32_t rows[3][3];
    for (uint32_t k = 0; k < 3; ++k)
        for (uint32_t i = 0; i < 3; ++i) rows[k][i] = lane(ctx, object + 16 * k, i);
    store_word(ctx, out, out, haze_spu_fs(word(ctx, segment), lane(ctx, object + 0x30, 0)));
    store_word(ctx, out + 4, out + 4, haze_spu_fs(word(ctx, segment + 4), word(ctx, object + 0x34)));
    store_word(ctx, out + 8, out + 8, haze_spu_fs(word(ctx, segment + 8), word(ctx, object + 0x38)));
    rotate(ctx, out, rows, out);
    rotate(ctx, out + 12, rows, segment + 12);
    store_word(ctx, out + 24, out + 8, word(ctx, segment + 24));
}

int haze_img42_to_local(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img42_to_local_avx2(ctx));
    if (!haze_spu_float_ready() || !haze_spu_region_ready(ctx)) return 0;
    const uint32_t out = ctx->gpr[3]._u32[0], segment = ctx->gpr[4]._u32[0], object = ctx->gpr[5]._u32[0];
    const uint32_t sp = ctx->gpr[1]._u32[0];
    // The translation's frame, its transposed copy and the link save: decline
    // if the object or the result shares them (or 0x74A8's in-place path).
    const uint32_t frame = sp - HAZE_IMG42_TO_LOCAL_STACK;
    if (overlaps(object & ~0xFu, 0x50, frame, HAZE_IMG42_TO_LOCAL_STACK + 0x20) ||
        overlaps(out & ~0xFu, 0x30, frame, HAZE_IMG42_TO_LOCAL_STACK + 0x20))
        return 0;
    store_quad(ctx, sp + 0x10, &ctx->gpr[0]);
    to_local(ctx, out, segment, object);
    load_quad(ctx, out + 24, &ctx->gpr[3]);
    finish_return(ctx);
    return 1;
}

int haze_img42_segment_box(spu_context* ctx)
{
    HAZE_SPU_FLOAT_DELEGATE(haze_img42_segment_box_avx2(ctx));
    if (!haze_spu_float_ready() || !haze_spu_region_ready(ctx)) return 0;
    ctx->gpr[3]._u32[0] = segment_box(ctx, ctx->gpr[3]._u32[0], ctx->gpr[4]._u32[0]);
    finish_return(ctx);
    return 1;
}

int haze_img42_record_hit(spu_context* ctx)
{
    if (!haze_spu_region_ready(ctx)) return 0;
    const uint32_t cache = ctx->gpr[3]._u32[0], out = ctx->gpr[4]._u32[0], key = ctx->gpr[5]._u32[0];
    // key / 52 by multiply-high (0x4EC4EC4F, then >> 4), modulo the 512 slots.
    const uint32_t slot = (uint32_t)((uint64_t)key * 0x4EC4EC4Fu >> 32) >> 4 & 511;
    if (word(ctx, cache + 4 * slot + HAZE_IMG42_RECORD_TAGS) != key) return 0;
    const uint32_t hits = cache + HAZE_IMG42_RECORD_HITS;
    store_word(ctx, hits, hits, word(ctx, hits) + 1);
    const uint32_t record = cache + 52 * slot;
    for (uint32_t k = 0; k < 13; ++k) {
        // The translation leaves r3 holding the third result word's quadword
        // as it read it, before storing into it.
        if (k == 2) load_quad(ctx, out + 8, &ctx->gpr[3]);
        store_word(ctx, out + 4 * k, out + 4 * k, word(ctx, record + 4 * k));
    }
    finish_return(ctx);
    return 1;
}
#else
int haze_img42_segment_box(spu_context* ctx)
{
    (void)ctx;
    return 0;
}

int haze_img42_to_local(spu_context* ctx)
{
    (void)ctx;
    return 0;
}

int haze_img42_record_hit(spu_context* ctx)
{
    (void)ctx;
    return 0;
}
#endif
