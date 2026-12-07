"""Keep the visor elements at the game's scale under a wider field of view."""
import hashlib

# BLUS30094 01.00 visor-element pass (0013E830). It pushes the projection and
# modelview, builds the visor's modelview from the camera, draws the compass,
# health and nectar elements with 000CF6F8 under the CURRENT projection (the
# player's view, widened by the field-of-view setting), then pops both. Without
# this the elements shrink toward the centre as the view widens. The hook gets
# the current projection slot, 0013F78F0 in the matrix-stack table reached
# through TOC-7BF8 (the same lookup 00734728 and 007347E0 make), and restores
# the game's x/y scale for this draw only; the pop discards it.
ENTRY = 'void func_0013E830(ppu_context* ctx) {'
DIGEST = '863d6438937127e9a763f027ecbdb500e3c2d23ccb3c2bf06635c8859e1a645d'
SITE = '        ctx->lr = 0x0013E988; func_000CF6F8(ctx); DRAIN_TRAMPOLINE(ctx);'
REPLACEMENT = ('        haze_field_of_view_visor(vm_read32(vm_read32(ctx->gpr[2] + -0x7BF8) + -0x7FD4));\n'
               + SITE)
DECLARATION = '\n        extern void haze_field_of_view_visor(uint32_t projection);'


def patch(source):
    if source.count(ENTRY) != 1:
        raise ValueError('Expected one visor-element pass')
    start = source.index(ENTRY)
    end = source.index('\nvoid ', start + len(ENTRY))
    body = source[start:end]
    if hashlib.sha256(body.encode('latin1')).hexdigest() != DIGEST:
        raise ValueError('Visor-element pass changed; audit before patching')
    body = body.replace(SITE, REPLACEMENT, 1).replace(ENTRY, ENTRY + DECLARATION, 1)
    return source[:start] + body + source[end:]
