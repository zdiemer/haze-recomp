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
