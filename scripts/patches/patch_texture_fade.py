"""Show a streamed texture's full resolution as soon as it has loaded."""
import hashlib

# BLUS30094 01.00 texture streamer tick (006A6BE8, once per main-loop pass).
# Each streamed texture (0x50-byte record) keeps a displayed mip offset in
# +40. Level 0 is the full-resolution texture, loaded on demand into the
# record's +1C handle once the texture is drawn; level 2 is the resident copy
# four mips smaller. 0x00CA2B6C holds the per-level offsets {0, 2, 4}. The tick
# moves +40 toward the current level's offset and writes the remainder into
# the texture's min-LOD (descriptor +20, 4.8 fixed point, via 007246B8):
#   offset above target (sharpening): offset -= frame seconds  -> 1 mip/second
#   offset below target (coarsening): offset += frame seconds
# A texture therefore stays up to four mips blurred for four seconds after its
# full-resolution data is already resident (#213). The sharpening step now
# takes the target directly. Coarsening, the load requests, the 40-tick
# eviction and every other path keep the original translation.
ENTRY = 'void func_006A6BE8(ppu_context* ctx) {'
DIGEST = '12eb384c08afb6d6e2978978ef5f4b42f2fda06f97ece713def81569ec8fb6e4'
STEP = 'ctx->fpr[0] = ppu_fp_single(ppu_fsub(ctx->fpr[13], ctx->fpr[31]));'
SNAP = 'ctx->fpr[0] = ctx->fpr[12];'


def patch(source):
    if source.count(ENTRY) != 1:
        raise ValueError('Expected one texture streamer tick')
    start = source.index(ENTRY)
    end = source.index('\nvoid ', start + len(ENTRY))
    body = source[start:end]
    if hashlib.sha256(body.encode('latin1')).hexdigest() != DIGEST:
        raise ValueError('Texture streamer tick changed; audit before patching')
    return source[:start] + body.replace(STEP, SNAP, 1) + source[end:]
