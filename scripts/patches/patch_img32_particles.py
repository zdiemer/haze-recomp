"""Image 32: the audited effects arithmetic plus the particle loop as host code.

The effects batch (image 32) spends most of its time in one loop, 0x9A00 to
its exit at 0x9BC4, which updates an emitter's particles. In heavy combat four
of these jobs run about 2 ms each, and the main thread waits for them. The
loop's entry runs port/haze_img32_particles.c instead; when that declines, the
translated loop runs member by member as before. -SpuNativeValidate builds
compare the two on every sixteenth emitter.

Application 01.36 recompiled the loop with the same arithmetic: it runs from
0x9230 to its exit at 0x93E0 (port/haze_img32_particles.c lists the
differences). The job-13 patch accepts only the audited images, so the
version follows from the image's digest.
"""
import hashlib
import re

from .patch_job13_native import IMAGE_DIGEST_0136, patch as patch_job13

PREFIX = 'spu_0031_at_00ECEC00_spu_func_'
# The loop's entry and exit, by version (01.00, 01.36).
LOOPS = {False: ('00009A00', '00009BC4'), True: ('00009230', '000093E0')}
ENTRY = PREFIX + LOOPS[False][0]
EXIT = PREFIX + LOOPS[False][1]


def loop(source):
    """The particle loop's entry and exit functions in this image."""
    entry, exit_ = LOOPS[hashlib.sha256(source.encode()).hexdigest() == IMAGE_DIGEST_0136]
    return PREFIX + entry, PREFIX + exit_


def patch(source):
    entry, exit_ = loop(source)
    source = patch_job13(source)
    anchor = '#include "spu_helpers.h"\n'
    if source.count(anchor) != 1:
        raise ValueError('Image-32 include layout changed')
    source = source.replace(anchor, anchor + '#include "haze_img32_particles.h"\n'
                            '#include "haze_spu_region.h"\n', 1)
    pattern = re.compile(r'^void ' + entry + r'\(spu_context\* ctx\) \{\n(.*?)^\}\n', re.S | re.M)
    bodies = pattern.findall(source)
    if len(bodies) != 1 or source.count('void ' + exit_ + '(spu_context* ctx) {') != 1:
        raise ValueError('Image-32 particle loop not found exactly once')
    address = entry[len(PREFIX):]
    pc, exit_pc = int(address, 16), int(exit_[len(PREFIX):], 16)
    replacement = f'''static void img32_translated_{address}(spu_context* ctx) {{
{bodies[0]}}}

/* The particle loop as translated, member by member, to its exit. */
static void img32_particles_translated(spu_context* ctx, unsigned entry) {{
    (void)entry;
    img32_translated_{address}(ctx);
    while (g_spu_trampoline_fn != {exit_}) {{
        void (*next)(spu_context*) = g_spu_trampoline_fn;
        if (next == {entry}) next = img32_translated_{address};
        g_spu_trampoline_fn = 0;
        next(ctx);
    }}
}}

static void img32_particles_run(spu_context* ctx, unsigned entry) {{
    if (haze_img32_particles(ctx)) {{
        haze_job13_native_note(HAZE_JOB13_NATIVE_PARTICLES);
        ctx->pc = 0x{exit_pc:X};
        g_spu_trampoline_fn = {exit_};
        return;
    }}
    img32_particles_translated(ctx, entry);
}}

void {entry}(spu_context* ctx) {{
    if (!haze_spu_region_ready(ctx)) {{ img32_translated_{address}(ctx); return; }}
#ifdef HAZE_SPU_REGION_VALIDATE
    haze_spu_loop_validate(ctx, img32_particles_translated, img32_particles_run, 0u, 0x{pc:X}u,
                           haze_img32_dead, HAZE_IMG32_PARTICLES_STACK);
#else
    img32_particles_run(ctx, 0u);
#endif
}}
'''
    return pattern.sub(lambda _: replacement, source, count=1)
