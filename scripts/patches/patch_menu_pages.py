"""Notify the PC page host after Haze activates a retail menu page."""
import hashlib

ENTRY = 'void func_00319C68(ppu_context* ctx) {'
DIGEST = 'd75b7a718b454d261a771f67bf9237dbdadb72f0b361e950a8f574d6f83c1d57'
# 01.36 (#240), in 01.00 addresses (scripts/patches/port_0136.json): one vtable
# slot moved (+78 -> +80) and the callees changed; the page ID still arrives in
# r4 and both returns (one a queued tail call) are unchanged.
DIGEST_0136 = '42d0d614d5a651b423bd16a572735ff1c2e190315ff89d05cf5ab45fb3ab25e9'
NOTIFY = 'DRAIN_TRAMPOLINE(ctx); haze_menu_page_loaded(ctx,haze_page); return;'

def patch(source):
    if source.count(ENTRY) != 1:
        raise ValueError('Expected exactly one menu page activation function')
    start = source.index(ENTRY)
    end = source.index('\nvoid ', start + len(ENTRY))
    original = source[start:end]
    if hashlib.sha256(original.encode()).hexdigest() not in (DIGEST, DIGEST_0136):
        raise ValueError('Menu page activation changed; audit the guest hook')
    body = original.replace(ENTRY, ENTRY + '\n        const uint32_t haze_page = (uint32_t)ctx->gpr[4];\n        extern void haze_menu_page_loaded(ppu_context*,uint32_t);', 1)
    # A lifted tail call queues the rest of page activation for its caller.
    # Finish that guest callback before exposing widgets/profile values to the
    # host. The callback can chain further fragments, so drain rather than
    # invoking only its first function. Preserve the captured original page ID.
    body = body.replace('return;', NOTIFY)
    return source[:start] + body + source[end:]
