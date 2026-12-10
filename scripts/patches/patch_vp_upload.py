"""Install the guarded full-block VP packet replacement in a build-local copy."""
import hashlib
from .extract_vp_packet_oracle import FUNCTION_SHA256

DECL = '        extern bool haze_vp_upload_begin(ppu_context*);\n        extern void haze_vp_upload_end(ppu_context*);\n'
BEGIN = '        if (haze_vp_upload_begin(ctx)) goto haze_vp_upload_done;\n'
END = 'haze_vp_upload_done:\n        haze_vp_upload_end(ctx);\n'
TAIL = '        ctx->gpr[0] = (uint64_t)ppc_rlwinm((uint32_t)ctx->gpr[31], 7, 0, 24);'
# 01.36 (#240), in 01.00 addresses (scripts/patches/port_0136.json): the replaced
# block from 0072C4F8 to TAIL is identical. Outside it, two register pairs are
# swapped (r16/r17 for the GCM context pointer, r23/r24 in a later loop) and the
# count computed before the block compares against one more guest global.
FUNCTION_0136_SHA256 = '1007f7dc5234b31d1c2d1fbea8eeccc02bb8038a4e0fbaeb1a11d1ec4fb4f0d2'

def patch(source):
    a=source.index('void func_0072C368(ppu_context* ctx) {')
    b=source.index('\nvoid func_',a+1)
    body=source[a:b]
    if hashlib.sha256(body.encode()).hexdigest() not in (FUNCTION_SHA256, FUNCTION_0136_SHA256):
        raise ValueError('Haze VP upload function changed; re-audit the boundary')
    assert body.count('loc_0072C4F8:')==1 and body.count(TAIL)==1
    changed=body.replace('{\n','{\n'+DECL,1)
    changed=changed.replace('loc_0072C4F8:',BEGIN+'loc_0072C4F8:',1)
    changed=changed.replace(TAIL,END+TAIL,1)
    return source[:a]+changed+source[b:]
