// Image 41's float-using host functions, included twice by
// haze_img41_native.c: once with the SDK's integer SPU float reference and once
// with the AVX-512 kernels of haze_spu_float.h, which give the same bits. The
// including file defines IMG41_NAME, IMG41_TARGET, f32_add, f32_mul and f32_madd.

#define key_time_quad IMG41_NAME(key_time_quad)
#define key_time IMG41_NAME(key_time)
#define difference IMG41_NAME(difference)
#define key_search IMG41_NAME(key_search)
#define float_sub IMG41_NAME(float_sub)
#define decode_value IMG41_NAME(decode_value)
#define track_sample IMG41_NAME(track_sample)
#define normalize IMG41_NAME(normalize)
#define track_pose IMG41_NAME(track_pose)

// 0x7450 called with the stack pointer quadword `stack`: returns the preferred
// word of the result quadword it leaves at stack-0x10 (its r3, key_time_quad).
static IMG41_TARGET uint32_t key_time(spu_context* ctx, u128 stack, uint32_t track, uint32_t index)
{
    const uint32_t sp = stack._u32[0];
    store_quad(ctx, sp - 0x30, stack);                // back chain
    const uint32_t frame = sp - 48;
    const uint32_t result = frame + 0x20;
    const uint32_t header = load_rotated(ctx, track + 2, track + 16);
    store_word(ctx, result, frame, 0);
    const uint32_t format = (header & 0xFFFFu) >> 11;
    if (format < KEY_FORMATS) {
        const uint32_t key = track + (header & 63u) * index;
        if (s_key_table[format] == KEY_HALF_TIME) {
            const uint32_t units = load_rotated_half(ctx, key + 4, key + 18);
            store_word(ctx, result, frame, f32_mul(spu_float_pack(units, 0, 0), s_time_unit));
        } else if ((key + 4) & 2) {
            store_half(ctx, result, frame, load_rotated_half(ctx, key + 4, key + 18));
            store_half(ctx, result, frame + 2, load_rotated_half(ctx, key + 6, key + 20));
        } else {
            store_word(ctx, result, frame, load_rotated(ctx, key + 4, key + 4));
        }
    }
    return load_rotated(ctx, result, 0);
}

static IMG41_TARGET u128 key_time_quad(spu_context* ctx, u128 stack, uint32_t track, uint32_t index)
{
    key_time(ctx, stack, track, index);
    return load_quad(ctx, stack._u32[0] - 0x10);
}

static IMG41_TARGET inline uint32_t difference(uint32_t a, uint32_t b)
{
    return f32_add(a, b ^ 0x80000000u) & 0x7FFFFFFFu;
}

// 0x8640 from its entry registers, up to its return.
static IMG41_TARGET void key_search(spu_context* ctx)
{
    u128* gpr = ctx->gpr;
    const u128 entry_sp = gpr[1];
    const uint32_t sp = entry_sp._u32[0];
    const uint32_t track = gpr[3]._u32[0];
    const uint32_t time = gpr[4]._u32[0];
    const uint32_t low_out = gpr[5]._u32[0];
    const uint32_t high_out = gpr[6]._u32[0];
    const uint32_t hint = load_rotated(ctx, low_out, low_out);

    // Prologue saves, in the translation's order.
    store_quad(ctx, sp - 0xA0, gpr[89]);
    store_quad(ctx, sp - 0x40, gpr[83]);
    store_quad(ctx, sp + 0x10, gpr[0]);
    store_quad(ctx, sp - 0x10, gpr[80]);
    store_quad(ctx, sp - 0x20, gpr[81]);
    store_quad(ctx, sp - 0x30, gpr[82]);
    store_quad(ctx, sp - 0x50, gpr[84]);
    store_quad(ctx, sp - 0x60, gpr[85]);
    store_quad(ctx, sp - 0x80, gpr[87]);
    store_quad(ctx, sp - 0x70, gpr[86]);
    store_quad(ctx, sp - 0x90, gpr[88]);
    store_quad(ctx, sp - 0xB0, gpr[90]);
    store_quad(ctx, sp - 0xD0, entry_sp);
    const u128 stack = add_lanes(entry_sp, (uint32_t)-208);

    uint32_t found = 1, low, high;
    const uint32_t hint_time = key_time(ctx, stack, track, hint);
    const uint32_t count = load_rotated(ctx, track, track + 14) & 0xFFFFu;
    const uint32_t last_time = key_time(ctx, stack, track, count - 1);
    if (!spu_float_gt(time, hint_time)) {
        low = high = 0;
    } else if (!spu_float_gt(last_time, time)) {
        low = high = (load_rotated(ctx, track, track + 14) & 0xFFFFu) - 1;
    } else {
        uint32_t lower = load_rotated(ctx, low_out, low_out);
        uint32_t upper = (load_rotated(ctx, track, track + 14) & 0xFFFFu) - 1;
        uint32_t i = (upper - lower) >> 1;
        for (;;) {
            const uint32_t at = key_time(ctx, stack, track, i);
            const uint32_t next = key_time(ctx, stack, track, i + 1);
            if (spu_float_gt(s_epsilon, difference(time, at))) { low = high = i; break; }
            if (spu_float_gt(s_epsilon, difference(time, next))) { low = high = i + 1; break; }
            const int after_next = spu_float_gt(time, next);
            if (!after_next && spu_float_gt(time, at)) { low = i; high = i + 1; break; }
            if (!spu_float_gt(at, time)) {
                if (!after_next) { low = high = 0; found = 0; break; }
                const uint32_t step = (upper - i) >> 1;
                lower = i;
                i += step;
            } else {
                upper = i;
                i = lower + ((i - lower) >> 1);
            }
        }
    }
    // The translation writes the high output first, except for a bracket.
    if (low != high) {
        store_word(ctx, low_out, low_out, low);
        store_word(ctx, high_out, high_out, high);
    } else {
        store_word(ctx, high_out, high_out, high);
        store_word(ctx, low_out, low_out, low);
    }

    gpr[0] = load_quad(ctx, sp + 0x10);
    gpr[80] = load_quad(ctx, sp - 0x10);
    gpr[81] = load_quad(ctx, sp - 0x20);
    gpr[82] = load_quad(ctx, sp - 0x30);
    gpr[83] = load_quad(ctx, sp - 0x40);
    gpr[84] = load_quad(ctx, sp - 0x50);
    gpr[85] = load_quad(ctx, sp - 0x60);
    gpr[86] = load_quad(ctx, sp - 0x70);
    gpr[87] = load_quad(ctx, sp - 0x80);
    gpr[88] = load_quad(ctx, sp - 0x90);
    gpr[89] = load_quad(ctx, sp - 0xA0);
    gpr[90] = load_quad(ctx, sp - 0xB0);
    gpr[1] = entry_sp;
    gpr[3] = splat(found);
}

static IMG41_TARGET inline uint32_t float_sub(uint32_t a, uint32_t b) { return f32_add(a, b ^ s_sign); }

// 0x8ED8: decode the value of key `index` of `track` into floats at `out`.
// It is a leaf and writes only the output words.
static IMG41_TARGET void decode_value(spu_context* ctx, uint32_t out, uint32_t track, uint32_t index)
{
    const uint32_t header = load_rotated(ctx, track + 2, track + 16) & 0xFFFFu;
    const uint32_t format = header >> 11, count = (header >> 6) & 31u;
    if (format >= KEY_FORMATS) return;
    const uint32_t key = track + (header & 63u) * index;
    if (format == 0) {
        for (uint32_t i = 0; i < count; ++i) {
            const uint32_t from = key + 8 + 4 * i, to = out + 4 * i;
            store_word(ctx, to, to, load_rotated(ctx, from, from));
        }
    } else if (format <= 4) {
        // Odd formats follow a float time, even ones a u16 time.
        const uint32_t first = key + ((format & 1) ? 8 : 6);
        const uint32_t scale = format <= 2 ? 0x38000080u : 0x39800080u;
        const uint32_t bias = (format <= 2 ? s_one : 0x41000000u) ^ s_sign;
        for (uint32_t i = 0; i < count; ++i) {
            const uint32_t at = first + 2 * i, to = out + 4 * i;
            const uint32_t units = load_rotated_half(ctx, at, at + 14);
            store_word(ctx, to, to, f32_madd(spu_float_pack(units, 0, 0), scale, bias));
        }
    } else {
        // Smallest three: two bits name the dropped lane, three 10-bit fields
        // the others; the dropped lane is sqrt(1 - sum of squares).
        const uint32_t at = key + (format == 5 ? 8 : 6);
        const uint32_t packed = load_rotated(ctx, at, at + 14) << 16 |
                                (load_rotated(ctx, at + 2, at + 16) & 0xFFFFu);
        const uint32_t dropped = packed & 3u;
        uint32_t lanes = QUAT_LANES + 12 * dropped, sum = 0;
        for (uint32_t shift = 2; shift < 32; shift += 10, lanes += 4) {
            const uint32_t field = (packed >> shift) & 1023u;
            const uint32_t value = f32_madd(spu_float_pack(field, 0, 0), 0x3AB5F00Bu,
                                                  0x3F35C28Fu ^ s_sign);
            const uint32_t to = (load_rotated(ctx, lanes, lanes) << 2) + out;
            store_word(ctx, to, to, value);
            sum = f32_madd(value, value, sum);
        }
        uint32_t rest = float_sub(s_one, sum);
        if (spu_float_gt(0, rest)) rest = 0;
        const uint32_t estimate = spu_fi_lane(rest, lane(spu_frsqest, rest));
        const uint32_t root = f32_mul(estimate, rest);
        const uint32_t error = f32_madd(estimate ^ s_sign, root, s_one | 1u);
        const uint32_t to = out + 4 * dropped;
        store_word(ctx, to, to, f32_madd(error, f32_mul(root, 0x3F000000u), root));
    }
}

// 0x93A8: sample one track at a time into `out`, through a two-halfword key
// cache. Returns 1 when it blends two keys and 0 for a single key.
static IMG41_TARGET void track_sample(spu_context* ctx)
{
    u128* gpr = ctx->gpr;
    const u128 entry_sp = gpr[1];
    const u128 track_q = gpr[3], time_q = gpr[4], out_q = gpr[5], components_q = gpr[6], cache_q = gpr[7];
    const uint32_t sp = entry_sp._u32[0];
    const uint32_t track = track_q._u32[0], time = time_q._u32[0], out = out_q._u32[0];
    const uint32_t components = components_q._u32[0], cache = cache_q._u32[0];

    store_quad(ctx, sp - 0x20, gpr[81]);
    store_quad(ctx, sp - 0x30, gpr[82]);
    store_quad(ctx, sp - 0x50, gpr[84]);
    store_quad(ctx, sp - 0x60, gpr[85]);
    store_quad(ctx, sp - 0x70, gpr[86]);
    store_quad(ctx, sp - 0xA0, gpr[89]);
    store_quad(ctx, sp + 0x10, gpr[0]);
    store_quad(ctx, sp - 0x10, gpr[80]);
    store_quad(ctx, sp - 0x40, gpr[83]);
    store_quad(ctx, sp - 0x80, gpr[87]);
    store_quad(ctx, sp - 0x90, gpr[88]);
    store_quad(ctx, sp - 0xB0, gpr[90]);
    store_quad(ctx, sp - 0x110, entry_sp);
    const u128 stack = add_lanes(entry_sp, (uint32_t)-272);
    const uint32_t frame = stack._u32[0];
    gpr[81] = out_q; gpr[82] = cache_q; gpr[84] = time_q; gpr[85] = track_q; gpr[86] = components_q;
    gpr[89] = spu_cwd(stack, 0);
    store_word(ctx, frame + 0x20, frame, 0);

    // The registers below are saved by the search's prologue, so they hold
    // exactly what the translation leaves in them on each path.
    int search = 1;
    if (cache != 0) {
        gpr[83] = add_lanes(cache_q, 14);
        const uint32_t cached_low = load_rotated(ctx, cache, cache + 14);
        if ((cached_low & 0xFFFFu) != 0xFFFFu) {
            gpr[88] = splat(0xFFFF);
            gpr[90] = splat(2);
            const u128 low_time = key_time_quad(ctx, stack, track, cached_low & 0xFFFFu);
            gpr[87] = add_lanes(cache_q, 16);
            gpr[80] = spu_fcgt(time_q, low_time);
            const uint32_t cached_high = load_rotated(ctx, cache + 2, cache + 16) & 0xFFFFu;
            const uint32_t high_time = key_time(ctx, stack, track, cached_high);
            if (gpr[80]._u32[0]) {
                if (spu_float_gt(high_time, time)) {
                    const uint32_t high = load_rotated(ctx, cache + 2, cache + 16) & 0xFFFFu;
                    const uint32_t low = load_rotated(ctx, cache, cache + 14) & 0xFFFFu;
                    store_word(ctx, frame + 0x30, frame, high);
                    store_word(ctx, frame + 0x20, frame, low);
                    search = 0;
                } else {
                    store_word(ctx, frame + 0x20, frame, load_rotated(ctx, cache, cache + 14) & 0xFFFFu);
                }
            }
        }
    }
    if (search) {
        gpr[0] = spu_link(0x94B0 + IMG41_CODE);
        gpr[1] = stack;
        gpr[3] = track_q;
        gpr[4] = time_q;
        gpr[5] = add_lanes(stack, 32);
        gpr[6] = add_lanes(stack, 48);
        key_search(ctx);
    }

    uint32_t blended = 0;
    const uint32_t low = load_rotated(ctx, frame + 0x20, 0);
    const uint32_t high = load_rotated(ctx, frame + 0x30, 0);
    if (low == high) {
        decode_value(ctx, out, track, low);
    } else {
        const uint32_t high_time = key_time(ctx, stack, track, high);
        const uint32_t low_time = key_time(ctx, stack, track, load_rotated(ctx, frame + 0x20, 0));
        // alpha = (time - low) / (high - low) by frest, fi and one Newton step.
        const uint32_t span = float_sub(high_time, low_time);
        const uint32_t offset = float_sub(time, low_time);
        const uint32_t inverse = spu_fi_lane(span, lane(spu_frest, span));
        const uint32_t quotient = f32_mul(offset, inverse);
        const uint32_t remainder = f32_madd(quotient ^ s_sign, span, offset);
        uint32_t alpha = f32_madd(remainder, inverse, quotient);
        const uint32_t beta = float_sub(s_one, alpha);
        const uint32_t low_value = frame + 64, high_value = frame + 80;
        decode_value(ctx, low_value, track, load_rotated(ctx, frame + 0x20, 0));
        decode_value(ctx, high_value, track, load_rotated(ctx, frame + 0x30, 0));
        if (components == 4) {
            // Quaternions blend the shorter way round: negate alpha for a
            // negative dot product (beta stays 1 - alpha).
            const u128 a = load_quad(ctx, low_value), b = load_quad(ctx, high_value);
            uint32_t dot = f32_mul(a._u32[2], b._u32[2]);
            dot = f32_madd(a._u32[1], b._u32[1], dot);
            dot = f32_madd(a._u32[3], b._u32[3], dot);
            dot = f32_madd(a._u32[0], b._u32[0], dot);
            if (spu_float_gt(0, dot)) alpha ^= s_sign;
        }
        if ((int32_t)components > 0) {
            uint32_t i = 0;
            do {
                const uint32_t from_high = high_value + 4 * i, from_low = low_value + 4 * i;
                const uint32_t to = out + 4 * i;
                const uint32_t weighted = f32_mul(alpha, load_rotated(ctx, from_high, from_high));
                store_word(ctx, to, to,
                           f32_madd(beta, load_rotated(ctx, from_low, from_low), weighted));
            } while ((int32_t)components > (int32_t)++i);
        }
        blended = 1;
    }
    if (cache != 0) {
        const uint32_t new_low = load_rotated(ctx, frame + 0x20, 0);
        const uint32_t new_high = load_rotated(ctx, frame + 0x30, 0);
        store_half(ctx, cache, cache, new_low);
        store_half(ctx, cache + 2, cache + 2, new_high);
    }

    gpr[0] = load_quad(ctx, sp + 0x10);
    gpr[80] = load_quad(ctx, sp - 0x10);
    gpr[81] = load_quad(ctx, sp - 0x20);
    gpr[82] = load_quad(ctx, sp - 0x30);
    gpr[83] = load_quad(ctx, sp - 0x40);
    gpr[84] = load_quad(ctx, sp - 0x50);
    gpr[85] = load_quad(ctx, sp - 0x60);
    gpr[86] = load_quad(ctx, sp - 0x70);
    gpr[87] = load_quad(ctx, sp - 0x80);
    gpr[88] = load_quad(ctx, sp - 0x90);
    gpr[89] = load_quad(ctx, sp - 0xA0);
    gpr[90] = load_quad(ctx, sp - 0xB0);
    gpr[1] = entry_sp;
    gpr[3] = splat(blended);
}

// 0xB608: normalize the quaternion at `q`.
static IMG41_TARGET void normalize(spu_context* ctx, uint32_t q)
{
    const uint32_t x = load_rotated(ctx, q, q), y = load_rotated(ctx, q + 4, q + 4);
    const uint32_t z = load_rotated(ctx, q + 8, q + 8), w = load_rotated(ctx, q + 12, q + 12);
    uint32_t sum = f32_mul(y, y);
    sum = f32_madd(x, x, sum);
    sum = f32_madd(z, z, sum);
    sum = f32_madd(w, w, sum);
    const uint32_t estimate = spu_fi_lane(sum, lane(spu_frsqest, sum));
    const uint32_t root = f32_mul(estimate, sum);
    const uint32_t error = f32_madd(estimate ^ s_sign, root, s_one | 1u);
    const uint32_t length = f32_madd(error, f32_mul(root, 0x3F000000u), root);
    const uint32_t inverse = spu_fi_lane(length, lane(spu_frest, length));
    const uint32_t quotient = f32_mul(s_one, inverse);
    const uint32_t scale = f32_madd(f32_madd(quotient ^ s_sign, length, s_one), inverse, quotient);
    store_word(ctx, q, q, f32_mul(x, scale));
    store_word(ctx, q + 4, q + 4, f32_mul(y, scale));
    store_word(ctx, q + 8, q + 8, f32_mul(z, scale));
    store_word(ctx, q + 12, q + 12, f32_mul(w, scale));
}

// 0x96A8: pose one track of an animation: rotation at `out`, position scaled
// by `weight` at out+16, through the two-key caches at `cache` and cache+4.
// A track index past the animation's track count (0x75B0, a reset pose) is
// left to the translation.
static IMG41_TARGET int track_pose(spu_context* ctx)
{
    u128* gpr = ctx->gpr;
    const u128 entry_sp = gpr[1];
    const u128 out_q = gpr[3], anim_q = gpr[4], time_q = gpr[5], index_q = gpr[6];
    const u128 cache_q = gpr[7], weight_q = gpr[8];
    const uint32_t sp = entry_sp._u32[0], anim = anim_q._u32[0], cache = cache_q._u32[0];
    if (!((load_rotated(ctx, anim, anim + 16) & 0xFFFFu) > index_q._u32[0])) return 0;

    store_quad(ctx, sp - 0x20, gpr[81]);
    store_quad(ctx, sp - 0x40, gpr[83]);
    store_quad(ctx, sp - 0x10, gpr[80]);
    store_quad(ctx, sp - 0x30, gpr[82]);
    store_quad(ctx, sp + 0x10, gpr[0]);
    store_quad(ctx, sp - 0x80, entry_sp);
    const u128 stack = add_lanes(entry_sp, (uint32_t)-128);
    const uint32_t frame = stack._u32[0];
    gpr[80] = out_q; gpr[81] = cache_q; gpr[82] = weight_q; gpr[83] = time_q;
    track_pair(ctx, anim, index_q._u32[0], frame + 32, frame + 48);

    gpr[0] = spu_link((cache ? 0x9740 : 0x9820) + IMG41_CODE);
    gpr[1] = stack;
    gpr[3] = load_quad(ctx, frame + 0x20);
    gpr[4] = time_q;
    gpr[5] = add_lanes(out_q, 16);
    gpr[6] = splat(3);
    gpr[7] = cache ? cache_q : splat(0);
    track_sample(ctx);

    // Weight the position, then sample the rotation through the second cache.
    const uint32_t out = gpr[80]._u32[0], weight = gpr[82]._u32[0];
    const u128 rotation_track = load_quad(ctx, frame + 0x30);
    store_word(ctx, out + 16, out, f32_mul(load_rotated(ctx, out + 16, out), weight));
    store_word(ctx, out + 20, out + 4, f32_mul(load_rotated(ctx, out + 20, out + 20), weight));
    store_word(ctx, out + 24, out + 8, f32_mul(load_rotated(ctx, out + 24, out + 24), weight));
    gpr[0] = spu_link(0x97D0 + IMG41_CODE);
    gpr[3] = rotation_track;
    gpr[4] = gpr[83];
    gpr[5] = gpr[80];
    gpr[6] = splat(4);
    gpr[7] = cache ? add_lanes(gpr[81], 4) : splat(0);
    track_sample(ctx);
    if (gpr[3]._u32[0]) {
        gpr[3] = gpr[80];
        normalize(ctx, gpr[80]._u32[0]);
    }

    gpr[0] = load_quad(ctx, sp + 0x10);
    gpr[80] = load_quad(ctx, sp - 0x10);
    gpr[81] = load_quad(ctx, sp - 0x20);
    gpr[82] = load_quad(ctx, sp - 0x30);
    gpr[83] = load_quad(ctx, sp - 0x40);
    gpr[1] = entry_sp;
    return 1;
}

#undef key_time_quad
#undef key_time
#undef difference
#undef key_search
#undef float_sub
#undef decode_value
#undef track_sample
#undef normalize
#undef track_pose
