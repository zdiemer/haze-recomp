"""Apply the field-of-view setting to the game's perspective views."""
import hashlib

# BLUS30094 01.00 view update (00684CB0, once per view per frame). For a view
# object V with V+4A0 == 1 (perspective) it builds the projection at V+360
# with 00689550(V+360, fov = V+54 radians, aspect from the viewport, near
# V+4B0, far V+4B4), then derives V+3A0..V+460 from it: V+420 = view x
# projection, from which 00684420 builds the culling frustum. The player's
# view is 60 degrees vertically; weapon zoom lowers V+54. This is the only
# read of V+54 here; the visor model's own projection (0013DF58) reads V+54
# separately and is deliberately left at the game's angle.
ENTRY = 'void func_00684CB0(ppu_context* ctx) {'
DIGEST = '86e2e44e8665b4db706c005550a5787340ec29b5c1413e3895f36df85cd25b74'
SITE = ('{ uint32_t tmp = vm_read32(ctx->gpr[29] + 0x54); float ftmp; memcpy(&ftmp, &tmp, 4); '
        'ctx->fpr[1] = ftmp; }')
REPLACEMENT = SITE + ' ctx->fpr[1] = haze_field_of_view((uint32_t)ctx->gpr[29], ctx->fpr[1]);'
DECLARATION = '\n        extern double haze_field_of_view(uint32_t view, double fov);'


def patch(source):
    if source.count(ENTRY) != 1:
        raise ValueError('Expected one view update')
    start = source.index(ENTRY)
    end = source.index('\nvoid ', start + len(ENTRY))
    body = source[start:end]
    if hashlib.sha256(body.encode('latin1')).hexdigest() != DIGEST:
        raise ValueError('View update changed; audit before patching')
    body = body.replace(SITE, REPLACEMENT, 1).replace(ENTRY, ENTRY + DECLARATION, 1)
    return source[:start] + body + source[end:]
